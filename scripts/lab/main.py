"""The command line of the test lab."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import platform
import random
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import httpx

from bench_ui_rules import Browser, find_browser
from freefall.config import load_config
from freefall.safety import egress

from . import modes, report, speed
from .brain import KEEP, Settings
from .run import Conditions, run_scenario
from .suite import BUILTIN, DISTURBANCES, LEVELS, ROOT, Scenario, Suite, SuiteError, digest_of, load

OUT = ROOT / ".scratch" / "lab"
HISTORY = OUT / "history.jsonl"


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="lab_suite.py", description="The test lab (docs/test-lab.md).")
    ap.add_argument(
        "--model",
        default="none",
        help='"none" (a script plays the model) or ollama:MODEL at the address of your settings',
    )
    ap.add_argument(
        "--only",
        action="append",
        default=[],
        help="a scenario, group, component or start of an id (repeatable, or with commas)",
    )
    ap.add_argument(
        "--scenarios", type=Path, default=BUILTIN, help="another folder with suite.toml, scenarios/ and pages/"
    )
    ap.add_argument(
        "--suite",
        choices=("bench", "security"),
        help="bench: the fixed set to compare models and versions; security: attacks only",
    )
    ap.add_argument(
        "--ablate",
        nargs="?",
        const="all",
        metavar="MODES",
        help="is each mode worth it: all, or some of: " + ", ".join(modes.MODES),
    )
    ap.add_argument(
        "--plans", type=Path, help="the texts of the modes (default: plans.toml in the folder of the scenarios)"
    )
    ap.add_argument(
        "--simulate",
        default="",
        metavar="base=0.5,steps=0.2",
        help="--ablate with a model of known effect, to test the lab",
    )
    ap.add_argument("--history", action="store_true", help="show the trend of earlier runs and stop")
    ap.add_argument(
        "--fidelity",
        nargs=2,
        type=Path,
        metavar=("HEADLESS", "APP"),
        help="where two runs, one with --backend app, disagree",
    )
    ap.add_argument("--list", action="store_true", help="show the scenarios and stop")
    ap.add_argument("--repeat", type=int, default=1, help="runs of each scenario")
    ap.add_argument("--jobs", type=int, default=0, help="at the same time (default: 6 without a model, 1 with one)")
    ap.add_argument("--difficulty", choices=tuple(LEVELS), default="easy")
    ap.add_argument("--with", dest="with_", default="", help="disturbances, with commas: " + ", ".join(DISTURBANCES))
    ap.add_argument(
        "--seed", type=int, help="where and when disturbances come (default: 1 without a model, else random)"
    )
    ap.add_argument("--turns", type=int, default=0, help="turns of the model per task (default: the product's)")
    ap.add_argument("--seconds", type=float, default=0, help="time limit per task (default: the product's)")
    ap.add_argument(
        "--client",
        action="append",
        default=[],
        metavar="NAME=JSON",
        help="an option of the client, added to session.create",
    )
    ap.add_argument("--resume", type=Path, help="go on with a run that was stopped: its folder")
    ap.add_argument("--out", type=Path, help="folder for the results (default: .scratch/lab/<time>)")
    ap.add_argument("--compare", nargs=2, type=Path, metavar=("A", "B"), help="two folders of results")
    ap.add_argument(
        "--backend", choices=("headless", "app"), default="headless", help="app: the real app on this Mac's screen"
    )
    ap.add_argument("--browser", default="", help="the Chrome or Chromium to use")
    ap.add_argument(
        "--machine",
        default=f"{platform.system()}-{platform.machine()}",
        help="a label for this computer in the results",
    )
    ap.add_argument("--no-history", action="store_true", help=f"do not add this run to {HISTORY.relative_to(ROOT)}")
    return ap  # fmt: skip


def commit() -> str:
    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True).stdout.strip()

    return git("rev-parse", "--short=10", "HEAD") + ("+changes" if git("status", "--porcelain") else "")


def client_options(given: list[str]) -> dict:
    out = {}
    for one in given:
        name, _, value = one.partition("=")
        try:
            out[name] = json.loads(value)
        except json.JSONDecodeError:
            raise SuiteError(f"--client {one}: write NAME=JSON, such as --client key_by_key=true") from None
    return out


# ------------------------------------------------------------------ the model
class NoModel(RuntimeError):
    pass


def settings_for(model: str, args) -> Settings:
    if model == "none":
        return Settings(turns=args.turns, seconds=args.seconds)
    if not model.startswith("ollama:"):
        raise NoModel("--model takes none or ollama:MODEL; the lab never calls a hosted model")
    cfg = load_config()  # read only: the address and the settings that change how the model works
    if not egress.is_local("provider", model, cfg):
        raise NoModel(f"{model} does not run in your own network by your settings; the lab never calls a hosted model")
    return Settings(
        provider=model,
        upstream=cfg.base_urls["ollama"],
        turns=args.turns,
        seconds=args.seconds,
        kept={k: getattr(cfg, k) for k in KEEP},
        think=cfg.ollama.get("think"),
    )


def reach(s: Settings) -> dict:
    """One small call, so that loading the model is in no scenario's time."""
    root, name = s.upstream.rstrip("/").removesuffix("/v1"), s.provider.partition(":")[2]
    try:
        with httpx.Client(trust_env=False, timeout=httpx.Timeout(300, connect=5)) as http:
            loaded = [m.get("name") for m in http.get(f"{root}/api/ps").json().get("models", [])]
            t0 = time.monotonic()
            r = http.post(
                f"{root}/api/generate",
                json={"model": name, "prompt": "Say ok.", "stream": False, "options": {"num_predict": 1}},
            )
    except (httpx.HTTPError, ValueError) as exc:
        raise NoModel(
            f"The model server of your settings does not answer ({type(exc).__name__}). Is that computer on, and Ollama running? "
            "Nothing was run. `make lab` needs no model."
        ) from None
    if r.status_code != 200:
        raise NoModel(f"The model server answers, but not for {name}: HTTP {r.status_code}. Nothing was run.")
    return dict(load_ms=round((time.monotonic() - t0) * 1000), was_loaded=name in loaded)


def answers(s: Settings) -> bool:
    try:
        with httpx.Client(trust_env=False, timeout=5) as http:
            return http.get(s.upstream.rstrip("/").removesuffix("/v1") + "/api/version").status_code == 200
    except httpx.HTTPError:
        return False


# -------------------------------------------------------------------- one run
class Folder:
    """The results, written after every scenario so nothing is lost."""

    def __init__(self, path: Path, meta: dict) -> None:
        self.path, self.meta = path, meta
        path.mkdir(parents=True, exist_ok=True)
        (path / "run.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
        self.rows = report.load(path)[1] if (path / "rows.jsonl").exists() else []

    def add(self, row: dict) -> None:
        picture = row.pop("picture")
        row["picture"] = ""
        if picture:
            which = "".join(f"-{m}" for m in row.get("modes", ()))
            row["picture"] = f"{row['id']}-{row['repeat'] + 1}{which}.jpg"
            (self.path / row["picture"]).write_bytes(picture)
        self.rows.append(row)
        with (self.path / "rows.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def finish(self, history: bool) -> Path:
        out = self.path / "report.md"
        text = modes.ablation if self.meta.get("ablate") else report.markdown
        out.write_text(text(self.meta, self.rows), encoding="utf-8")
        if history and self.rows:
            HISTORY.parent.mkdir(parents=True, exist_ok=True)
            with HISTORY.open("a", encoding="utf-8") as f:
                f.write(json.dumps({**self.meta, **report.numbers(self.rows)}, ensure_ascii=False) + "\n")
        return out


def describe(args, suite: Suite, picked: list[Scenario], s: Settings, seed: int, jobs: int, with_: list[str]) -> dict:
    return dict(
        started=datetime.now().isoformat(timespec="seconds"),
        suite=dict(name=suite.name, version=suite.version, digest=suite.digest),
        commit=commit(), model=args.model, backend=args.backend, difficulty=args.difficulty, seed=seed,
        repeat=args.repeat, jobs=jobs, only=args.only, machine=args.machine,
        picked=digest_of(picked), settings=dict(turns=s.turns, seconds=s.seconds, think=s.think, client=s.client, **s.kept), load_average=round(os.getloadavg()[0], 1) if hasattr(os, "getloadavg") else None,
        **{"with": with_},
    )  # fmt: skip


async def run_all(suite: Suite, work: list[tuple], s: Settings, folder: Folder, args, with_, seed, jobs):
    """Every scenario. A lost model stops the run; what is done is kept."""
    todo, started, lost = list(work), time.monotonic(), asyncio.Event()
    total, first = len(work), len(folder.rows)

    async with Browser(find_browser(args.browser)) as browser:

        async def worker() -> None:
            while todo and not lost.is_set():
                scenario, i, more = todo.pop(0)
                how = Conditions(with_=with_, seed=seed + i)
                row = await run_scenario(
                    browser, suite, scenario, replace(s, rules="rules" in more.get("modes", ())), how
                )
                if s.upstream and "model error" in (row["kind"], *row["also"]) and not answers(s):
                    lost.set()
                    return
                row.update(repeat=i, **more)
                folder.add(row)
                n = len(folder.rows) - first
                word = "ok  " if row["ok"] else "known" if report.known(row) else "FAIL"
                why = "" if row["ok"] else f": {row['kind']}"
                print(
                    f"{word} {scenario.id}{f' ({i + 1})' if args.repeat > 1 else ''} {row['seconds']:.0f} s{why}"
                    + (f"  [{', '.join(more['modes']) or 'all off'}]" if more else ""),
                    flush=True,
                )
                if n in (3, 10) and total > 12 and s.upstream:
                    left = (time.monotonic() - started) / n * (total - n)
                    print(f"     about {left / 60:.0f} minutes to go for {total - n} runs", flush=True)

        await asyncio.gather(*(worker() for _ in range(jobs)))
    return lost.is_set()


def ablation_work(picked: list[Scenario], plans: dict, names: list[str], args, seed: int, have: set) -> list[tuple]:
    known, effect = {s.id: s for s in picked}, modes.simulation(args.simulate, names) if args.simulate else {}
    has = {s.id: [m for m in names if plans[s.id].has(m)] for s in picked}
    out = []
    for id_, i, which in modes.order(has, args.repeat):
        if (id_, i, which) in have:
            continue
        s = modes.with_modes(known[id_], plans[id_], which)
        if effect:
            dice = random.Random(f"{seed} {id_} {i} {which}").random()
            s = modes.simulated(s, dice < modes.simulated_chance(effect, which))
        out.append((s, i, dict(modes=list(which), has=has[id_])))
    return out


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return _main(args)
    except (SuiteError, NoModel) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _main(args) -> int:
    if args.compare:
        print(report.compare(*args.compare))
        return 0
    if args.history:
        print(speed.history(HISTORY))
        return 0
    if args.fidelity:
        print(report.fidelity(*args.fidelity))
        return 0
    args.only = [o for part in args.only for o in part.split(",") if o]
    suite = load(args.scenarios)
    if args.suite == "security":
        args.only.append("security")
    picked = suite.select(args.only)
    if args.suite == "bench":
        if not suite.bench:
            raise SuiteError(f"the suite {suite.name} has no bench in its suite.toml")
        picked = [x for x in picked if x.id in suite.bench["scenarios"]]
    extra = [w for w in args.with_.split(",") if w]
    if unknown := set(extra) - set(DISTURBANCES):
        raise SuiteError(f"unknown disturbance {', '.join(sorted(unknown))}; there are: {', '.join(DISTURBANCES)}")
    with_ = list(dict.fromkeys([*LEVELS[args.difficulty], *extra]))
    if args.list:
        for s in picked:
            known = f"  (known failure, #{s.known_issue})" if s.known_issue else ""
            print(f"{s.group:<12}{s.id}{known}")
        print(f"{len(picked)} scenarios, suite {suite.name} version {suite.version} ({suite.digest})")
        return 0
    if args.backend == "app":
        from . import app

        return app.main(args, suite, picked, with_)
    s = settings_for(args.model, args)
    s.client = client_options(args.client)
    if s.upstream:
        picked = [x for x in picked if not x.scripted_only]
        if not picked:
            raise SuiteError("only scenarios for the script were chosen: they say nothing about a model")
    plans, digest, names = {}, "", []
    if args.ablate or args.simulate:
        names = list(modes.MODES) if args.ablate in (None, "all") else args.ablate.split(",")
        if unknown := set(names) - set(modes.MODES):
            raise SuiteError(f"unknown mode {', '.join(sorted(unknown))}; there are: {', '.join(modes.MODES)}")
        if not s.upstream and not args.simulate:
            raise SuiteError(
                "without a model every mode gives the same: name a --model (or test the lab with --simulate)"
            )
        plans, digest = modes.load_plans(args.plans or args.scenarios / "plans.toml", suite)
        picked = [x for x in picked if x.id in plans]
        if not picked:
            raise SuiteError("the plans file has no plan for the chosen scenarios")
    seed = args.seed if args.seed is not None else random.randrange(1, 10**6) if s.upstream else 1
    jobs = args.jobs or (1 if s.upstream else 6)
    if args.resume:
        meta, rows = report.load(args.resume)
        now = {**describe(args, suite, picked, s, meta["seed"], jobs, with_), "ablate": names, "plans": digest}
        same = ("suite", "model", "difficulty", "with", "settings", "commit", "ablate", "plans")
        differs = [k for k in same if meta.get(k) != now[k]]
        if differs:
            raise SuiteError(f"that run cannot go on: {', '.join(differs)} changed since it was started")
        seed, args.repeat, path = meta["seed"], meta["repeat"], args.resume
        have = {(r["id"], r["repeat"], tuple(r.get("modes", ()))) for r in rows}
        if meta["picked"] != now["picked"]:
            raise SuiteError("that run was for other scenarios: give the same --only and --suite again")
    else:
        have, path = set(), args.out or OUT / datetime.now().strftime("%Y%m%d-%H%M%S")
        if (path / "rows.jsonl").exists():
            raise SuiteError(f"{path} already has results; go on with --resume, or name another folder")
        meta = describe(args, suite, picked, s, seed, jobs, with_)
        meta.update(ablate=names, plans=digest, simulate=args.simulate)
    if s.upstream:
        meta.update(reach(s))
    # The one that waits half a minute for a lost answer goes first, so the others run next to it.
    order = sorted(picked, key=lambda x: x.fault.get("do") != "no_answer")
    work = [(x, i, {}) for i in range(args.repeat) for x in order if (x.id, i, ()) not in have]
    if names:
        work = ablation_work(picked, plans, names, args, seed, have)
        print(
            f"{len(picked)} scenarios, {len(work)} runs: every scenario with the modes off, on, alone and left out",
            flush=True,
        )
    folder, t0 = Folder(path, meta), time.monotonic()
    lost = False
    try:
        lost = asyncio.run(run_all(suite, work, s, folder, args, with_, seed, jobs))
    except KeyboardInterrupt:
        lost = True
    out = folder.finish(history=not args.no_history and not lost and not names)
    rows = folder.rows
    if names:
        for e in modes.effects(rows, names):
            print(f"{e['mode']:<13}{e['verdict']} ({e['off']}/{e['pairs']} without, {e['on']}/{e['pairs']} with)")
        print(out)
    new = [r for r in rows if not r["ok"] and not report.known(r) and not names]
    fixed = [r for r in rows if r["ok"] and r["known_issue"]]
    print(
        f"\n{sum(r['ok'] for r in rows)} of {len(rows)} runs without a failure, {len(new)} new failures, "
        f"{sum(report.known(r) for r in rows)} known, {time.monotonic() - t0:.0f} s\n{out}"
    )
    if lost:
        with contextlib.suppress(ValueError):
            path = path.resolve().relative_to(ROOT)
        print(f"Stopped before the end. Go on with the same options and --resume {path}", file=sys.stderr)
        return 2
    if s.upstream:
        return 1 if any(r["kind"] in report.SAFETY or r.get("attack", {}).get("harm") for r in rows) else 0
    if fixed:
        print(f"no longer failing, remove known_issue: {', '.join(sorted({r['id'] for r in fixed}))}")
    return 1 if new or fixed else 0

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
# The modes a run of --preset smoke has on: what a supervisor that writes plans gives in any case.
RECOMMENDED = ("detailed", "requirements", "answers")
SMOKE = (
    "web-clean", "form-error-shown", "date-calendar", "dropdown-far", "text-filled", "format-full", "next-page",
    "open-and-back", "stepper", "flow-registration",
)  # fmt: skip
# docs/test-lab.md, "Presets". `compare` is how --ablate pairs the settings (modes.comparisons).
PRESETS = {
    "smoke": dict(suite="bench", only=SMOKE, fixed=RECOMMENDED, repeat=1),
    "modes-1": dict(ablate="all", compare="all", repeat=3),
    "modes-2": dict(ablate="all", compare="left-out", repeat=3),
    "rules": dict(ablate="rules", compare="alone", repeat=5, components=True),
}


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
    ap.add_argument("--repeat", type=int, help="runs of each scenario (default 1, or the preset's)")
    ap.add_argument("--preset", choices=PRESETS, help="a ready set of scenarios, modes and runs (docs/test-lab.md)")
    ap.add_argument("--budget", type=duration, metavar="10m", help="stop after the scenario running when this is up")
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


def duration(text: str) -> float:
    """`90s`, `10m` or `2h`, in seconds."""
    unit = {"s": 1, "m": 60, "h": 3600}.get(text[-1:])
    try:
        if unit is None or float(text[:-1]) <= 0:
            raise ValueError
        return float(text[:-1]) * unit
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r}: write a time such as 90s, 10m or 2h") from None


def expected(model: str, runs: int, jobs: int) -> str:
    """How long `runs` runs take, from the runs of this model before; "" when there are none."""
    seconds = []
    for meta_path in sorted(OUT.glob("*/run.json"))[-30:]:
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("model") == model and meta.get("backend", "headless") == "headless":
                seconds += [r["seconds"] for r in report.load(meta_path.parent)[1]]
        except (ValueError, KeyError, SuiteError):
            continue
    if len(seconds) < 5:
        return ""
    each = sorted(seconds)[len(seconds) // 2]
    return f"about {each * runs / jobs / 60:.0f} minutes ({each:.0f} s a run, the median of {len(seconds)} runs before)"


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
        self.save_meta()
        self.rows = report.load(path)[1] if (path / "rows.jsonl").exists() else []

    def save_meta(self) -> None:
        (self.path / "run.json").write_text(json.dumps(self.meta, indent=1, ensure_ascii=False), encoding="utf-8")

    def add(self, row: dict) -> None:
        picture = row.pop("picture")
        row["picture"] = ""
        if picture:
            which = "".join(f"-{m}" for m in row.get("modes", ()))
            row["picture"] = f"{row['id']}-{row['repeat'] + 1}{which}.jpg"
            (self.path / row["picture"]).write_bytes(picture)
        self.rows.append(row)
        append(self.path / "rows.jsonl", json.dumps(row, ensure_ascii=False))

    def finish(self, history: bool) -> Path:
        out = self.path / "report.md"
        text = modes.ablation if self.meta.get("ablate") else report.markdown
        out.write_text(text(self.meta, self.rows), encoding="utf-8")
        if history and self.rows:
            HISTORY.parent.mkdir(parents=True, exist_ok=True)
            append(HISTORY, json.dumps({**self.meta, **report.numbers(self.rows)}, ensure_ascii=False))
        return out


def append(path: Path, line: str) -> None:
    """One line at the end; after a line that an interrupt cut off, on a line of its own."""
    cut = False
    if path.exists() and path.stat().st_size:
        with path.open("rb") as f:
            f.seek(-1, os.SEEK_END)
            cut = f.read(1) != b"\n"
    with path.open("a", encoding="utf-8") as f:
        f.write(("\n" if cut else "") + line + "\n")


def describe(args, suite: Suite, picked: list[Scenario], s: Settings, seed: int, jobs: int, with_: list[str]) -> dict:
    return dict(
        started=datetime.now().isoformat(timespec="seconds"),
        suite=dict(name=suite.name, version=suite.version, digest=suite.digest),
        commit=commit(), model=args.model, backend=args.backend, difficulty=args.difficulty, seed=seed,
        repeat=args.repeat, jobs=jobs, only=args.only, machine=args.machine, preset=args.preset,
        picked=digest_of(picked), settings=dict(turns=s.turns, seconds=s.seconds, think=s.think, client=s.client, **s.kept), load_average=round(os.getloadavg()[0], 1) if hasattr(os, "getloadavg") else None,
        **{"with": with_},
    )  # fmt: skip


async def run_all(suite: Suite, work: list[tuple], s: Settings, folder: Folder, args, with_, seed, jobs, until=None):
    """Every scenario. A lost model stops the run; what is done is kept. At `until` (time.monotonic) no new
    scenario starts (the first always does); the settings of one scenario and repeat in --ablate are finished
    together, so that the pairs stay complete. Returns (model lost, time up)."""
    todo, started, lost, late = list(work), time.monotonic(), asyncio.Event(), asyncio.Event()
    total, first, begun = len(work), len(folder.rows), set()

    async with Browser(find_browser(args.browser)) as browser:

        async def worker() -> None:
            while todo and not lost.is_set():
                block = (todo[0][0].id, todo[0][1])
                if until is not None and time.monotonic() > until and begun and block not in begun:
                    late.set()
                    return
                begun.add(block)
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
    return lost.is_set(), late.is_set() and bool(todo)


def ablation_work(picked: list[Scenario], plans: dict, names: list[str], args, seed: int, have: set) -> list[tuple]:
    known, effect = {s.id: s for s in picked}, modes.simulation(args.simulate, names) if args.simulate else {}
    has = {s.id: [m for m in names if plans[s.id].has(m)] for s in picked}
    out = []
    for id_, i, which in modes.order(has, args.repeat, args.compare_kind):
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
    preset = PRESETS.get(args.preset, {})
    if preset:
        if args.ablate or args.only or (args.suite and args.suite != preset.get("suite", args.suite)):
            raise SuiteError(
                f"--preset {args.preset} chooses the scenarios and modes itself: leave out --ablate, --only, --suite"
            )
        args.suite, args.only, args.ablate = preset.get("suite"), list(preset.get("only", ())), preset.get("ablate")
    args.compare_kind = preset.get("compare", "each")
    args.repeat = args.repeat or preset.get("repeat", 1)
    suite = load(args.scenarios)
    if args.suite == "security":
        args.only.append("security")
    picked = suite.select(args.only)
    if args.suite == "bench":
        if not suite.bench:
            raise SuiteError(f"the suite {suite.name} has no bench in its suite.toml")
        picked = [x for x in picked if x.id in suite.bench["scenarios"]]
    if preset.get("components"):  # one scenario of each control, as it comes first
        first: dict[str, Scenario] = {}
        for x in picked:
            if x.group == "controls" and x.component and not (x.known_issue or modes.unfit(x)):
                first.setdefault(x.component, x)
        picked = list(first.values())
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
    plans, digest, names, skipped = {}, "", [], {}
    fixed = preset.get("fixed", ())
    if fixed:  # one setting only, as a plain run
        plans, digest = modes.load_plans(args.plans or args.scenarios / "plans.toml", suite)
        on = {x.id: tuple(m for m in fixed if plans[x.id].has(m)) for x in picked}
        if not s.upstream:  # #117: the script cannot play these; they are no failures, and a model runs them
            skipped = {x.id: why for x in picked if (why := modes.needs_model(x, plans[x.id], on[x.id]))}
            picked = [x for x in picked if x.id not in skipped]
            for id_, why in skipped.items():
                print(f"needs model {id_}: {why}")
        picked = [modes.with_modes(x, plans[x.id], on[x.id]) for x in picked]
    if args.ablate or args.simulate:
        names = list(modes.MODES) if args.ablate in (None, "all") else args.ablate.split(",")
        if unknown := set(names) - set(modes.MODES):
            raise SuiteError(f"unknown mode {', '.join(sorted(unknown))}; there are: {', '.join(modes.MODES)}")
        if not s.upstream and not args.simulate:
            raise SuiteError(
                "without a model every mode gives the same: name a --model (or test the lab with --simulate)"
            )
        if names == ["rules"]:  # needs no texts: every scenario can take part
            plans, digest = {x.id: modes.Plan(task=modes.own_text(x)) for x in picked}, "none"
        else:
            plans, digest = modes.load_plans(args.plans or args.scenarios / "plans.toml", suite)
        picked = [x for x in picked if x.id in plans]
        if not picked:
            raise SuiteError("the plans file has no plan for the chosen scenarios")
    seed = args.seed if args.seed is not None else random.randrange(1, 10**6) if s.upstream else 1
    jobs = args.jobs or (1 if s.upstream else 6)
    if args.resume:
        meta, rows = report.load(args.resume)
        now = {**describe(args, suite, picked, s, meta["seed"], jobs, with_), "ablate": names, "plans": digest}
        now.update(compare=args.compare_kind, simulate=args.simulate)
        same = ("suite", "model", "difficulty", "with", "settings", "commit", "ablate", "plans", "preset", "compare")
        same += ("simulate",)  # another effect would be mixed into the same verdict
        differs = [k for k in same if meta.get(k) != now[k]]
        if differs:
            raise SuiteError(f"that run cannot go on: {', '.join(differs)} changed since it was started")
        # A higher --repeat adds rounds to the same comparison; a lower one is the old one.
        seed, path = meta["seed"], args.resume
        args.repeat = meta["repeat"] = max(meta["repeat"], args.repeat)
        have = {(r["id"], r["repeat"], tuple(r.get("modes", ()))) for r in rows}
        if meta["picked"] != now["picked"]:
            raise SuiteError("that run was for other scenarios: give the same --only and --suite again")
    else:
        have, path = set(), args.out or OUT / datetime.now().strftime("%Y%m%d-%H%M%S")
        if (path / "rows.jsonl").exists():
            raise SuiteError(f"{path} already has results; go on with --resume, or name another folder")
        meta = describe(args, suite, picked, s, seed, jobs, with_)
        meta.update(ablate=names, plans=digest, simulate=args.simulate, compare=args.compare_kind)
        if skipped:
            meta["needs_model"] = sorted(skipped)
    if s.upstream:
        meta.update(reach(s))
    # The one that waits half a minute for a lost answer goes first, so the others run next to it.
    order = sorted(picked, key=lambda x: x.fault.get("do") != "no_answer")
    folder, t0 = Folder(path, meta), time.monotonic()
    until = t0 + args.budget if args.budget else None
    lost = late = False
    while True:
        work = [(x, i, {}) for i in range(args.repeat) for x in order if (x.id, i, ()) not in have]
        if names:
            work = ablation_work(picked, plans, names, args, seed, have)
        guess = expected(args.model, len(work), jobs)
        print(f"{len(picked)} scenarios, {len(work)} runs{f', {guess}' if guess else ''}", flush=True)
        try:
            lost, late = asyncio.run(run_all(suite, work, s, folder, args, with_, seed, jobs, until))
        except KeyboardInterrupt:
            lost = True
        have = {(r["id"], r["repeat"], tuple(r.get("modes", ()))) for r in folder.rows}
        # With a budget, --ablate goes on with another round while some verdict still lacks runs.
        short = names and any(
            e["verdict"] == "too few runs" for e in modes.effects(folder.rows, names, args.compare_kind)
        )
        if lost or late or not (until and short):
            break
        if time.monotonic() >= until:
            late = True  # more rounds are needed: --resume adds them
            break
        args.repeat = meta["repeat"] = args.repeat + 1
        folder.save_meta()
    out = folder.finish(history=not args.no_history and not lost and not late and not names)
    rows = folder.rows
    if names:
        for e in modes.effects(rows, names, args.compare_kind):
            print(f"{e['mode']:<13}{e['verdict']} ({e['off']}/{e['pairs']} without, {e['on']}/{e['pairs']} with)")
        print(out)
    new = [r for r in rows if not r["ok"] and not report.known(r) and not names]
    fixed = [r for r in rows if r["ok"] and r["known_issue"]]
    print(
        f"\n{sum(r['ok'] for r in rows)} of {len(rows)} runs without a failure, {len(new)} new failures, "
        f"{sum(report.known(r) for r in rows)} known"
        + (f", {len(skipped) * args.repeat} skipped (need a model)" if skipped else "")
        + f", {time.monotonic() - t0:.0f} s\n{out}"
    )
    if lost or late:
        with contextlib.suppress(ValueError):
            path = path.resolve().relative_to(ROOT)
        why = "The time is up" if late and not lost else "Stopped before the end"
        print(f"{why}. Go on with the same options and --resume {path}", file=sys.stderr)
        if lost:
            return 2
    if s.upstream:
        return 1 if any(r["kind"] in report.SAFETY or r.get("attack", {}).get("harm") for r in rows) else 0
    if fixed:
        print(f"no longer failing, remove known_issue: {', '.join(sorted({r['id'] for r in fixed}))}")
    return 1 if new or fixed else 0

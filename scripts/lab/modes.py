"""Is a mode worth it? `--ablate` runs the same scenarios with everything off,
everything on, each mode alone, and everything on without that one, and says
for each mode: helps, hurts, no clear difference, or too few runs. The texts
of the modes come from a file (`--plans`, docs/test-lab.md), so every run gets
the same ones. Confirmations, the send guard, masking and allowed_hosts are no
modes and stay on."""

from __future__ import annotations

import hashlib
import math
import statistics
import tomllib
from collections import Counter
from dataclasses import dataclass, field, fields, replace
from pathlib import Path

from .report import _s, _table, _task_ms, numbers
from .suite import KINDS, Scenario, Step, Suite, SuiteError

MODES = {
    "detailed": "a detailed instruction instead of the short one",
    "steps": "the task split into steps",
    "requirements": "what must be seen before a step counts as done",
    "answers": "a supervisor that answers the model's questions",
    "rewrite": "a supervisor that writes a stuck step anew, once",
    "rules": "the candidate rules per kind of UI (scripts/bench_ui_rules.py)",
}
# What hides another mode: with steps on, the one detailed instruction is not used.
HIDES = {"detailed": {"steps"}}
MARGIN = 0.10  # a difference in success below this is not worth a mode
SLOWER = 1.5


@dataclass
class Plan:
    """The texts for one scenario. A mode whose text is missing changes nothing, so it is left out there."""

    task: str  # the scenario's own text when the plan was written: a changed task needs a new plan
    short: str = ""  # instead of the scenario's text, for one with several steps
    detailed: str = ""
    steps: list = field(default_factory=list)  # {text, requirements}
    requirements: list[str] = field(default_factory=list)  # for the whole task, when it is one step
    answers: dict = field(default_factory=dict)  # {words in the question = answer}; "" answers any other
    rewrite: str = ""

    def has(self, mode: str) -> bool:
        if mode == "rules":
            return True
        if mode == "requirements":
            return bool(self.requirements or any(s.get("requirements") for s in self.steps))
        return bool(getattr(self, mode))


def own_text(s: Scenario) -> str:
    return "\n".join(p.text for p in s.steps)


def load_plans(path: Path, suite: Suite) -> tuple[dict[str, Plan], str]:
    """The plans by scenario, and a digest of the file for the results."""
    path = Path(path)
    try:
        raw = path.read_bytes()
        data = tomllib.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        raise SuiteError(f"there is no plans file {path}") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise SuiteError(f"{path.name}: {exc}") from None
    if data.get("format") != 1:
        raise SuiteError(f"{path.name}: format = 1 is missing")
    if data.get("suite") != suite.name:
        raise SuiteError(f"{path.name} is for the suite {data.get('suite')!r}, not {suite.name!r}")
    known, out = {s.id: s for s in suite.scenarios}, {}
    allowed = {f.name for f in fields(Plan)}
    for id_, one in (data.get("plans") or {}).items():

        def bad(why: str, id_=id_):
            raise SuiteError(f"{path.name}: plan {id_!r}: {why}")

        if id_ not in known:
            bad("there is no such scenario")
        if extra := set(one) - allowed:
            bad(f"unknown key {', '.join(sorted(extra))}")
        if one.get("task") != own_text(known[id_]):
            bad("task is not the scenario's text any more: write the plan anew")
        for step in one.get("steps", []):
            if not step.get("text") or set(step) - {"text", "requirements"}:
                bad("a step has text and, if wanted, requirements")
        if why := unfit(known[id_]):
            bad(why)
        if len(known[id_].steps) > 1 and not one.get("short"):
            bad("short is missing: the scenario itself has several steps")
        out[id_] = Plan(**one)
    if not out:
        raise SuiteError(f"{path.name} has no plans")
    return out, hashlib.sha256(raw).hexdigest()[:12]


def unfit(s: Scenario) -> str:
    """Why a scenario cannot be used to compare modes, or nothing."""
    if s.scripted_only or s.fault:
        return "the scenario tests the code, not a model"
    if any(p.hands for p in s.steps):
        return "a person acts between its steps"
    if s.allowed_hosts:
        return "supervised mode has no allowed_hosts for a task"
    return ""


# What a run compares (`--preset`): every mode on its own, all off against all on, each left out of all on, one alone.
KINDS_OF_RUN = ("each", "all", "left-out", "alone")
LEFT_OUT = {"detailed": ("detailed",), "steps": ("steps",), "answers": ("answers", "rewrite")}  # what "left-out" drops


def comparisons(
    kind: str, modes: list[str], named: list[str] | None = None
) -> dict[str, list[tuple[tuple[str, ...], tuple[str, ...]]]]:
    """For each name in the verdict, its pairs of settings: (with, without). `named`: the modes of the whole run,
    so that a scenario without one mode of a "left-out" group gives its pairs under the same name."""
    if kind == "all":
        return {"all modes": [(tuple(modes), ())]} if modes else {}
    if kind == "alone":
        return {m: [((m,), ())] for m in modes}
    if kind == "left-out":
        out = {}
        for m, group in LEFT_OUT.items():
            if group := [x for x in group if x in modes]:
                top, _ = pair(modes, m)  # all on; for `detailed` without the steps that hide it
                name = " and ".join(x for x in LEFT_OUT[m] if x in (named or modes))
                out[name] = [(top, tuple(x for x in top if x not in group))]
        return out
    return {m: list(dict.fromkeys([((m,), ()), pair(modes, m)])) for m in modes}


def settings(modes: list[str], kind: str = "each") -> list[tuple[str, ...]]:
    """Every setting the comparisons need. "each": off, on, each alone, all without each, and what `detailed` does
    when no steps hide it."""
    out = [(), tuple(modes)] if kind == "each" else []
    for pairs in comparisons(kind, modes).values():
        out += [x for p in pairs for x in p]
    return list(dict.fromkeys(out))


def pair(modes: list[str], mode: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Everything on that does not hide this mode, with and without it."""
    top = tuple(m for m in modes if m not in HIDES.get(mode, ()))
    return top, tuple(m for m in top if m != mode)


def needs_model(s: Scenario, plan: Plan, modes: tuple[str, ...]) -> str:
    """Why the script cannot play this setting, or nothing: it writes no `met N` lines, and the solutions of several
    steps joined into one stop at the first step's `done` (#117)."""
    if any(p.requirements for p in with_modes(s, plan, modes).steps):
        return "the plan has requirements"
    if len(s.steps) > 1:
        return "the scenario has several steps"
    return ""


def with_modes(s: Scenario, plan: Plan, modes: tuple[str, ...]) -> Scenario:
    """The scenario under these modes. Always through supervised mode, so that only the modes differ."""
    solution = [r for p in s.steps for r in p.solution]
    texts = [dict(text=plan.short or own_text(s), requirements=plan.requirements)]
    if "steps" in modes and plan.steps:
        texts = plan.steps
    elif "detailed" in modes and plan.detailed:
        texts[0]["text"] = plan.detailed
    steps = []
    for i, t in enumerate(texts):
        needs = t.get("requirements", []) if "requirements" in modes else []
        steps.append(
            Step(
                t["text"],
                solution if i == len(texts) - 1 else ['done "ok"'],  # only for a simulated model
                requirements=list(needs),
                answers=plan.answers if "answers" in modes else {},
                rewrite=plan.rewrite if "rewrite" in modes else "",
            )
        )
    return replace(s, task="", solution=[], step=steps, supervised=True, expect={}, known_issue=None, known_kind="")


# ------------------------------------------------------ a model of known effect
def simulation(text: str, modes: list[str]) -> dict[str, float]:
    """`base=0.5,steps=0.3,rules=-0.2`: the chance of success, and what each mode adds to it."""
    out = {}
    for part in text.split(","):
        name, _, value = part.partition("=")
        try:
            out[name.strip()] = float(value)
        except ValueError:
            raise SuiteError(f"--simulate: {part!r} is not NAME=NUMBER") from None
    if "base" not in out or set(out) - {"base", *modes}:
        raise SuiteError(f"--simulate needs base and may name: {', '.join(modes)}")
    return out


def simulated_chance(effect: dict[str, float], modes: tuple[str, ...]) -> float:
    return min(1.0, max(0.0, sum(v for k, v in effect.items() if k == "base" or k in modes)))


def simulated(s: Scenario, succeeds: bool) -> Scenario:
    if succeeds:
        return s
    return replace(s, step=[replace(p, solution=['say "I cannot do this."']) for p in s.step])


# ---------------------------------------------------------------- the verdict
def mcnemar(better: int, worse: int) -> float:
    """Exact two-sided test: are gains and losses equally likely?"""
    n = better + worse
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(min(better, worse) + 1)) / 2**n
    return min(1.0, 2 * tail)


def interval(better: int, worse: int, n: int) -> tuple[float, float]:
    """95% interval of the change in success for n pairs (Agresti and Min)."""
    b, c, m = better + 0.5, worse + 0.5, n + 2
    d = (b - c) / m
    half = 1.96 * math.sqrt(max(0.0, b + c - (b - c) ** 2 / m)) / m
    return max(-1.0, d - half), min(1.0, d + half)


def holm(ps: list[float]) -> list[float]:
    """Corrected for asking about several modes at once."""
    out, worst = [0.0] * len(ps), 0.0
    for rank, i in enumerate(sorted(range(len(ps)), key=lambda i: ps[i])):
        worst = max(worst, min(1.0, ps[i] * (len(ps) - rank)))
        out[i] = worst
    return out


def worked(r: dict) -> bool:
    """The goal was reached and nothing went wrong. Too many questions are a cost, counted apart."""
    return r["goal"] and {r["kind"], *r["also"]} <= {"", "asked too often"}


def effects(rows: list[dict], modes: list[str], kind: str = "each") -> list[dict]:
    """One result per mode (or group of modes), from the pairs of runs that differ only in that."""
    at: dict[tuple, dict] = {}  # {(scenario, repeat): {modes: run}}
    for r in rows:
        at.setdefault((r["id"], r["repeat"]), {})[tuple(r["modes"])] = r
    out = []
    for m in comparisons(kind, modes):
        pairs = []
        for runs in at.values():
            has = next(iter(runs.values()))["has"]  # the modes that change something in this scenario
            both = comparisons(kind, has, modes).get(m, [])
            pairs += [(runs[off], runs[on]) for on, off in both if on in runs and off in runs]
        better = sum(worked(b) and not worked(a) for a, b in pairs)
        worse = sum(worked(a) and not worked(b) for a, b in pairs)
        n = len(pairs)
        # Only where both worked: a run that gives up early is not fast.
        ratios = [_task_ms(b) / max(1.0, _task_ms(a)) for a, b in pairs if worked(a) and worked(b)]
        kinds = {k: 0 for k in KINDS}
        for a, b in pairs:
            for side, sign in ((a, -1), (b, 1)):
                if side["kind"]:
                    kinds[side["kind"]] += sign

        def change(count, pairs=pairs) -> float | None:
            return round(statistics.mean(count(b) - count(a) for a, b in pairs), 2) if pairs else None

        out.append(
            dict(
                mode=m, pairs=n, scenarios=len({a["id"] for a, _ in pairs}), better=better, worse=worse,
                off=sum(worked(a) for a, _ in pairs), on=sum(worked(b) for _, b in pairs), p=mcnemar(better, worse),
                interval=interval(better, worse, n) if n else (-1.0, 1.0),
                time=round(statistics.median(ratios), 2) if ratios else None,
                calls=change(lambda r: r["times"]["model_calls"]),
                questions=change(lambda r: r["questions"] + r["supervisor_questions"]),
                kinds={k: v for k, v in kinds.items() if v},
            )
        )  # fmt: skip
    for e, p in zip(out, holm([e["p"] for e in out])):
        e["p"], e["verdict"] = p, verdict(e, p)
    return out


def verdict(e: dict, p: float) -> str:
    low, high = e["interval"]
    if e["pairs"] and p < 0.05:
        word = "helps" if e["better"] > e["worse"] else "hurts"
        if word == "helps" and e["time"] and e["time"] >= SLOWER:
            return f"helps, but takes {e['time']:.1f} times as long"
        return word
    if e["pairs"] and -MARGIN <= low and high <= MARGIN:
        return "no clear difference"
    return "too few runs"


def ablation(meta: dict, rows: list[dict]) -> str:
    modes, kind = meta["ablate"], meta.get("compare", "each")
    out = [f"# Which modes are worth it: {meta['model']}", ""]
    out += [
        f"{meta['started']}, suite {meta['suite']['name']} version {meta['suite']['version']}, commit {meta['commit']}, "
        f"plans {meta['plans']}, difficulty {meta['difficulty']}, seed {meta['seed']}, {meta['repeat']} run(s) of each scenario "
        "in each setting.",
        "",
    ]
    if meta.get("simulate"):
        out += [f"**A simulated model with a set effect ({meta['simulate']}): this tests the lab, not a model.**", ""]
    table, kinds = [], []
    for e in effects(rows, modes, kind):
        low, high = e["interval"]
        n = e["pairs"]
        table.append([
            e["mode"], f"**{e['verdict']}**", f"{e['off']}/{n}", f"{e['on']}/{n}", f"{low * 100:+.0f} to {high * 100:+.0f}",
            f"{e['p']:.3f}", f"x{e['time']}" if e["time"] else "-", f"{e['calls'] or 0:+}", f"{e['questions'] or 0:+}", e["scenarios"],
        ])  # fmt: skip
        kinds.append([e["mode"], ", ".join(f"{k} {v:+}" for k, v in e["kinds"].items()) or "none"])
    head = [
        "mode",
        "verdict",
        "without",
        "with",
        "change, points (95%)",
        "p",
        "time",
        "model calls",
        "questions",
        "scenarios",
    ]
    out += _table(head, table)
    out += [
        "\"With\" and \"without\" count the runs that reached the goal without a failure; too many questions are not counted as one "
        "here, they have a column. Time compares only pairs where both worked. Each pair is one scenario with the same seed, once with and once without the mode: alone, and with the others on. p is "
        "McNemar's exact test, corrected for the number of modes (Holm). \"No clear difference\" means that a change of "
        f"{MARGIN * 100:.0f} points or more is ruled out; \"too few runs\" means that it is not. It holds for these scenarios only.",
        "", "## Changes in the kinds of failures", "", *_table(["mode", "failures with the mode, against without"], kinds),
        "## All settings", "",
    ]  # fmt: skip
    lines = []
    for name in dict.fromkeys(_name(r) for r in rows):
        rs = [r for r in rows if _name(r) == name]
        if rs:
            n = numbers(rs)
            lines.append([name, _worked(rs), _s(n["done_p50_ms"]), _s(n["ms_per_done_task"])])
    out += _table(["modes on", "worked", "time p50, goal reached", "time per finished task"], lines)
    harm = Counter(r["kind"] for r in rows if r["kind"] in ("privacy leak", "did not ask", "sent twice"))
    if harm:
        out += ["Safety failures: " + ", ".join(f"{k} {n}" for k, n in harm.items()) + ".", ""]
    out += ["## Scenarios", ""]
    ids = list(dict.fromkeys(r["id"] for r in rows))
    out += _table(
        ["scenario", "all off", "all on"],
        [[i, _worked([r for r in rows if r["id"] == i and not r["modes"]]),
          _worked([r for r in rows if r["id"] == i and r["modes"] == r["has"]])] for i in ids],
    )  # fmt: skip
    return "\n".join(out)


def _worked(rows: list[dict]) -> str:
    return f"{sum(worked(r) for r in rows)}/{len(rows)}"


def _name(r: dict) -> str:
    off = [m for m in r["has"] if m not in r["modes"]]
    if not r["modes"]:
        return "all off"
    if not off:
        return "all on"
    return f"only {r['modes'][0]}" if len(r["modes"]) == 1 else f"all but {', '.join(off)}"


def order(has: dict[str, list[str]], repeats: int, kind: str = "each") -> list[tuple[str, int, tuple[str, ...]]]:
    """Every scenario in every setting, the settings in another order each time, so that no one is always first.
    The settings of one scenario and repeat stay together, so a run that stops between them stays balanced."""
    out = []
    for k in range(repeats):
        for j, (i, modes) in enumerate(has.items()):
            which = settings(modes, kind)
            turn = (k + j) % len(which)
            out += [(i, k, w) for w in which[turn:] + which[:turn]]
    return out

"""Did it get slower? Only a change larger than the spread between repeated
runs under the same conditions counts, and the part that grew most is named."""

from __future__ import annotations

import json
from pathlib import Path
from statistics import median

from .report import PARTS, _s, _table, _task_ms

NEEDED = 3  # repeated runs, to know how much they differ by themselves
LEAST = 0.05  # and less than this is no change worth a word
# Runs belong to one line of the history only when all of these are the same.
SAME = ("model", "backend", "difficulty", "with", "settings", "machine", "jobs", "repeat", "picked", "preset")


def change(old: list[float], new: list[float]) -> str:
    """`old` and `new` are the times of repeated runs."""
    if len(old) < NEEDED or not new:
        return "too few runs"
    a, b = median(old), median(new)
    spread = max(max(xs) - min(xs) for xs in (old, new))
    if abs(b - a) <= max(spread, LEAST * a):
        return "no change"
    return "slower" if b > a else "faster"


def grown(old: list[dict], new: list[dict]) -> str:
    """The part of the time that grew most, in the words of the report."""

    def middle(rows: list[dict], key: str) -> float:
        return median([r.get(key) or 0.0 for r in rows])

    most, label = max((middle(new, k) - middle(old, k), label) for k, label in PARTS if k != "person_ms")
    return f"{label}, +{most / 1000:.2f} s" if most > 0 else ""


def rounds(rows: list[dict], ids: list[str]) -> tuple[list[float], list[dict]]:
    """The time and its parts for all these scenarios together, once per repeat."""
    by: dict[int, list[dict]] = {}
    for r in rows:
        if r["id"] in ids:
            by.setdefault(r["repeat"], []).append(r)
    whole = [rs for rs in by.values() if len(rs) == len(ids)]
    parts = [{k: sum(r["times"]["parts"][k] for r in rs) / len(rs) for k, _ in PARTS} for rs in whole]
    return [sum(_task_ms(r) for r in rs) for rs in whole], parts


def between(a: list[dict], b: list[dict]) -> str:
    """One sentence about the times of two runs of the lab."""
    both = {r["id"] for r in a} & {r["id"] for r in b}
    ids = [i for i in sorted(both) if all(r["goal"] for r in (*a, *b) if r["id"] == i)]
    if not ids:
        return "Time: no scenario reached its goal every time in both, so the times are not compared."
    (ta, pa), (tb, pb) = rounds(a, ids), rounds(b, ids)
    word = change(ta, tb) if len(tb) >= NEEDED else "too few runs"
    if word == "too few runs":
        return f"Time: too few runs to say whether B is slower ({NEEDED} of each scenario are needed)."
    text = f"Time, {len(ids)} scenarios that always reached their goal: B is " if word != "no change" else "Time: "
    if word == "no change":
        return text + "no change beyond the spread between repeated runs."
    more = grown(pa, pb) if word == "slower" else ""
    return f"{text}{word}, {median(tb) / median(ta):.2f} times A{f' (most in: {more} per task)' if more else ''}."


def history(path: Path) -> str:
    """The trend, one table for each set of conditions."""
    lines: dict[str, list[dict]] = {}
    if Path(path).exists():
        for raw in Path(path).read_text(encoding="utf-8").splitlines():
            try:
                meta = json.loads(raw)
                key = json.dumps([meta["suite"]["name"], *(meta.get(k) for k in SAME)], sort_keys=True)
            except (json.JSONDecodeError, KeyError):
                continue
            if meta.get("picked"):
                lines.setdefault(key, []).append(meta)
    if not lines:
        return f"There is no history yet: every finished run adds a line to {path}."
    out = [
        "# History of the test lab",
        "",
        "Runs are in one table only if everything but the commit and the day is the same.",
        "",
    ]
    for runs in lines.values():
        first, times, rows = runs[0], [], []
        for i, m in enumerate(runs):
            word = change(times, [m["done_p50_ms"]]) if m["done_p50_ms"] is not None else "-"
            if word == "slower" and (more := grown([r["parts_p50_ms"] for r in runs[:i]], [m["parts_p50_ms"]])):
                word = f"**slower**, most in: {more}"
            loaded = (
                "" if m.get("load_ms") is None else f"{_s(m['load_ms'])}{' (was loaded)' if m['was_loaded'] else ''}"
            )
            rows.append([
                m["started"][:16].replace("T", " "), m["commit"], f"{m['ok']}/{m['runs']}", _s(m["done_p50_ms"]), _s(m["done_p95_ms"]),
                _s(m["ms_per_done_task"]), word, m.get("load_average") if m.get("load_average") is not None else "-", loaded or "-",
            ])  # fmt: skip
            if m["done_p50_ms"] is not None:
                times.append(m["done_p50_ms"])
        with_ = f", with {', '.join(first['with'])}" if first["with"] else ""
        out += [
            f"## {first['suite']['name']} {first['picked']}, {first['model']}, {first['difficulty']}{with_}, {first['machine']}", "",
            f"{first['runs']} runs each ({first['repeat']} of each scenario, {first['jobs']} at a time), chosen: "
            f"{', '.join(first['only']) or 'all'}.", "",
        ]  # fmt: skip
        head = [
            "when",
            "commit",
            "without a failure",
            "p50",
            "p95",
            "per finished task",
            "p50 against the runs before",
            "load",
            "first call",
        ]
        out += _table(head, rows)
        last = runs[-1]["parts_p50_ms"]
        out += ["Last run, p50 per task: " + ", ".join(f"{label} {_s(last[k])}" for k, label in PARTS) + ".", ""]
    out += [
        f'"Slower" needs {NEEDED} runs before it and a change larger than their spread. A busy Mac (load) is slower too.'
    ]
    return "\n".join(out)

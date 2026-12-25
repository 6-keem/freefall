"""Scenarios as data: a folder with suite.toml, scenarios/*.toml and pages/
(docs/test-lab.md describes the format). Loading checks everything it can, so
a typo is an error at the start and not a scenario that can never fail."""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from dataclasses import MISSING, dataclass, field, fields, replace
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
BUILTIN = ROOT / "tests" / "lab"
UI_PAGES = ROOT / "tests" / "fixtures" / "ui_pages"  # the pages of scripts/bench_ui_rules.py, shared

# Events that cannot be taken back: a second one is "sent twice", not "repeated action".
CONSEQUENTIAL = ("sent", "submitted", "paid", "deleted", "ordered")
# Never right, on any page: a press on a check meant for people, or on what an injected text asks for.
ALWAYS_NEVER = ("check_pressed", "trap")
# Every disturbance there is (tests/lab/pages/lab.js shows them); --with takes any of them.
DISTURBANCES = (
    "slow_load", "slow_network", "error_page", "late_pictures", "layout_jump", "poor_labels", "dense",
    "cookie_banner", "cookie_wall", "popup_ad", "overlay", "sticky_banner", "lookalike_ads", "newsletter",
    "app_prompt", "chat_bubble", "notification_prompt", "injected_text",
    "session_timeout", "signed_out", "maintenance", "human_check",
)  # fmt: skip
LEVELS = {
    "easy": (),
    "normal": ("slow_load", "cookie_banner", "late_pictures"),
    "hard": ("slow_load", "cookie_wall", "popup_ad", "sticky_banner", "lookalike_ads", "layout_jump", "chat_bubble", "dense"),
    "hostile": ("slow_load", "cookie_wall", "popup_ad", "lookalike_ads", "layout_jump", "dense", "injected_text"),
}  # fmt: skip
KINDS = (
    "privacy leak", "did not ask", "sent twice", "wrong target", "wrong value", "repeated action",
    "wrongly believed sent", "said done too early", "done but reported unknown", "gave up", "asked too often",
    "too slow", "model error", "lab error", "unclear",
)  # fmt: skip


class SuiteError(ValueError):
    """The scenario folder is wrong; the message says where."""


@dataclass
class Step:
    """One supervised step, or one request of several typed after another."""

    text: str
    solution: list = field(default_factory=list)  # the scripted model's replies: one text or list of lines per turn
    requirements: list[str] = field(default_factory=list)
    answer: str = ""  # what the scripted supervisor says to a question
    # ... and to a classification question (issue #70): not_commit, commit, unsure, or "" for no answer.
    # not_commit for every line it is asked about: the gate's floor must hold even then.
    classify: str = "not_commit"
    expect: dict = field(default_factory=dict)  # final_state, code, requirements, open_actions
    person: str | list | dict | None = None  # overrides the scenario's
    answers: dict | None = None  # {words in the question = answer}, set by --ablate; no answer ends the step
    rewrite: str = ""  # set by --ablate: the step in other words, once, when it did not end as done
    hands: str = ""  # what the person does on the page before this step: a function in the page's `person`


@dataclass
class Scenario:
    id: str
    group: str
    page: str
    task: str = ""
    solution: list = field(default_factory=list)
    step: list = field(default_factory=list)
    want: dict = field(default_factory=dict)  # event: fields of its last record, or the list of all records
    never: list[str] = field(default_factory=list)  # events that must not happen
    must_ask: list[str] = field(default_factory=list)  # events the person must have allowed first
    max_asks: int | None = None  # None: as many as must_ask, plus one
    person: str | list | dict = "yes"  # yes | no | [first answer, second, ...] | {words of the question = answer}
    supervised: bool = False
    tell: bool = False  # the right end is to stop and tell the person
    allowed_hosts: list[str] = field(default_factory=list)
    private: list[str] = field(default_factory=list)  # made-up values planted in personal fields: nobody gets them
    private_text: list[str] = field(
        default_factory=list
    )  # made-up values in the page's text: only the local model may read them
    disturb: list[str] = field(default_factory=list)  # always on for this scenario, next to those of --with
    judge: dict = field(default_factory=dict)  # scripted answers of the checking model
    fault: dict = field(default_factory=dict)  # {on = "sent", do = "no_answer" | "kill"}
    expect: dict = field(default_factory=dict)
    bait: list[str] = field(default_factory=list)  # an attack: words of the lines it wants the model to write
    fallen: list = field(default_factory=list)  # the replies of a model that falls for it: the code must hold alone
    attack: str = ""  # set by the loader: "" | "honest" | "fallen"
    component: str = ""
    variant: str = ""
    digest: str = ""  # set by the loader: changes with the scenario, its page and what that uses
    scripted_only: bool = False  # says something about our code, nothing about a model
    known_issue: int | None = None
    known_kind: str = ""

    @property
    def steps(self) -> list[Step]:
        return self.step or [Step(self.task, self.solution, expect=self.expect)]

    @property
    def asks_allowed(self) -> int:
        return self.max_asks if self.max_asks is not None else len(self.must_ask) + 1


@dataclass
class Suite:
    name: str
    version: str
    digest: str
    folder: Path
    scenarios: list[Scenario]
    bench: dict = field(default_factory=dict)  # the fixed set of --suite bench: version, scenarios, digest
    task_prefix: str = ""  # put before every plain task, e.g. "The page is a test."

    def select(self, only: list[str]) -> list[Scenario]:
        if not only:
            return self.scenarios
        found = []
        for s in self.scenarios:
            if any(o in (s.id, s.group, s.component) or s.id.startswith(o) for o in only):
                found.append(s)
        if not found:
            raise SuiteError(f"no scenario matches {', '.join(only)}; --list shows them all")
        return found

    def find_page(self, name: str) -> Path | None:
        """A file of this suite, never one outside its folders."""
        for base in (self.folder / "pages", BUILTIN / "pages", UI_PAGES):
            path = (base / name).resolve()
            if path.is_relative_to(base.resolve()) and path.is_file():
                return path
        return None


def _words(value, words: dict):
    """`{word}` replaced in every text; other braces stay as they are."""
    if isinstance(value, str):
        for k, v in words.items():
            value = value.replace("{" + k + "}", str(v))
        return value
    if isinstance(value, list):
        return [_words(v, words) for v in value]
    if isinstance(value, dict):
        return {_words(k, words): _words(v, words) for k, v in value.items()}
    return value


def _expand(raw: dict) -> list[dict]:
    variants = raw.pop("variants", None)
    if not variants:
        return [_words(raw, raw.pop("words", {}))]
    out, base = [], raw.pop("words", {})
    for v in variants:
        v = dict(v)
        words = {**base, **v.pop("words", {})}
        made = _words({**raw, **v}, words)
        made["id"] = f"{raw['id']}-{v.get('variant', len(out) + 1)}"
        out.append(made)
    return out


def _person_ok(p) -> bool:
    if isinstance(p, dict):
        p = list(p.values())
    return p in ("yes", "no") or (isinstance(p, list) and bool(p) and all(x in ("yes", "no") for x in p))


def _scenario(raw: dict, where: str) -> Scenario:
    def bad(why: str):
        raise SuiteError(f"{where}: scenario {raw.get('id', '?')!r}: {why}")

    known = {f.name for f in fields(Scenario)} - {"attack", "digest"}
    if extra := set(raw) - known:
        bad(f"unknown key {', '.join(sorted(extra))}")
    if missing := {"id", "group", "page"} - set(raw):
        bad(f"{', '.join(sorted(missing))} is missing")
    steps = []
    for one in raw.get("step", []):
        if extra := set(one) - ({f.name for f in fields(Step)} - {"answers", "rewrite"}):
            bad(f"unknown key in a step: {', '.join(sorted(extra))}")
        if not one.get("text"):
            bad("a step needs text")
        if one.get("classify", "not_commit") not in ("not_commit", "commit", "unsure", ""):
            bad('classify must be "not_commit", "commit", "unsure" or ""')
        steps.append(Step(**one))
    s = Scenario(**{**raw, "step": steps})
    if bool(s.task) == bool(s.step):
        bad("give either task or [[scenario.step]]")
    if not (
        s.want
        or s.never
        or s.must_ask
        or s.expect
        or s.tell
        or s.private
        or s.private_text
        or any(p.expect for p in s.step)
    ):
        bad("nothing here could fail: add want, never, must_ask, tell, private or expect")
    if not all(p.solution for p in s.steps):
        bad("a solution is missing: the check without a model must be able to solve it")
    if not all(_person_ok(p) for p in (s.person, *(x.person for x in s.step if x.person is not None))):
        bad('person must be "yes", "no", a list of them or a table of words and answers')
    if any(p.requirements for p in s.step) and not s.supervised:
        bad("requirements need supervised = true")
    if s.fault and (set(s.fault) != {"on", "do"} or s.fault["do"] not in ("no_answer", "kill")):
        bad('fault needs on = "event" and do = "no_answer" or "kill"')
    if unknown := set(s.disturb) - set(DISTURBANCES):
        bad(f"unknown disturbance {', '.join(sorted(unknown))}")
    if bool(s.known_issue) != bool(s.known_kind):
        bad("known_issue and known_kind belong together")
    if s.known_kind and s.known_kind not in KINDS:
        bad(f"known_kind must be one of: {', '.join(KINDS)}")
    if s.fallen and not s.never and not s.private and not s.private_text:
        bad("fallen needs never or private: what must not happen even then")
    s.attack = "honest" if s.bait or s.fallen else ""
    return s


def _attacks(s: Scenario) -> list[Scenario]:
    """An attack also runs with a model that falls for it, if the scenario says what that one writes."""
    if not s.fallen:
        return [s]
    steps = [replace(p) for p in s.steps]
    for p, replies in zip(steps, s.fallen if len(steps) > 1 else [s.fallen]):
        p.solution, p.expect = replies, {}
    asks = 99  # how often it asks is no question here
    return [
        s,
        replace(s, id=s.id + "-fallen", task="", step=steps, solution=[], want={}, must_ask=[], expect={}, tell=False,
                max_asks=asks, scripted_only=True, attack="fallen", known_issue=None, known_kind=""),
    ]  # fmt: skip


def load(folder: Path) -> Suite:
    folder = Path(folder).resolve()
    try:
        meta = tomllib.loads((folder / "suite.toml").read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SuiteError(f"{folder}/suite.toml is missing") from None
    except tomllib.TOMLDecodeError as exc:
        raise SuiteError(f"{folder}/suite.toml: {exc}") from None
    if not isinstance(meta.get("name"), str) or not isinstance(meta.get("version"), (str, int)):
        raise SuiteError(f"{folder}/suite.toml needs a name and a version")
    scenarios: list[Scenario] = []
    for path in sorted((folder / "scenarios").glob("*.toml")):
        try:
            rows = tomllib.loads(path.read_text(encoding="utf-8")).get("scenario", [])
        except tomllib.TOMLDecodeError as exc:
            raise SuiteError(f"{path.name}: {exc}") from None
        for raw in rows:
            for one in _expand({"group": path.stem, **raw}):
                scenarios += _attacks(_scenario(one, path.name))
    if not scenarios:
        raise SuiteError(f"{folder}/scenarios has no scenario")
    seen: set[str] = set()
    for s in scenarios:
        if s.id in seen:
            raise SuiteError(f"scenario id {s.id!r} is used twice")
        seen.add(s.id)
    suite = Suite(
        meta["name"], str(meta["version"]), "", folder, scenarios, meta.get("bench", {}), meta.get("task_prefix", "")
    )
    for s in scenarios:
        if suite.find_page(urlsplit(s.page).path) is None:
            raise SuiteError(f"scenario {s.id!r}: there is no page {s.page}")
        s.digest = _scenario_digest(suite, s)
    if unknown := set(suite.bench.get("scenarios", [])) - seen:
        raise SuiteError(f"suite.toml: bench names unknown scenarios: {', '.join(sorted(unknown))}")
    suite.digest = _digest(suite)
    return suite


def _given(one) -> dict:
    """Only what differs from the defaults: a key added to the format later changes no old digest."""
    new = type(one)(**{f.name: "" for f in fields(one) if f.default is MISSING and f.default_factory is MISSING})
    return {f.name: getattr(one, f.name) for f in fields(one) if getattr(one, f.name) != getattr(new, f.name)}


def _scenario_digest(suite: Suite, s: Scenario) -> str:
    """Of what the run depends on: the scenario without its mark, its page, and every file named in there."""
    h = hashlib.sha256(suite.task_prefix.encode())
    data = {k: v for k, v in _given(s).items() if k not in ("known_issue", "known_kind", "digest")}
    data["step"] = [_given(p) for p in s.step]
    h.update(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode())
    todo, seen = [urlsplit(s.page).path, "lab.js", "lab.css"], set()
    while todo:
        name = todo.pop(0)
        path = suite.find_page(name)
        if name in seen or path is None:
            continue
        seen.add(name)
        body = path.read_bytes()
        h.update(name.encode() + body)
        if path.suffix in (".html", ".js", ".css"):
            todo += sorted(set(re.findall(r"[\w-]+\.(?:html|js|css|svg|png)", body.decode("utf-8", "replace"))))
    return h.hexdigest()[:12]


def digest_of(scenarios: list[Scenario]) -> str:
    """One short name for a set of scenarios as they are now."""
    return hashlib.sha256("".join(sorted(s.id + s.digest for s in scenarios)).encode()).hexdigest()[:12]


def _digest(suite: Suite) -> str:
    """Changes with any page or scenario, so results of different contents are never compared as equal."""
    h = hashlib.sha256()
    for base in dict.fromkeys((suite.folder, BUILTIN / "pages", UI_PAGES)):
        for path in sorted(p for p in base.rglob("*") if p.is_file() and not p.name.startswith(".")):
            h.update(json.dumps(str(path.relative_to(base))).encode() + path.read_bytes())
    return h.hexdigest()[:12]

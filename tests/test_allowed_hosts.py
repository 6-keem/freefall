"""allowed_hosts (safety/hosts.py): * is one whole DNS label; a line acts in a
browser only on an allowed host, and `open` opens only allowed links."""

import asyncio
from io import BytesIO

import pytest
from PIL import Image

from freefall.brain import BrainConfig
from freefall.config import ConfigError, load_config
from freefall.safety.hosts import allowed, check_pattern, matches, refusal

PATTERN = "www.example.*.ac.jp"


@pytest.mark.parametrize(
    "host",
    ["www.example.foo.ac.jp", "WWW.Example.Bar.AC.JP", "www.example.foo.ac.jp.", "www.example.xn--r8jz45g.ac.jp"],
)
def test_star_matches_one_label(host):
    assert matches(host, PATTERN)


@pytest.mark.parametrize(
    "host",
    [
        "www.example.a.b.ac.jp",
        "www.example.ac.jp",
        "www.examples.foo.ac.jp",
        "evil.com",
        "www.example.foo.ac.jp.evil.com",
        "",
    ],
)
def test_star_never_matches_more_or_fewer_labels(host):
    assert not matches(host, PATTERN)


def test_unicode_and_punycode_are_the_same_host():
    assert matches("www.example.例え.ac.jp", "www.example.xn--r8jz45g.ac.jp")
    assert matches("www.example.xn--r8jz45g.ac.jp", "www.example.例え.ac.jp")
    assert not matches("www.example.*.ac.jp", PATTERN)  # a host is never a pattern


@pytest.mark.parametrize("bad", ["www.ex*.ac.jp", "www..ac.jp", "https://www.example.ac.jp", "", "a b.jp"])
def test_bad_patterns_are_refused(bad):
    with pytest.raises(ValueError):
        check_pattern(bad)


def test_config_checks_patterns(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('allowed_hosts = ["www.example.*.ac.jp"]\n', encoding="utf-8")
    assert load_config(path).allowed_hosts == [PATTERN]
    path.write_text('allowed_hosts = ["www.ex*.ac.jp"]\n', encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


def test_refusal_rules():
    p = [PATTERN]
    assert refusal("click", None, "com.google.Chrome", "www.example.foo.ac.jp", p) is None
    assert "not in allowed_hosts" in refusal("click", None, "com.google.Chrome", "evil.com", p)
    assert "could not be read" in refusal("type", "x", "com.apple.Safari", None, p)
    assert "unknown" in refusal("click", None, None, None, p)
    assert refusal("click", None, "com.apple.Notes", None, p) is None  # not a browser
    assert refusal("open", "https://www.example.foo.ac.jp/entry", None, None, p) is None
    assert "not in allowed_hosts" in refusal("open", "https://evil.com/x", None, None, p)
    assert refusal("open", "Safari", None, None, p) is None
    assert refusal("open", "file:///etc/passwd", None, None, p) is not None
    assert refusal("click", None, None, None, []) is None  # off
    assert allowed("www.example.x.ac.jp", ["other.jp", PATTERN])


def _session(tmp_path, **cfg):
    from freefall.config import Config
    from freefall.server.session import Session

    return Session(Config(provider="fake:demo", decider="fake", data_dir=str(tmp_path / "data"), **cfg))


def test_a_line_on_a_page_outside_allowed_hosts_stops_the_task(tmp_path):
    from freefall.commands import parse_line

    s = _session(tmp_path, allowed_hosts=[PATTERN])
    try:
        b = s.brain(planning=True)
        assert b.cfg.allowed_hosts == [PATTERN]
        s.state.update(frontmost_bundle="com.google.Chrome", frontmost_host="evil.com")
        cmd = parse_line("click 10 10", width=1280, height=800)
        assert "evil.com is not in allowed_hosts" in b._host_refusal(cmd)
        s.state["frontmost_host"] = "www.example.foo.ac.jp"
        assert b._host_refusal(cmd) is None
        # A task may narrow it further (MCP allowed_hosts); both lists apply.
        nb = s.brain(planning=True, allowed_hosts=["www.example.bar.ac.jp"])
        assert "not in allowed_hosts" in nb._host_refusal(cmd)
    finally:
        s.tasks.close()


def _refused_run(config=None):
    from freefall.act.executor import Executor
    from freefall.act.quartz import DryRunBackend
    from freefall.brain import Brain
    from freefall.capture.ring import FrameRing
    from freefall.clock import SessionClock
    from freefall.decide.fake import FakeDecider
    from freefall.providers.fake import FakeProvider
    from freefall.safety.gate import SafetyGate
    from freefall.safety.killswitch import KillSwitch
    from freefall.types import Frame

    clock, ring, backend, ks = SessionClock(), FrameRing(), DryRunBackend(), KillSwitch()
    buf = BytesIO()
    Image.new("RGB", (1280, 800), "white").save(buf, "JPEG")
    ring.push(Frame(buf.getvalue(), 1280, 800, 0.0, seq=1))
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    brain = Brain(
        provider=FakeProvider(script='open "https://evil.com/login"\nclick 10 10\ndone "ok"\n'),
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider),
        clock=clock,
        killswitch=ks,
        config=config
        or BrainConfig(max_turns=1, verify_done=False, early_done_threshold=None, allowed_hosts=[PATTERN]),
        printer=lambda _: None,
    )
    result = asyncio.run(brain.run("open the entry page"))
    assert backend.posted == [] and result.status != "done"
    assert "evil.com is not in allowed_hosts" in brain.confirmed[0]
    return brain


def test_the_refusal_runs_nothing_and_says_why():
    _refused_run()


def test_the_refused_step_names_the_host_in_the_step_and_the_receipt(tmp_path):
    import json

    brain = _refused_run(
        config=BrainConfig(
            max_turns=1,
            verify_done=False,
            early_done_threshold=None,
            allowed_hosts=[PATTERN],
            receipts_dir=str(tmp_path / "receipts"),
            receipt_id="task-3",
        )
    )
    refused = [t for t in brain.timings if t.extra.get("host_refused")]
    assert refused and "evil.com" in refused[0].extra["refusal"]
    step = json.loads(open(brain.receipt_path, encoding="utf-8").read())["steps"][0]
    assert step["ack"] == "refused" and "evil.com is not in allowed_hosts" in step["reason"]
    assert "evil.com" in brain.outcome.reason

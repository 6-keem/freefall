"""log_redacted (on by default): run logs keep no typed text, prompt, reply,
transcript or accessibility text (telemetry.scrub). All values are invented."""

import json

from freefall.clock import SessionClock
from freefall.config import Config
from freefall.telemetry import Telemetry, iter_run, scrub


def test_scrub():
    assert scrub('type "山田 太郎"', "line") == 'type "[5 chars]"'
    assert scrub("the planner context with taro@example.com", "context") == "[41 chars]"
    assert scrub(["a reply", "more"], "prose") == ["[7 chars]", "[4 chars]"]
    assert scrub("sent to taro@example.com, 〒100-0001", "note") == "sent to [EMAIL], 〒[POSTAL]"
    assert scrub({"nested": {"text": "secret words"}}) == {"nested": {"text": "[12 chars]"}}
    assert scrub(12.5, "ms") == 12.5


def test_a_redacted_log_holds_no_values(tmp_path):
    t = Telemetry(tmp_path, SessionClock(), redacted=True)
    t.event("turn", context="#3 textfield 氏名 = 山田 太郎", turn=1)
    t.event("action", line='type #3 "山田 太郎"', verdict="allow", ms=3.2)
    t.event("turn_done", text='type "090-1234-5678"\ndone "ok"', input_tokens=120)
    t.close()
    raw = t.path.read_text(encoding="utf-8")
    assert "山田" not in raw and "090-1234-5678" not in raw
    rows = list(iter_run(t.path))
    assert rows[1]["verdict"] == "allow" and rows[2]["input_tokens"] == 120
    assert json.loads(raw.splitlines()[0])["type"] == "turn"


def test_on_by_default_and_off_keeps_values(tmp_path):
    assert Config().log_redacted is True
    t = Telemetry(tmp_path, SessionClock(), redacted=False)
    t.event("action", line='type "hello"', says="call 090-1234-5678")
    t.close()
    raw = t.path.read_text(encoding="utf-8")
    # Typed text is never stored (typed_text.py); the rest is, when it is off.
    assert "hello" not in raw and "090-1234-5678" in raw

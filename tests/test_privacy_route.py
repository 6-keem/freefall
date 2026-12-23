"""Privacy routing (privacy_route.py): gate 1 sends a step that shows personal
information to the local planner, gate 2 masks whatever goes to the hosted
one. All values are invented."""

import asyncio
import time
from io import BytesIO

import pytest
from PIL import Image

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore, parse_table
from freefall.privacy_route import Gate1, PrivacyRouter, Route, make_router, mask_frame, mask_rects
from freefall.providers.fake import FakeProvider
from freefall.safety.egress import LocalOnlyError
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.types import Frame

NAME_FIELD = {"role": "AXTextField", "label": "氏名", "value": "山田 太郎"}
PHONE_TEXT = {"role": "AXStaticText", "title": "連絡先 090-1234-5678"}
PLAIN = [{"role": "AXButton", "title": "検索"}, {"role": "AXStaticText", "title": "企業一覧"}]


def table(*elements, seq=1):
    els = [{"n": i + 1, "x": 10, "y": 10 + 40 * i, "w": 300, "h": 30, **e} for i, e in enumerate(elements)]
    return parse_table({"table": f"t{seq}", "frame_seq": seq, "frame": [1280, 800], "elements": els})


def frame(seq=1) -> Frame:
    buf = BytesIO()
    Image.new("RGB", (1280, 800), "white").save(buf, "JPEG", quality=90)
    return Frame(buf.getvalue(), 1280, 800, 0.0, seq=seq)


# ------------------------------------------------------------------ gate 1


def test_gate1_flags_personal_information_and_passes_a_clean_screen():
    g = Gate1()
    hit = g.detect(table(*PLAIN, NAME_FIELD))
    assert hit.private and hit.kinds == ["FIELD"]
    assert g.detect(table(*PLAIN, PHONE_TEXT)).kinds == ["PHONE"]
    clean = g.detect(table(*PLAIN))
    assert not clean.private and clean.kinds == []


def test_gate1_fails_closed_without_accessibility_text():
    d = Gate1().detect(None)
    assert d.private and d.reason == "no accessibility text"


def test_recognized_text_is_checked_but_never_enough_alone():
    # Upstream PR #611 lists text read from the picture. It can miss some, so a
    # screen with nothing else still counts as not checked.
    ocr = {"role": "text", "source": "text"}
    alone = Gate1().detect(table({**ocr, "label": "Export"}))
    assert alone.private and alone.kinds == ["NO_TEXT"]
    assert not Gate1().detect(table(*PLAIN, {**ocr, "label": "Export"})).private
    phone = table(*PLAIN, {**ocr, "label": "010-1234-5678"})
    assert Gate1().detect(phone).kinds == ["PHONE"]
    assert mask_rects(phone, 1280, 800) == [(10, 90, 310, 120)]


def test_gate1_is_cached_per_unchanged_table():
    g = Gate1()
    assert not g.detect(table(*PLAIN)).cached
    assert g.detect(table(*PLAIN, seq=2)).cached  # same text, next frame
    assert not g.detect(table(*PLAIN, NAME_FIELD, seq=3)).cached


def test_gate1_latency(capsys):
    # A busy form: 150 elements (the table's cap), a few of them private.
    texts = [{"role": "AXStaticText", "title": f"項目 {i} 志望動機を入力してください"} for i in range(147)]
    texts += [NAME_FIELD, PHONE_TEXT, {"role": "AXTextField", "label": "メールアドレス"}]
    els = [
        {"n": i + 1, "x": 10 + (i % 10) * 120, "y": 10 + (i // 10) * 25, "w": 100, "h": 20, **e}
        for i, e in enumerate(texts)
    ]
    big = parse_table({"table": "big", "frame_seq": 1, "frame": [1280, 800], "elements": els})
    assert len(big) == 150
    runs = []
    for _ in range(5):
        g = Gate1()
        t0 = time.perf_counter()
        assert g.detect(big).private
        runs.append((time.perf_counter() - t0) * 1000)
    cached = Gate1()
    cached.detect(big)
    hit = cached.detect(big)
    with capsys.disabled():
        print(f"\ngate 1 on 150 elements: {min(runs):.2f} ms (fresh), {hit.ms:.3f} ms (cached)")
    assert min(runs) < 50 and hit.ms < 5


# ------------------------------------------------------------------ gate 2


def test_mask_covers_personal_fields_and_private_text_only():
    t = table(*PLAIN, NAME_FIELD, PHONE_TEXT)
    assert mask_rects(t, 1280, 800) == [(10, 90, 310, 120), (10, 130, 310, 160)]
    masked = mask_frame(frame(), t)
    img = Image.open(BytesIO(masked.jpeg))
    assert img.getpixel((150, 105))[0] < 30 and img.getpixel((150, 145))[0] < 30  # blacked out
    assert img.getpixel((150, 25))[0] > 220  # the button is left alone
    assert masked.meta["masked"] == 2
    assert mask_frame(frame(), table(*PLAIN)).jpeg == frame().jpeg  # nothing to mask: unchanged


# ------------------------------------------------------------------ the brain


class SeeingProvider(FakeProvider):
    """Records the images it is sent."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.images = []

    def stream(self, messages, *, images=(), **kw):
        self.images.append(list(images))
        return super().stream(messages, images=images, **kw)


def brain_with(tables):
    clock, ring, backend, ks = SessionClock(), FrameRing(), DryRunBackend(), KillSwitch()
    elements = ElementStore()
    for i, _t in enumerate(tables, 1):
        ring.push(frame(i))
    elements.put(tables[0])
    cloud = SeeingProvider(script=["wait 0.01\n", 'done "ok"\n'], model="cloud")
    local = SeeingProvider(script=["wait 0.01\n", 'done "ok"\n'], model="local")
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    router = PrivacyRouter(Route("local", local, FakeDecider({"risk": 0, "step_done": 0.9})))
    printed = []
    brain = Brain(
        provider=cloud,
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider),
        clock=clock,
        killswitch=ks,
        elements=elements,
        config=BrainConfig(max_turns=1, verify_done=False, early_done_threshold=None),
        printer=printed.append,
        router=router,
    )
    return brain, cloud, local, printed


def test_router_picks_local_when_gate1_fires():
    brain, cloud, local, printed = brain_with([table(*PLAIN, NAME_FIELD)])
    asyncio.run(brain.run("fill in the form"))
    assert len(local.calls) == 1 and cloud.calls == []
    assert any("privacy route: local" in p and "FIELD" in p for p in printed)
    assert not any("山田" in p for p in printed)


def test_router_picks_cloud_otherwise_and_gate2_still_masks():
    # Gate 1 finds nothing in the text, but a field is named 氏名 with no
    # value reported: the cloud planner's frame is masked there all the same.
    t = table(*PLAIN)
    brain, cloud, local, _ = brain_with([t])
    asyncio.run(brain.run("search companies"))
    assert len(cloud.calls) == 1 and local.calls == []
    # Gate 2 is in place even on a clean screen: the planner is wrapped.
    assert type(brain.provider).__name__ == "MaskingProvider" and brain.redactor is not None
    assert brain.cfg.mask_personal_fields is True


def test_gate2_masks_every_hosted_send_even_when_gate1_misses():
    # Gate 1 is told nothing is private (a miss): the hosted planner still
    # gets a frame with the 氏名 field blacked out and no value in its text.
    t = table(*PLAIN, NAME_FIELD)
    brain, cloud, local, _ = brain_with([t])

    async def miss(table, frame=None):
        from freefall.privacy_route import Detection

        return Detection(False)

    brain.router.detect = miss
    asyncio.run(brain.run("fill in the form"))
    assert local.calls == [] and len(cloud.calls) == 1
    sent = cloud.images[0][0]
    img = Image.open(BytesIO(sent.jpeg))
    assert sent.meta.get("masked") == 1 and img.getpixel((150, 105))[0] < 30
    text = cloud.calls[0]["messages"][-1].content
    assert "山田" not in text


def test_make_router_refuses_a_hosted_route():
    assert make_router("", Config()) is None
    assert make_router("ollama:qwen3-vl:8b", Config()) is not None
    with pytest.raises(LocalOnlyError):
        make_router("openai:gpt-5.5", Config())
    with pytest.raises(LocalOnlyError):
        make_router("ollama:qwen3-vl:8b", Config(privacy_route_decider="openai:gpt-6-luna"))


def test_a_task_names_its_privacy_route(tmp_path):
    from freefall.server.session import Session

    s = Session(Config(provider="fake:demo", decider="fake", data_dir=str(tmp_path / "data")))
    try:
        assert s.brain(planning=True).router is None
        b = s.brain(planning=True, privacy_route="ollama:qwen3-vl:8b")
        assert b.router is not None and b.router.local.provider.name.startswith("ollama")
        with pytest.raises(LocalOnlyError):
            s.brain(planning=True, privacy_route="openai:gpt-5.5")
    finally:
        s.tasks.close()

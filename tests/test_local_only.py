"""local_only: nothing is built that would send data off this computer
(safety/egress.require_local), and a local planner with no decider named gets
the offline checker (public #1220, PR #1247)."""

import asyncio

import pytest

from freefall.audio.stt import make_stt
from freefall.types import DisplayGeometry
from freefall.config import Config, load_config
from freefall.decide import get_decider
from freefall.live import make_backend
from freefall.point import get_pointer
from freefall.providers import get_provider
from freefall.safety.egress import LocalOnlyError
from freefall.server.session import Session

LOCAL_PLANNER = "ollama:qwen3-vl:8b"


def strict(**kw) -> Config:
    return Config(local_only=True, **kw)


@pytest.mark.parametrize(
    "build",
    [
        lambda c: get_provider("openai:gpt-5.5", c),
        lambda c: get_provider("openrouter:anthropic/claude-haiku-5.5", c),
        lambda c: get_provider(
            "ollama:qwen3-vl:8b", Config(local_only=True, base_urls={"ollama": "https://x.example"})
        ),
        lambda c: get_decider("openai:gpt-6-luna", c),
        lambda c: get_decider("structured:openai:gpt-5.5", c),
        lambda c: make_stt("openai:gpt-4o-mini-transcribe", c),
        lambda c: get_pointer("dexter:wss://pointer.example.com/ws", c),
        lambda c: make_backend("gemini-live:gemini-live-1", c),
        lambda c: make_backend(None, c),  # the default Live model is hosted
    ],
)
def test_each_hosted_path_is_refused(build, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-FAKE-not-a-key")
    with pytest.raises(LocalOnlyError, match="local_only is on"):
        build(strict())


def test_local_backends_are_built():
    c = strict()
    assert get_provider(LOCAL_PLANNER, c) is not None
    assert get_provider("fake:demo", c) is not None
    assert get_decider("local", c) is not None
    assert get_decider(f"structured:{LOCAL_PLANNER}", c) is not None
    assert make_stt("off", c) is not None
    assert get_pointer("dexter:ws://127.0.0.1:8770/ws", c) is not None


def test_off_by_default_changes_nothing():
    assert Config().local_only is False
    assert get_decider("openai:gpt-6-luna", Config()) is not None


def test_config_env_and_working_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("FREEFALL_LOCAL_ONLY", raising=False)
    path = tmp_path / "c.toml"
    path.write_text("local_only = true\n", encoding="utf-8")
    assert load_config(path).local_only is True
    path.write_text("", encoding="utf-8")
    monkeypatch.setenv("FREEFALL_LOCAL_ONLY", "1")
    assert load_config(path).local_only is True


def test_working_folder_config_cannot_turn_it_off(tmp_path, monkeypatch):
    from freefall import config as config_mod

    monkeypatch.delenv("FREEFALL_LOCAL_ONLY", raising=False)
    user = tmp_path / "user.toml"
    user.write_text("local_only = true\n", encoding="utf-8")
    cwd = tmp_path / "freefall.toml"
    cwd.write_text("local_only = false\n", encoding="utf-8")
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [user, cwd])
    monkeypatch.setattr(config_mod, "CWD_CONFIG", cwd)
    assert load_config().local_only is True


def session(tmp_path, **cfg) -> Session:
    return Session(Config(data_dir=str(tmp_path / "data"), **cfg))


def test_openai_key_in_env_does_not_make_a_cloud_decider(tmp_path, monkeypatch):
    # The planner is local (an MCP caller picked it); cfg.decider is the
    # hosted default the user never named. The task gets the offline checker.
    monkeypatch.setenv("OPENAI_API_KEY", "sk-FAKE-not-a-key")
    s = session(tmp_path, provider="openai:gpt-5.5")
    try:
        b = s.brain(LOCAL_PLANNER, planning=True)
        assert type(b.decider).__module__ == "freefall.decide.local"
    finally:
        s.tasks.close()


def test_a_named_hosted_decider_is_kept_unless_local_only(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-FAKE-not-a-key")
    s = session(tmp_path, provider="openai:gpt-5.5")
    s.cfg.named = frozenset({"decider"})
    try:
        assert type(s.brain(LOCAL_PLANNER, planning=True).decider).__module__ != "freefall.decide.local"
        b = s.brain(LOCAL_PLANNER, planning=True, local_only=True)
        assert type(b.decider).__module__ == "freefall.decide.local"
    finally:
        s.tasks.close()


def test_task_local_only_refuses_a_hosted_planner(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-FAKE-not-a-key")
    s = session(tmp_path, provider="openai:gpt-5.5", decider="local")
    try:
        with pytest.raises(LocalOnlyError):
            s.brain(planning=True, local_only=True)
        with pytest.raises(LocalOnlyError):
            s.brain(planning=True, decider="openai:gpt-6-luna", local_only=True)
        assert s.brain(LOCAL_PLANNER, planning=True, local_only=True) is not None
        assert s.cfg.local_only is False  # the session's own config is unchanged
    finally:
        s.tasks.close()


def test_mcp_run_task_with_local_only_fails_with_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)  # the refusal comes before the key check
    # No real screen: a headless or locked machine has no display to pick.
    monkeypatch.setattr("freefall.capture.displays.pick_display", lambda _: DisplayGeometry(1, 0, 0, 128, 96, 1))
    monkeypatch.setattr("freefall.capture.backends.make_backend", lambda *_: object())
    monkeypatch.setattr("freefall.capture.capturer.Capturer.start", lambda self: self)
    monkeypatch.setattr("freefall.capture.capturer.Capturer.stop", lambda self: None)

    async def go():
        s = session(tmp_path, provider="openai:gpt-5.5", decider="local")
        try:
            await s.create({"modes": ["dry-run"], "mode": "dry-run"})
            with pytest.raises(LocalOnlyError, match="local_only is on"):
                await s.call(
                    "run_task", text="write a summary of the quarterly report", mode="dry-run", local_only=True
                )
        finally:
            s.tasks.close()

    asyncio.run(go())


def test_cli_flag_turns_it_on(monkeypatch):
    from freefall.cli import _config_from_args, build_parser

    monkeypatch.delenv("FREEFALL_LOCAL_ONLY", raising=False)
    args = build_parser().parse_args(["serve", "--local-only", "--provider", LOCAL_PLANNER])
    cfg = _config_from_args(args)
    assert cfg.local_only is True and cfg.decider == "local"

"""Which providers and deciders a caller may pick (public #957).

An MCP caller can name a provider or a decider for a task (`freefall_run_task`),
and the session client names the Live provider (`live.start`). Both choose
where screen frames and the microphone go, so the brain checks them against
the user's own configuration instead of taking the caller's word:

- the spec the brain itself runs with (`provider`, `decider`,
  `live_provider`), from the user's config, the environment or the launch
  flags;
- the specs the user lists in `allowed_providers` / `allowed_deciders`
  (user config or environment only: a cloned repo's config cannot add any,
  config.CWD_CONFIG_UNTRUSTED). An entry without a model (`openrouter`)
  allows any model of that vendor except an Ollama cloud tag, which passes
  only on its exact entry (`ollama:gemma4:cloud`); `*` allows any spec (the
  user opts out of the check);
- local ones that send nothing off this computer: the offline deciders, the
  scripted `fake` provider, and self-hosted servers (Ollama, LM Studio,
  vLLM, OpenAI-compatible, Nemotron) whose configured address is loopback or
  on the user's own network (`local_networks`, safety/lan.py).

Anything else is refused with a ValueError that says what is allowed. It is
never replaced by another backend.
"""

from __future__ import annotations

from dataclasses import replace
from urllib.parse import urlsplit

from ..config import Config, ConfigError, split_spec
from .lan import host_is_local

# Deciders that never call out: the offline keyword check and the test fake.
OFFLINE_DECIDERS = frozenset({"local", "heuristic", "none", "fake"})
# Providers that replay a script and send nothing anywhere.
OFFLINE_PROVIDERS = frozenset({"fake"})
# Vendors that talk to a server the user runs: local only when its configured
# address is loopback (Config.base_url, which the user config sets).
SELF_HOSTED = frozenset({"openai-compatible", "ollama", "lmstudio", "vllm", "nemotron"})


def _loopback_server(cfg: Config, vendor: str) -> bool:
    try:
        url = cfg.base_url(vendor)
    except ValueError:
        return False
    if not url and vendor == "nemotron":
        url = "http://127.0.0.1:8000/v1"  # decide/nemotron.py's default
    return host_is_local(urlsplit(url).hostname, cfg.local_networks)


def is_local(kind: str, spec: str, cfg: Config) -> bool:
    """True when `spec` keeps everything on this computer. An Ollama cloud tag
    never does, whatever server answers it: a caller may then pick it only
    when the user configured it (check)."""
    if _ollama_cloud(spec):
        return False
    vendor, rest = split_spec(spec)
    if kind == "decider":
        if vendor in OFFLINE_DECIDERS:
            return True
        if vendor == "structured":  # structured:<provider spec>
            return bool(rest) and is_local("provider", rest, cfg)
        return vendor in SELF_HOSTED and _loopback_server(cfg, vendor)
    if vendor in OFFLINE_PROVIDERS:
        return True
    return vendor in SELF_HOSTED and _loopback_server(cfg, vendor)


# Speech-to-text that sends no audio anywhere: the scripted fake, and "off"
# (push to talk refused, audio/stt.py SpeechOff).
OFFLINE_STT = frozenset({"fake", "off"})


def stt_is_local(spec: str, cfg: Config) -> bool:
    """True when speech-to-text `spec` keeps the voice on this computer."""
    from ..audio import local_speech
    from ..audio.stt import LOCAL_VENDOR

    vendor, _ = split_spec(spec)
    if vendor in OFFLINE_STT or vendor == LOCAL_VENDOR or local_speech.is_local(spec):
        # whisper-local only ever talks to a loopback server (stt.loopback_url).
        return True
    return vendor == "openai-compatible" and _loopback_server(cfg, vendor)


class LocalOnlyError(ConfigError):
    """`local_only` is on and a job would send data to another computer."""


def require_local(kind: str, spec: str, cfg: Config | None) -> None:
    """With `cfg.local_only`, refuse a `kind` (provider, decider, live
    provider, stt, pointer) that would send anything off this computer.
    Called where each one is built, so no path builds a hosted one."""
    if cfg is None or not getattr(cfg, "local_only", False):
        return
    if kind == "stt":
        ok = stt_is_local(spec, cfg)
    elif kind == "pointer":
        ok = _pointer_is_local(spec, cfg)
    else:
        ok = is_local("decider" if kind == "decider" else "provider", spec, cfg)
    if not ok:
        raise LocalOnlyError(
            f"local_only is on: the {kind} {spec!r} would send data off this computer. "
            "Pick one that runs here (ollama, lmstudio, vllm or openai-compatible at a loopback address; "
            "decider local; stt whisper-local, parakeet or off)"
        )


def _pointer_is_local(spec: str, cfg: Config) -> bool:
    from ..point import pointer_url

    try:
        return host_is_local(urlsplit(pointer_url(spec, cfg)).hostname, cfg.local_networks)
    except Exception:  # anything unclear is remote; never break session.created
        return False


def _ollama_cloud(spec: str) -> bool:
    """An Ollama cloud model (`gemma4:cloud`, `qwen3-vl:235b-cloud`): the server
    on this computer passes its requests on to Ollama's servers. Ollama also
    answers as `openai-compatible`, so the tag counts for every vendor."""
    return spec.strip().lower().endswith((":cloud", "-cloud"))


def screen_stays_local(cfg: Config) -> bool:
    """True when, outside Live, no frame or app text leaves this computer
    (public #2045): every planner and decider in use or open to an MCP caller
    is local, and so is the pointer. Only the brain can say this: a server's
    address may come from the shell it was started in. Unsure means False.
    A server on the user's network (`local_networks`) counts as local
    elsewhere, but the frames do leave this computer: False here.
    It only reports: it changes nothing in `cfg` and no gate reads it."""
    try:
        here = replace(cfg, local_networks=["127.0.0.0/8", "::1/128"])
        planners = [s for s in configured("provider", cfg) if isinstance(s, str) and s.strip()]
        deciders = [s for s in configured("decider", cfg) if isinstance(s, str) and s.strip()]
        planners += [s for s in [cfg.privacy_route] if s.strip()]
        deciders += [s for s in (cfg.privacy_route_decider, cfg.privacy_check_model) if s.strip()]
        pointer = (cfg.pointer or "").strip()
        return (
            all(is_local("provider", s, here) for s in planners)
            and all(is_local("decider", s, here) for s in deciders)
            and (pointer.lower() in ("", "off", "none") or _pointer_is_local(pointer, here))
            # A caller may also pick any server on the user's network (check).
            and all(_loopback_server(here, v) or not _loopback_server(cfg, v) for v in SELF_HOSTED)
        )
    except Exception:  # unsure: say the screen may leave
        return False


def keep_local(cfg: Config) -> list[str]:
    """A planner on this computer keeps every job on it (public #1220).

    With Ollama, LM Studio, vLLM or another loopback server as the planner,
    the default safety checker (an OpenAI model) and the default speech-to-text
    (OpenAI) are not used just because a key for them is in the environment.
    The safety check falls back to the offline 'local' checker, and push to
    talk is off until a speech model on this computer is picked. A job the user
    named (config file, FREEFALL_* variable or flag, `cfg.named`) keeps
    what they named. Changes `cfg`; returns what it changed, in plain words.
    """
    if not is_local("provider", cfg.provider, cfg):
        return []
    return keep_unnamed_local(
        cfg, f"your model {cfg.provider} runs on this computer", "Settings > Voice, or --stt parakeet:v3"
    )


def keep_unnamed_local(cfg: Config, why: str, voice_hint: str = "--stt parakeet:v3") -> list[str]:
    """The safety check and speech-to-text the user did not name stay on this
    computer: the offline 'local' checker, and push to talk off. Used by
    keep_local, and by `serve --only-named-hosted` (the Windows client's
    bundled brain, which inherits the shell's keys: a key in the environment
    alone never sends anything to that company). `why` starts each note.
    Changes `cfg`; returns what it changed, in plain words.
    """
    notes = []
    if "decider" not in cfg.named and not is_local("decider", cfg.decider, cfg):
        notes.append(
            f"{why}, so the safety check uses the offline 'local' "
            f"checker instead of {cfg.decider} (set decider to choose a hosted one)"
        )
        cfg.decider = "local"
    if "stt" not in cfg.named and not stt_is_local(cfg.stt, cfg):
        notes.append(
            f"{why}, so push to talk does not send your voice to "
            f"{cfg.stt}: pick a speech model on this computer ({voice_hint}), "
            "or set stt to choose a hosted one"
        )
        cfg.stt = "off"
    return notes


def _same(spec: str, allowed: str) -> bool:
    if allowed.strip() == "*":
        return True
    if _ollama_cloud(spec):
        # A bare vendor entry (`ollama`) is about a server the user runs: it
        # never lets a caller pick a model that server sends off this computer.
        # A cloud tag passes only on the user's exact entry.
        return spec == allowed.strip()
    vendor, rest = split_spec(spec)
    a_vendor, a_rest = split_spec(allowed)
    if not a_vendor or vendor != a_vendor:
        return False
    return not a_rest or rest == a_rest


def configured(kind: str, cfg: Config) -> list[str]:
    """The specs the user chose for `kind`: provider, decider or live provider."""
    if kind == "decider":
        return [cfg.decider, *cfg.allowed_deciders]
    if kind == "live provider":
        return [cfg.live_provider, *cfg.allowed_providers]
    return [cfg.provider, *cfg.allowed_providers]


def check(kind: str, spec: object, cfg: Config) -> str:
    """`spec` if the user configured it or it is local, else ValueError."""
    if not isinstance(spec, str) or not spec.strip() or len(spec) > 256:
        raise ValueError(f"invalid {kind}")
    spec = spec.strip()
    allowed = [s for s in configured(kind, cfg) if isinstance(s, str) and s.strip()]
    if any(_same(spec, a) for a in allowed) or is_local(kind, spec, cfg):
        return spec
    setting = "allowed_deciders" if kind == "decider" else "allowed_providers"
    raise ValueError(
        f"{kind} {spec!r} is not allowed: a caller can choose only {', '.join(repr(a) for a in allowed)}"
        f" (add others to {setting} in your config) or one that stays on this computer"
    )

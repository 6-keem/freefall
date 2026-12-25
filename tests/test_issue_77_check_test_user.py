"""scripts/check_test_user.sh (issue #77) with stand-ins for every system
command: a fake HOME, a fake /Applications and stub programs first on PATH,
switched by FAKE_* variables. Nothing here reads the real user's settings."""

import json
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "check_test_user.sh"

BASH = shutil.which("bash")
if BASH is None:
    pytest.skip("needs bash", allow_module_level=True)

PLUTIL = f"""#!{sys.executable}
import json, plistlib, sys
key, path = sys.argv[2], sys.argv[4]
try:
    data = open(path, "rb").read()
    value = json.loads(data) if data.lstrip().startswith(b"{{") else plistlib.loads(data)
    for part in key.split("."):
        value = value[part]
except Exception:
    sys.exit(1)
print(str(value).lower() if isinstance(value, bool) else value)
"""

STUBS = {
    "id": 'case "$1" in -u) echo "${FAKE_UID:-502}" ;; -un) echo tester ;; -Gn) echo "${FAKE_GROUPS:-staff}" ;; esac',
    "stat": 'echo "${FAKE_CONSOLE-tester}"',
    "codesign": 'exit "${FAKE_CODESIGN_RC:-0}"',
    "defaults": """case "$*" in
  *ai.freefall.app*) v="${FAKE_APP_PROVIDER-Local}" ;;
  *HIToolbox*) v="${FAKE_INPUT_SOURCES-$DEFAULT_SOURCES}" ;;
  *MobileMeAccounts*) v="${FAKE_ICLOUD-}" ;;
  *screensaver*) v="${FAKE_IDLE-0}" ;;
  *SoftwareUpdate*) v="${FAKE_AUTOUPDATE-0}" ;;
esac
[ -n "$v" ] || exit 1
printf '%s\\n' "$v\"""",
    "curl": '[ -n "${FAKE_OLLAMA_DOWN:-}" ] && exit 7; printf \'%s\' "${FAKE_MODELS-$DEFAULT_MODELS}"',
    "nc": 'for a; do p=$a; done; case " ${FAKE_LISTENING:-} " in *" $p "*) exit 0 ;; esac; exit 1',
    "lsof": 'case "$*" in *":${FAKE_OWN_PORT:-none} "*) echo 4242 ;; esac',
    "ps": """case "$*" in
  *args=*) echo "${FAKE_PS_ARGS-/opt/bin/Python -m freefall.cli serve --port 8765}" ;;
  *) echo "${FAKE_PS_COMM:-/opt/bin/Python}" ;;
esac""",
    "pmset": 'printf "AC Power:\\n sleep %s\\n displaysleep %s\\n" "${FAKE_SLEEP:-0}" "${FAKE_DISPLAYSLEEP:-0}"',
    "df": 'printf "Filesystem 1G-blocks Used Available\\n/dev/disk3 460 400 %s\\n" "${FAKE_FREE_GB:-50}"',
    "xcode-select": 'exit "${FAKE_CLT_RC:-0}"',
    "git": 'case "$*" in --version) echo "git version 2.50.1" ;; *rev-parse*) echo abc1234 ;; esac',
    "python3": '[ -n "${FAKE_NO_PY3:-}" ] && exit 1; echo 3.12',
}

TOOLS = ("sed", "tr", "grep", "awk", "paste", "head", "basename", "cat")

DEFAULT_SOURCES = """(
        { InputSourceKind = "Keyboard Layout"; "KeyboardLayout Name" = ABC; },
        { "Bundle ID" = "com.apple.inputmethod.Kotoeri.RomajiTyping"; "Input Mode" = "com.apple.inputmethod.Japanese"; },
        { "Bundle ID" = "com.apple.inputmethod.Korean"; "Input Mode" = "com.apple.inputmethod.Korean.2SetKorean"; }
)"""

DOCTOR = """freefall 0.3.1 doctor

Freefall.app's own permissions (recorded by the app just now,
    /Applications/Freefall.app):
  Screen Recording  ${FAKE_DOCTOR_SR:-ok}
  Accessibility     ok
  Microphone        ok

Displays:
  id 1 main: origin (0,0) 1512x982 pt @2x
"""

CONFIG_OUT = """provider=ollama:qwen3-vl:8b
provider_local=1
decider=local
decider_local=1
local_only=1
ollama=http://127.0.0.1:11434/v1
ollama_loopback=1
allowed_hosts=1
"""

# The brain's Python: answers the version probe, --version, doctor and the config read.
BRAIN_PY = f"""#!/bin/sh
case "$*" in
  *version_info*) echo "${{FAKE_PY_VERSION:-3.12.4}}" ;;
  *--version*) [ -n "${{FAKE_BRAIN_BROKEN:-}}" ] && exit 1; echo "freefall ${{FAKE_BRAIN_VERSION:-0.3.1}}" ;;
  *doctor*) cat <<EOF
{DOCTOR}EOF
  ;;
  *load_config*) printf '%s' "${{FAKE_CONFIG_OUT-$DEFAULT_CONFIG_OUT}}" ;;
esac
"""


def write_plist(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(data))


def executable(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


@pytest.fixture
def box(tmp_path):
    """A healthy test user: every check passes unless a FAKE_* says otherwise."""
    home, apps, bin_ = tmp_path / "home", tmp_path / "Applications", tmp_path / "bin"
    tools = tmp_path / "tools"  # the plain tools the script uses, and no real Python
    tools.mkdir()
    for name in TOOLS:
        (tools / name).symlink_to(shutil.which(name))
    for name, body in STUBS.items():
        executable(bin_ / name, "#!/bin/sh\n" + body + "\n")
    executable(bin_ / "plutil", PLUTIL)
    app = apps / "Freefall.app" / "Contents"
    write_plist(app / "Info.plist", {"CFBundleShortVersionString": "0.3.1", "CFBundleVersion": "7"})
    write_plist(apps / "Google Chrome.app" / "Contents" / "Info.plist", {"CFBundleShortVersionString": "140.0"})
    executable(apps / "Google Chrome.app" / "Contents" / "MacOS" / "Google Chrome", "#!/bin/sh\n")
    write_plist(apps / "Safari.app" / "Contents" / "Info.plist", {"CFBundleShortVersionString": "26.0"})
    brain = home / "freefall"
    (brain / "pyproject.toml").parent.mkdir(parents=True)
    (brain / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    executable(brain / ".venv" / "bin" / "python", BRAIN_PY)
    support = home / "Library" / "Application Support" / "Freefall"
    support.mkdir(parents=True)
    (support / "brain.json").write_text(
        json.dumps({"python": str(brain / ".venv" / "bin" / "python"), "root": str(brain)}), encoding="utf-8"
    )
    (home / ".freefall").mkdir()
    (home / ".config" / "freefall").mkdir(parents=True)
    (home / ".config" / "freefall" / "config.toml").write_text("local_only = true\n", encoding="utf-8")
    return {"home": home, "apps": apps, "bin": bin_, "tools": tools, "support": support, "brain": brain}


def run(box, **fake: str) -> subprocess.CompletedProcess:
    env = {
        "PATH": f"{box['bin']}:{box['tools']}",
        "HOME": str(box["home"]),
        "FREEFALL_APPS_DIR": str(box["apps"]),
        "DEFAULT_SOURCES": DEFAULT_SOURCES,
        "DEFAULT_CONFIG_OUT": CONFIG_OUT,
        "DEFAULT_MODELS": '{"object": "list", "data": [{"id": "qwen3-vl:8b", "object": "model"}]}',
        **fake,
    }
    return subprocess.run([BASH, str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60)


def line(out: str, text: str) -> str:
    """The status word of the first item whose text contains `text`."""
    for row in out.splitlines():
        m = re.match(r"  (ok|missing|wrong|cannot check) +(.*)", row)
        if m and text in m.group(2):
            return m.group(1)
    raise AssertionError(f"no item with {text!r} in:\n{out}")


def test_healthy_user_passes(box):
    r = run(box)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "0 missing or wrong" in r.stdout
    assert re.findall(r"^  (missing|wrong) ", r.stdout, re.M) == []
    for n in range(1, 13):
        assert re.search(rf"^{n}\. ", r.stdout, re.M), n


def test_main_user_is_named_and_every_check_still_runs(box):
    r = run(box, FAKE_UID="501", FAKE_GROUPS="staff admin everyone")
    assert r.returncode == 1
    assert line(r.stdout, "this is the main user") == "wrong"
    assert line(r.stdout, "administrator") == "wrong"
    assert line(r.stdout, "no Apple Account") == "ok"
    for n in range(1, 13):
        assert re.search(rf"^{n}\. ", r.stdout, re.M), n


def test_account_console(box):
    assert line(run(box).stdout, "this user is in front") == "ok"
    r = run(box, FAKE_CONSOLE="someone")
    assert line(r.stdout, "another user is in front") == "wrong"
    assert "capture and input stop" in r.stdout
    assert "someone" not in r.stdout
    assert line(run(box, FAKE_CONSOLE="root").stdout, "nobody is in front") == "wrong"


def test_app_missing_or_badly_signed(box):
    assert line(run(box).stdout, "Freefall.app 0.3.1 (build 7)") == "ok"
    assert line(run(box, FAKE_CODESIGN_RC="1").stdout, "signature is not valid") == "wrong"
    shutil.rmtree(box["apps"] / "Freefall.app")
    r = run(box)
    assert line(r.stdout, "Freefall.app is not in") == "missing"
    assert r.returncode == 1


def test_brain_missing_still_runs_every_check(box):
    (box["support"] / "brain.json").unlink()
    r = run(box)
    assert line(r.stdout, "no brain.json for this user") == "missing"
    assert line(r.stdout, "reading them needs a working brain") == "cannot check"
    assert line(r.stdout, "Freefall has not recorded its permissions") == "cannot check"
    assert line(r.stdout, "Ollama answers") == "ok"  # the default address
    for n in range(1, 13):
        assert re.search(rf"^{n}\. ", r.stdout, re.M), n


def test_brain_in_another_users_home(box):
    (box["support"] / "brain.json").write_text(
        json.dumps({"python": "/Users/mainuser/src/freefall/.venv/bin/python", "root": "/Users/mainuser/src/freefall"}),
        encoding="utf-8",
    )
    r = run(box)
    assert line(r.stdout, "inside another user's home folder") == "wrong"
    assert line(r.stdout, "the brain's Python") == "missing"
    assert "mainuser" not in r.stdout
    assert "/Users/<another user>/src/freefall" in r.stdout


def test_brain_version_python_and_commit(box):
    r = run(box)
    assert line(r.stdout, "same version as the app") == "ok"
    assert line(r.stdout, "brain at commit abc1234") == "cannot check"
    assert str(box["home"]) not in r.stdout  # home paths show as ~
    assert line(r.stdout, "brain folder ~/freefall") == "ok"
    assert line(run(box, FAKE_BRAIN_VERSION="0.2.0").stdout, "but the app is 0.3.1") == "wrong"
    assert line(run(box, FAKE_PY_VERSION="3.10.9").stdout, "3.11 or later needed") == "wrong"
    assert line(run(box, FAKE_BRAIN_BROKEN="1").stdout, "brain does not import") == "missing"


def test_bundled_brain_needs_no_brain_json(box):
    (box["support"] / "brain.json").unlink()
    executable(
        box["apps"] / "Freefall.app" / "Contents" / "Resources" / "brain" / "python" / "bin" / "python3", BRAIN_PY
    )
    r = run(box)
    assert line(r.stdout, "bundled in the app") == "ok"
    assert r.returncode == 0, r.stdout


def test_permissions_from_doctor_then_readiness_file(box):
    r = run(box)
    assert line(r.stdout, "Screen Recording (from freefall doctor)") == "ok"
    assert line(r.stdout, "Input Monitoring") == "cannot check"
    assert line(run(box, FAKE_DOCTOR_SR="MISSING").stdout, "Screen Recording is off") == "missing"
    (box["support"] / "brain.json").unlink()
    (box["support"] / "readiness.json").write_text(
        json.dumps({"version": 1, "screen_recording": True, "accessibility": False}), encoding="utf-8"
    )
    r = run(box)
    assert line(r.stdout, "Screen Recording (from the app's last check)") == "ok"
    assert line(r.stdout, "Accessibility is off") == "missing"


def test_config(box):
    out = run(box).stdout
    for text in ("planner ollama:qwen3-vl:8b is local", "decider local is local", "local_only on", "allowed_hosts"):
        assert line(out, text) == "ok", text
    assert line(out, "Ollama address: http://127.0.0.1:11434/v1") == "ok"
    hosted = CONFIG_OUT.replace("provider_local=1", "provider_local=0").replace("local_only=1", "local_only=0")
    hosted = hosted.replace("ollama=http://127.0.0.1:11434/v1", "ollama=http://192.0.2.7:11434/v1")
    hosted = hosted.replace("ollama_loopback=1", "ollama_loopback=0").replace("allowed_hosts=1", "allowed_hosts=0")
    r = run(box, FAKE_CONFIG_OUT=hosted, FAKE_APP_PROVIDER="OpenRouter")
    assert line(r.stdout, "is not local") == "wrong"
    assert line(r.stdout, "local_only is off") == "wrong"
    assert line(r.stdout, "allowed_hosts is empty") == "missing"
    assert line(r.stdout, "Freefall.app uses OpenRouter") == "wrong"
    assert "192.0.2.7" not in r.stdout
    assert line(run(box, FAKE_CONFIG_OUT="error=ConfigError: bad\n").stdout, "does not load") == "wrong"
    (box["home"] / ".config" / "freefall" / "config.toml").unlink()
    shutil.rmtree(box["home"] / ".freefall")
    r = run(box, FAKE_APP_PROVIDER="")
    assert line(r.stdout, "config.toml is missing") == "missing"
    assert line(r.stdout, "~/.freefall is missing") == "missing"
    assert line(r.stdout, "no model chosen") == "missing"


def test_local_model(box):
    assert line(run(box).stdout, "model qwen3-vl:8b is listed") == "ok"
    assert line(run(box, FAKE_MODELS='{"data": [{"id": "other:1b"}]}').stdout, "is not listed") == "missing"
    assert line(run(box, FAKE_OLLAMA_DOWN="1").stdout, "does not answer") == "missing"


def test_browsers(box):
    out = run(box).stdout
    assert line(out, "Google Chrome 140.0") == "ok"
    assert line(out, "Safari 26.0") == "ok"
    assert line(out, "Chrome test profile") == "cannot check"
    shutil.rmtree(box["apps"] / "Google Chrome.app")
    out = run(box).stdout
    assert line(out, "Google Chrome is not in") == "missing"
    assert line(out, "no Chrome to run headless") == "missing"


def test_input_sources(box):
    out = run(box).stdout
    assert line(out, "Japanese input source") == "ok"
    assert line(out, "keyboard layout: ABC") == "ok"
    out = run(box, FAKE_INPUT_SOURCES='( { "KeyboardLayout Name" = "U.S."; } )').stdout
    assert line(out, "no Japanese input source") == "missing"
    assert line(out, "no Korean input source") == "missing"
    assert line(out, "keyboard layout: U.S.") == "ok"


def test_ports(box):
    assert line(run(box).stdout, "port 8765 free") == "ok"
    r = run(box, FAKE_LISTENING="8765 8080", FAKE_OWN_PORT="8765")
    assert line(r.stdout, "port 8765 held by this user's Freefall") == "ok"
    assert line(r.stdout, "port 8080 is held by a program of another user") == "wrong"
    r = run(box, FAKE_LISTENING="8766", FAKE_OWN_PORT="8766", FAKE_PS_COMM="/usr/bin/Docker", FAKE_PS_ARGS="docker")
    assert line(r.stdout, "port 8766 held by Docker") == "wrong"
    assert line(run(box, FREEFALL_LAB_PORTS="9000").stdout, "port 9000 free") == "ok"


@pytest.mark.parametrize("port", ["8765", "8766", "8080"])
def test_port_held_by_another_python_of_this_user(box, port):
    """Any Python on the port is not enough: it must run the brain (or the lab server)."""
    secret = "/Users/qzuser/private/qztoken=abc"
    r = run(
        box, FAKE_LISTENING=port, FAKE_OWN_PORT=port, FAKE_PS_ARGS=f"/opt/bin/Python -m http.server {port} {secret}"
    )
    assert line(r.stdout, f"port {port} held by Python of this user, not") == "wrong"
    assert "qzuser" not in r.stdout and "qztoken" not in r.stdout and "http.server" not in r.stdout
    assert r.returncode == 1


@pytest.mark.parametrize(
    "port, args",
    [
        ("8765", "/x/python3 -m freefall.cli serve --host 127.0.0.1 --port 8765 --app-provider Local"),
        ("8765", "/x/.venv/bin/python /x/.venv/bin/freefall serve"),
        ("8766", "/x/python3 -m freefall.cli mcp --http 127.0.0.1:8766"),
        ("8080", "/x/python3 /x/E2E/helpers/site_server.py /x/E2E/site"),
    ],
)
def test_port_held_by_the_brain_or_lab_server(box, port, args):
    r = run(box, FAKE_LISTENING=port, FAKE_OWN_PORT=port, FAKE_PS_ARGS=args)
    assert re.search(rf"^  ok +port {port} held by this user's (Freefall's brain|the lab server)", r.stdout, re.M), (
        r.stdout
    )


def test_tools(box):
    out = run(box).stdout
    assert line(out, "git version 2.50.1") == "ok"
    assert line(out, "Python 3.12") == "ok"
    assert line(run(box, FAKE_CLT_RC="1").stdout, "Command Line Tools are not installed") == "missing"
    r = run(box, FAKE_NO_PY3="1")
    assert line(r.stdout, "no Python 3.11 or later and no uv") == "missing"
    executable(box["home"] / ".local" / "bin" / "uv", "#!/bin/sh\n")
    assert line(run(box, FAKE_NO_PY3="1").stdout, "uv (fetches Python") == "ok"


def test_long_runs(box):
    out = run(box).stdout
    for text in ("50 GB free", "does not sleep on power", "display does not sleep", "no screen saver"):
        assert line(out, text) == "ok", text
    assert line(out, "Do Not Disturb") == "cannot check"
    assert line(out, "does not install updates") == "ok"
    out = run(
        box, FAKE_FREE_GB="3", FAKE_SLEEP="10", FAKE_DISPLAYSLEEP="5", FAKE_IDLE="300", FAKE_AUTOUPDATE="1"
    ).stdout
    for text in (
        "3 GB free",
        "sleeps after 10 min",
        "display sleeps after 5 min",
        "screen saver starts",
        "may restart",
    ):
        assert line(out, text) == "wrong", text
    assert line(run(box, FAKE_AUTOUPDATE="").stdout, "automatic macOS updates") == "cannot check"


def test_no_real_data_and_no_private_values(box):
    out = run(box).stdout
    assert line(out, "no Apple Account signed in") == "ok"
    assert line(out, "no password manager data") == "ok"
    (box["home"] / "Library" / "Application Support" / "1Password").mkdir()
    icloud = '(\n { AccountID = "someone@example.com"; DisplayName = "Some One"; }\n)'
    r = run(box, FAKE_ICLOUD=icloud)
    assert line(r.stdout, "an Apple Account is signed in") == "wrong"
    assert line(r.stdout, "password manager data in this user: 1Password") == "wrong"
    assert "example.com" not in r.stdout and "Some One" not in r.stdout
    assert line(r.stdout, "mail accounts and saved logins") == "cannot check"


def test_changes_nothing(box):
    before = sorted((p, p.stat().st_mtime_ns) for p in box["home"].rglob("*"))
    run(box)
    assert sorted((p, p.stat().st_mtime_ns) for p in box["home"].rglob("*")) == before


def test_shellcheck_clean():
    if shutil.which("shellcheck") is None:
        pytest.skip("shellcheck not installed")
    r = subprocess.run(["shellcheck", str(SCRIPT)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout


def test_syntax():
    assert subprocess.run([BASH, "-n", str(SCRIPT)]).returncode == 0

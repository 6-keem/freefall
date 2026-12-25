#!/bin/bash
# What a separate macOS test user needs for Freefall's real-app tests, checked
# from inside that user. Why each item matters: docs/test-user.md.
#
#   bash scripts/check_test_user.sh
#
# Changes nothing: it only reads settings and files of this user and of the
# shared apps, never another user's files or the privacy database. With a
# working brain it runs `freefall doctor` (whose only write is a test file in
# ~/.freefall that it deletes at once) and Python with -B. Prints no
# keys, tokens, mail addresses or account names: paths in this user's home
# show as ~, other users' homes as /Users/<another user>.
#
# One line per item: ok, missing, wrong or "cannot check" (with how to check
# by hand), and the fix. Exit 0 when nothing is missing or wrong.
#
# For tests: FREEFALL_APPS_DIR (default /Applications), FREEFALL_MAIN_UID
# (default 501, the first account made on a Mac), FREEFALL_LAB_PORTS (8080).
set -u

APPS="${FREEFALL_APPS_DIR:-/Applications}"
APP="$APPS/Freefall.app"
CHROME="$APPS/Google Chrome.app"
SUPPORT="$HOME/Library/Application Support/Freefall"
MAIN_UID="${FREEFALL_MAIN_UID:-501}"
LAB_PORTS="${FREEFALL_LAB_PORTS:-8080}"
MIN_FREE_GB=10
PY=""          # the brain's Python, when it runs
BRAIN_OK=0     # freefall --version worked with it
APP_VERSION=""
OLLAMA_URL="http://localhost:11434/v1"
OLLAMA_SHOWN="$OLLAMA_URL"
MODEL=""
FAILS=0
UNCHECKED=0

# This user's home as ~, any other user's home folder as /Users/<another user>.
tidy() {
  printf '%s' "$1" | sed -e "s#$HOME#~#g" -e 's#/Users/Shared#/Users/@S@#g' \
    -e 's#/Users/[^/ ~@<]*#/Users/<another user>#g' -e 's#/Users/@S@#/Users/Shared#g'
}

# item STATUS TEXT [FIX]
item() {
  printf '  %-13s %s\n' "$1" "$(tidy "$2")"
  if [ -n "${3:-}" ]; then printf '  %-13s fix: %s\n' "" "$(tidy "$3")"; fi
  case "$1" in
    missing|wrong) FAILS=$((FAILS + 1)) ;;
    "cannot check") UNCHECKED=$((UNCHECKED + 1)) ;;
  esac
}

section() { printf '\n%s\n' "$1"; }

# A brain path inside another user's home folder (mode 700 by default).
other_home() {
  case "$1" in
    "$HOME"/*|/Users/Shared/*) return 1 ;;
    /Users/*) return 0 ;;
  esac
  return 1
}

plist_value() { plutil -extract "$1" raw "$2" 2>/dev/null; }

check_account() {
  section "1. Account"
  local uid me console
  uid=$(id -u)
  me=$(id -un)
  if [ "$uid" = "$MAIN_UID" ]; then
    item wrong "this is the main user (uid $uid, the first account made on this Mac). The checks below still run, for this user." \
      "Run real-app tests in a separate standard user: docs/test-user.md, Create the user."
  else
    item ok "not the main user (uid $uid)"
  fi
  if id -Gn | tr ' ' '\n' | grep -qx admin; then
    item wrong "this user is an administrator" \
      "From an admin: System Settings > Users & Groups > this user > turn off Allow this user to administer this computer."
  else
    item ok "standard account (not an administrator)"
  fi
  console=$(stat -f %Su /dev/console 2>/dev/null)
  if [ "$console" = "$me" ]; then
    item ok "this user is in front (the active session on the screen)"
  elif [ -z "$console" ] || [ "$console" = root ]; then
    item wrong "nobody is in front (the login window is showing)" \
      "Log in to this user on the screen. Screen capture and input reach only the user in front."
  else
    item wrong "another user is in front: screen capture and input stop for this user while another user is on the screen" \
      "Switch to this user (fast user switching) and keep it in front while real-app tests run."
  fi
}

check_app() {
  section "2. Freefall app"
  if [ ! -d "$APP" ]; then
    item missing "Freefall.app is not in $APPS" \
      "Install the build from an admin user into /Applications (one copy serves every user): docs/test-user.md."
    return
  fi
  APP_VERSION=$(plist_value CFBundleShortVersionString "$APP/Contents/Info.plist")
  item ok "Freefall.app ${APP_VERSION:-?} (build $(plist_value CFBundleVersion "$APP/Contents/Info.plist"))"
  if codesign --verify --deep --strict "$APP" >/dev/null 2>&1; then
    item ok "signature valid"
  else
    item wrong "the app's signature is not valid (macOS may refuse its permissions)" \
      "Install a fresh build into /Applications from the main user."
  fi
}

check_brain() {
  section "3. Brain"
  local bundled="$APP/Contents/Resources/brain/python/bin/python3" json="$SUPPORT/brain.json" py root ver
  root=""
  if [ -x "$bundled" ]; then
    item ok "the brain is bundled in the app (it needs no brain.json)"
    PY="$bundled"
  elif [ ! -f "$json" ]; then
    item missing "no brain.json for this user, and this build has no brain inside the app, so Freefall cannot start one" \
      "Install a brain this user can read: docs/test-user.md, Install the brain."
  else
    py=$(plist_value python "$json")
    root=$(plist_value root "$json")
    if [ -n "$root" ] && [ ! -r "$root/pyproject.toml" ]; then
      if other_home "$root"; then
        item wrong "brain.json points at $root, inside another user's home folder, which this user cannot read" \
          "Put a brain in this user's own home or a shared folder; never open up the other user's home: docs/test-user.md, Install the brain."
      else
        item wrong "brain.json points at $root, which this user cannot read" \
          "Install the brain again as this user: docs/test-user.md, Install the brain."
      fi
    elif [ -n "$root" ]; then
      item ok "brain folder $root"
    fi
    if [ -n "$py" ] && [ -x "$py" ]; then
      PY="$py"
    elif [ -n "$root" ] && [ -x "$root/.venv/bin/python" ]; then
      PY="$root/.venv/bin/python"
    else
      item missing "the brain's Python (${py:-not recorded}) is missing or not runnable for this user" \
        "In the brain folder, as this user: scripts/install.sh --brain"
    fi
  fi
  [ -n "$PY" ] || return
  ver=$("$PY" -I -B -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null)
  case "$ver" in
    3.1[1-9].*|3.[2-9][0-9].*) item ok "Python $ver" ;;
    "") item wrong "the brain's Python does not run" "In the brain folder, as this user: scripts/install.sh --brain" ;;
    *) item wrong "Python $ver (3.11 or later needed)" "In the brain folder, as this user: rm -rf .venv && scripts/install.sh --brain" ;;
  esac
  ver=$(cd "$HOME" && "$PY" -I -B -m freefall.cli --version 2>/dev/null)
  if [ -z "$ver" ]; then
    item missing "freefall --version fails: the brain does not import" "In the brain folder, as this user: scripts/install.sh --brain"
    return
  fi
  BRAIN_OK=1
  case "$ver" in
    *" $APP_VERSION") item ok "$ver, the same version as the app" ;;
    *) item wrong "$ver, but the app is ${APP_VERSION:-missing}" "Update the brain: docs/test-user.md, After a new build." ;;
  esac
  if [ -n "$root" ] && ver=$(git -C "$root" rev-parse --short HEAD 2>/dev/null); then
    item "cannot check" "brain at commit $ver; the app does not record its commit" \
      "Compare it with the commit the build was made from."
  fi
}

# Freefall.app's own grants: freefall doctor's report when the brain runs,
# else the file the app writes for doctor (readiness.json).
check_permissions() {
  section "4. Permissions of Freefall in this user (macOS keeps them per user)"
  local sr="" acc="" from block
  if [ "$BRAIN_OK" = 1 ]; then
    block=$(cd "$HOME" && "$PY" -I -B -m freefall.cli doctor 2>/dev/null \
      | awk '/^Freefall\.app.s own permissions/ {f = 1; next} f && /^    / {next} f && /^  [A-Z]/ {print; next} f {exit}')
    sr=$(printf '%s\n' "$block" | awk '$1 == "Screen" && $2 == "Recording" {print $3}')
    acc=$(printf '%s\n' "$block" | awk '$1 == "Accessibility" {print $2}')
    from="freefall doctor"
  fi
  if [ -z "$sr$acc" ] && [ -f "$SUPPORT/readiness.json" ]; then
    sr=$(plist_value screen_recording "$SUPPORT/readiness.json")
    acc=$(plist_value accessibility "$SUPPORT/readiness.json")
    from="the app's last check"
  fi
  if [ -z "$sr$acc" ]; then
    item "cannot check" "Freefall has not recorded its permissions in this user yet" \
      "Open Freefall in this user (it asks for them), then run this again."
  else
    perm "Screen Recording" "$sr" "$from" "Screen & System Audio Recording"
    perm "Accessibility" "$acc" "$from" "Accessibility (on macOS 27: the page freefall doctor names)"
  fi
  item "cannot check" "Input Monitoring: macOS has no way to read it for another app" \
    "System Settings > Privacy & Security > Input Monitoring: Freefall on. It lets Freefall stop when you touch the mouse or keyboard."
}

perm() {
  case "$2" in
    ok|true) item ok "$1 (from $3)" ;;
    *) item missing "$1 is off for Freefall in this user (from $3)" \
      "System Settings > Privacy & Security > $4: turn on Freefall, then quit and reopen it. Each user grants it separately." ;;
  esac
}

# Effective config read by the brain's own code: names and local or not, no keys.
CONFIG_PY='
import sys
from urllib.parse import urlsplit
try:
    from freefall.config import load_config
    from freefall.safety.egress import is_local
    c = load_config()
except Exception as e:
    print("error=" + type(e).__name__ + ": " + " ".join(str(e).split()))
    sys.exit()
print("provider=" + c.provider)
print("provider_local=%d" % is_local("provider", c.provider, c))
print("decider=" + c.decider)
print("decider_local=%d" % is_local("decider", c.decider, c))
print("local_only=%d" % bool(c.local_only))
u = c.base_url_unchecked("ollama")
print("ollama=" + u)
print("ollama_loopback=%d" % (urlsplit(u).hostname in ("127.0.0.1", "localhost", "::1")))
print("allowed_hosts=%d" % len(c.allowed_hosts))
'

check_config() {
  section "5. Config"
  local out val app
  if [ -d "$HOME/.freefall" ]; then
    item ok "~/.freefall present"
  else
    item missing "~/.freefall is missing (the brain makes it the first time it runs)" "Open Freefall once in this user."
  fi
  app=$(defaults read ai.freefall.app provider 2>/dev/null)
  case "$app" in
    Local|Demo) item ok "Freefall.app model: $app" ;;
    "") item missing "no model chosen in Freefall.app in this user" "Freefall > Settings > Models > Local." ;;
    *) item wrong "Freefall.app uses $app, a hosted model" "Freefall > Settings > Models > Local." ;;
  esac
  if [ -f "$HOME/.config/freefall/config.toml" ]; then
    item ok "~/.config/freefall/config.toml present"
  else
    item missing "~/.config/freefall/config.toml is missing" "Write it from the example in docs/test-user.md, Config."
  fi
  if [ "$BRAIN_OK" != 1 ]; then
    item "cannot check" "planner, decider, local_only, Ollama address and allowed_hosts: reading them needs a working brain" \
      "Fix the brain above, then run this again."
    return
  fi
  out=$(cd "$HOME" && "$PY" -I -B -c "$CONFIG_PY" 2>/dev/null)
  get() { printf '%s\n' "$out" | sed -n "s/^$1=//p" | head -1; }
  val=$(get error)
  if [ -n "$val" ]; then
    item wrong "the config does not load: $val" "Fix ~/.config/freefall/config.toml."
    return
  fi
  if [ "$(get provider_local)" = 1 ]; then
    item ok "planner $(get provider) is local"
  else
    item wrong "planner $(get provider) is not local" 'provider = "ollama:<model>" in the config.'
  fi
  if [ "$(get decider_local)" = 1 ]; then
    item ok "decider $(get decider) is local"
  else
    item wrong "decider $(get decider) is not local" 'decider = "local" in the config.'
  fi
  if [ "$(get local_only)" = 1 ]; then
    item ok "local_only on"
  else
    item wrong "local_only is off" "local_only = true in the config."
  fi
  OLLAMA_URL=$(get ollama)
  OLLAMA_SHOWN="an address on another computer (not shown)"
  [ "$(get ollama_loopback)" = 1 ] && OLLAMA_SHOWN="$OLLAMA_URL"
  if [ -n "$OLLAMA_URL" ]; then
    item ok "Ollama address: $OLLAMA_SHOWN"
  else
    item missing "no Ollama address" '[base_urls] ollama = "http://127.0.0.1:11434/v1" in the config.'
  fi
  val=$(get allowed_hosts)
  if [ "${val:-0}" -gt 0 ]; then
    item ok "allowed_hosts: $val pattern(s)"
  else
    item missing "allowed_hosts is empty" 'allowed_hosts = ["127.0.0.1"] in the config (the lab pages).'
  fi
  case "$(get provider)" in ollama:*) MODEL=$(get provider | sed 's/^ollama://') ;; esac
}

check_model() {
  section "6. Local model"
  local list
  if [ -z "$OLLAMA_URL" ]; then
    item "cannot check" "no Ollama address" "See Config above."
    return
  fi
  if ! list=$(curl -s -f -m 3 --noproxy '*' "$OLLAMA_URL/models" 2>/dev/null); then
    item missing "Ollama does not answer at $OLLAMA_SHOWN within 3 s" \
      "Start Ollama. One Ollama on 127.0.0.1 serves every user of this Mac, also one the main user started."
    return
  fi
  item ok "Ollama answers at $OLLAMA_SHOWN"
  if [ -z "$MODEL" ]; then
    item "cannot check" "which model: the planner is not an ollama: model" "See Config above."
  elif printf '%s' "$list" | tr -d ' \n' | grep -qF "\"id\":\"$MODEL\""; then
    item ok "model $MODEL is listed"
  else
    item missing "model $MODEL is not listed" "ollama pull $MODEL (where Ollama runs)."
  fi
}

check_browsers() {
  section "7. Browsers"
  if [ -d "$CHROME" ]; then
    item ok "Google Chrome $(plist_value CFBundleShortVersionString "$CHROME/Contents/Info.plist")"
  else
    item missing "Google Chrome is not in $APPS" "Install Google Chrome from an admin user."
  fi
  if [ -d "$APPS/Safari.app" ]; then
    item ok "Safari $(plist_value CFBundleShortVersionString "$APPS/Safari.app/Contents/Info.plist")"
  else
    item missing "Safari is not in $APPS" "Safari comes with macOS; update macOS."
  fi
  item "cannot check" "the Chrome test profile: macOS keeps Chrome's data private to Chrome, so this script does not read it" \
    "In Chrome in this user: chrome://settings/people shows no Google account and sync off, chrome://password-manager/passwords is empty, chrome://extensions has only the extensions the tests need."
}

check_input() {
  section "8. Input"
  local sources layouts
  sources=$(defaults read com.apple.HIToolbox AppleEnabledInputSources 2>/dev/null)
  if printf '%s' "$sources" | grep -q 'inputmethod\.Kotoeri\|inputmethod\.Japanese'; then
    item ok "Japanese input source"
  else
    item missing "no Japanese input source" "System Settings > Keyboard > Text Input > Edit > + > Japanese (Romaji)."
  fi
  if printf '%s' "$sources" | grep -q 'inputmethod\.Korean'; then
    item ok "Korean input source"
  else
    item missing "no Korean input source" "System Settings > Keyboard > Text Input > Edit > + > Korean (2-Set)."
  fi
  layouts=$(printf '%s\n' "$sources" | sed -n 's/.*"KeyboardLayout Name" = "*\([^";]*\)"*;.*/\1/p' | paste -sd, -)
  if [ -n "$layouts" ]; then
    item ok "keyboard layout: $layouts"
  else
    item "cannot check" "no keyboard layout found in the input sources" "System Settings > Keyboard > Text Input."
  fi
}

check_ports() {
  section "9. Ports"
  local p pid comm what want
  for p in 8765 8766 $LAB_PORTS; do
    if ! nc -z -G 1 127.0.0.1 "$p" >/dev/null 2>&1; then
      item ok "port $p free"
      continue
    fi
    pid=$(lsof -nP -iTCP:"$p" -sTCP:LISTEN -t 2>/dev/null | head -1)
    if [ -z "$pid" ]; then
      item wrong "port $p is held by a program of another user (often the main user's Freefall or lab server). This user's app would use another user's brain." \
        "Quit Freefall and the lab server in the other user: 127.0.0.1 is shared by every user of this Mac."
      continue
    fi
    comm=$(basename "$(ps -o comm= -p "$pid" 2>/dev/null)")
    # Only the program's name is printed: its arguments may hold private values.
    case "$p" in
      8765|8766) what="Freefall's brain" want='(^|[ /])freefall(\.cli)? (serve|mcp)( |$)' ;;
      *) what="the lab server" want='(^|[ /])site_server\.py( |$)' ;;
    esac
    if ps -o args= -p "$pid" 2>/dev/null | grep -Eq "$want"; then
      item ok "port $p held by this user's $what ($comm)"
    else
      item wrong "port $p held by $comm of this user, not $what" "Quit $comm before the tests (or move it to another port)."
    fi
  done
}

check_tools() {
  section "10. Tools for the lab"
  local py v clt=0 found=""
  if xcode-select -p >/dev/null 2>&1; then
    clt=1
    item ok "$(git --version 2>/dev/null)"
  else
    item missing "git: the Command Line Tools are not installed" "From an admin: xcode-select --install"
  fi
  for py in python3.13 python3.12 python3.11 python3; do
    py=$(command -v "$py") || continue
    # Without the Command Line Tools /usr/bin/python3 only offers to install them.
    [ "$clt" = 0 ] && [ "$py" = /usr/bin/python3 ] && continue
    v=$("$py" -I -B -c 'import sys; sys.version_info >= (3, 11) and print("%d.%d" % sys.version_info[:2])' 2>/dev/null)
    if [ -n "$v" ]; then found="Python $v"; break; fi
  done
  if [ -z "$found" ] && { command -v uv >/dev/null 2>&1 || [ -x "$HOME/.local/bin/uv" ]; }; then
    found="uv (fetches Python by itself)"
  fi
  if [ -n "$found" ]; then
    item ok "$found"
  else
    item missing "no Python 3.11 or later and no uv" "Install uv for this user: https://docs.astral.sh/uv/"
  fi
  if [ -x "$CHROME/Contents/MacOS/Google Chrome" ]; then
    item ok "Chrome can run headless (--headless)"
  else
    item missing "no Chrome to run headless" "Install Google Chrome."
  fi
}

check_long_runs() {
  section "11. Long runs"
  local free power v
  free=$(df -g / 2>/dev/null | awk 'NR == 2 {print $4}')
  if [ "${free:-0}" -ge "$MIN_FREE_GB" ]; then
    item ok "$free GB free"
  else
    item wrong "${free:-?} GB free (keep $MIN_FREE_GB GB or more)" "Free disk space; every user shares this disk."
  fi
  power=$(pmset -g custom 2>/dev/null | awk '/^AC Power/ {f = 1; next} /Power:$/ {f = 0} f')
  v=$(printf '%s\n' "$power" | awk '$1 == "sleep" {print $2}')
  if [ "$v" = 0 ]; then
    item ok "the Mac does not sleep on power"
  else
    item wrong "the Mac sleeps after ${v:-?} min on power" "From an admin: sudo pmset -c sleep 0 (or System Settings > Energy)."
  fi
  v=$(printf '%s\n' "$power" | awk '$1 == "displaysleep" {print $2}')
  if [ "$v" = 0 ]; then
    item ok "the display does not sleep on power"
  else
    item wrong "the display sleeps after ${v:-?} min on power, and the screen then locks" "From an admin: sudo pmset -c displaysleep 0"
  fi
  v=$(defaults -currentHost read com.apple.screensaver idleTime 2>/dev/null)
  if [ "${v:-0}" = 0 ]; then
    item ok "no screen saver (so no screen lock while idle)"
  else
    item wrong "the screen saver starts after $v s, and the screen then locks" \
      "System Settings > Lock Screen > Start Screen Saver when inactive: Never."
  fi
  item "cannot check" "Do Not Disturb: macOS keeps Focus settings private" \
    "Control Center > Focus > Do Not Disturb on while tests run, so other apps' banners do not cover the screen."
  v=$(defaults read /Library/Preferences/com.apple.SoftwareUpdate AutomaticallyInstallMacOSUpdates 2>/dev/null)
  case "$v" in
    0) item ok "macOS does not install updates by itself" ;;
    1) item wrong "macOS installs updates by itself and may restart during a run" \
      "From an admin: System Settings > General > Software Update > Automatic Updates: Install macOS updates off." ;;
    *) item "cannot check" "automatic macOS updates are not set either way" \
      "System Settings > General > Software Update > Automatic Updates: Install macOS updates off." ;;
  esac
}

check_no_real_data() {
  section "12. No real data"
  local n app found=""
  n=$(defaults read MobileMeAccounts Accounts 2>/dev/null | grep -c AccountID)
  if [ "${n:-0}" -gt 0 ]; then
    item wrong "an Apple Account is signed in for this user: its mail, passwords and files can show up in tests" \
      "System Settings > Apple Account > Sign Out (in this user only)."
  else
    item ok "no Apple Account signed in"
  fi
  for app in 1Password Bitwarden Dashlane KeePassXC LastPass Enpass; do
    [ -d "$HOME/Library/Application Support/$app" ] && found="$found $app"
  done
  if [ -n "$found" ]; then
    item wrong "password manager data in this user:$found" "Sign out of it and remove it in this user."
  else
    item ok "no password manager data found"
  fi
  item "cannot check" "mail accounts and saved logins: macOS keeps Mail's and the passwords' data private" \
    "System Settings > Internet Accounts lists no real account; Mail has only the local test account; the Passwords app and Chrome's password manager are empty."
}

echo "Freefall test user check. Changes nothing; prints no keys, tokens or addresses."
check_account
check_app
check_brain
check_permissions
check_config
check_model
check_browsers
check_input
check_ports
check_tools
check_long_runs
check_no_real_data
printf '\n%s missing or wrong, %s to check by hand (docs/test-user.md).\n' "$FAILS" "$UNCHECKED"
[ "$FAILS" = 0 ]

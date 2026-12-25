# A separate macOS user for real-app tests

Real-app tests run in a second, standard macOS user on the same Mac, not in a
VM. That user starts empty, so nobody knows what is set up there.
`scripts/check_test_user.sh`, run inside that user, checks it and prints the
fix for each item. It changes nothing, uses only what macOS has, and prints
no keys, tokens, mail addresses or account names.

```sh
bash ~/freefall/scripts/check_test_user.sh
```

(`~/freefall` is this user's own checkout, see [Install the brain](#install-the-brain).
Before that exists, the main user can copy the script to the shared folder,
`cp scripts/check_test_user.sh /Users/Shared/`, and the test user runs
`bash /Users/Shared/check_test_user.sh`. The script needs nothing else, so it
runs before the brain works too: that is the first thing it checks.) Each line reads `ok`, `missing`, `wrong` or
`cannot check`. Exit 0 means nothing is missing or wrong; the `cannot check`
items are for you to look at by hand, with the steps on the line.

Run in the main user, it says so on its first line and still runs every
check for that user.

## What each user has of its own

| Shared by every user | Each user's own |
| --- | --- |
| `/Applications/Freefall.app`, Chrome, Safari | `~/Library/Application Support/Freefall/brain.json` (where the brain is) |
| `127.0.0.1` and its ports (8765, 11434, 8080) | `~/.freefall` (data) and `~/.config/freefall/config.toml` |
| the disk, sleep and update settings | Accessibility, Screen Recording and Input Monitoring grants |
| an Ollama started by any user | the app's model choice, input sources, Chrome profile |

Two things follow from the shared ports:

- **Quit Freefall in the main user before a test session.** A Freefall brain
  that already answers on 8765 is used as is: the test user's app would then
  run on the main user's brain, with the main user's config and data. The
  script reports a port held by another user as `wrong`.
- One Ollama on `127.0.0.1:11434` serves every user. The main user's Ollama
  is fine for the test user; nothing has to run twice.

## Create the user

From the main (admin) user:

1. System Settings > Users & Groups > Add User. Type **Standard**, a name
   such as `<test user>`, a password only for this purpose.
2. System Settings > Control Center > Fast User Switching: show it, so you can bring the test
   user in front and back.
3. Log in to `<test user>` once on the screen and finish the setup
   assistant. Do not sign in to an Apple Account there.

Screen capture and input reach only the user **in front** (the active
console session). While the main user is in front, Freefall in the test
user sees nothing and cannot type. Bring the test user in front before a
real-app test and leave it there until the run ends.

## Install the brain

The installed app here has no brain inside it (a DMG build would, and then
needs no `brain.json`). For a user without `brain.json` the app finds no brain
at all: it looks for a brain bundled in the app, then the one `brain.json`
names, then a checkout around the app itself, and else says "Freefall could
not find its brain" (`app/Sources/FreefallCore/BrainLaunch.swift`).

The main user's brain checkout is inside the main user's home folder. macOS
makes home folders private (mode 700), so the test user cannot read it, and a
`brain.json` copied from the main user points at a folder that fails. **Do
not** change the permissions or ACLs of the main user's home folder or of
anything in it. Use one of these instead.

### In the test user's own home (recommended)

As `<test user>`:

```sh
# Python 3.11+ for this user, if the script reported none:
curl -LsSf https://astral.sh/uv/install.sh | sh
git clone <repo URL> ~/freefall
cd ~/freefall
git checkout --detach <build commit>
scripts/install.sh --brain
```

`scripts/install.sh --brain` makes `~/freefall/.venv` and writes this user's
own `brain.json`. Nothing goes outside this user's home.

For a commit that is not pushed, the main user hands the code over through
the shared folder, without opening anything else:

```sh
# main user, in its checkout:
git bundle create /Users/Shared/freefall.bundle HEAD
chmod 644 /Users/Shared/freefall.bundle
# test user:
git clone /Users/Shared/freefall.bundle ~/freefall
```

### In a shared folder

One copy for several test users, owned by the main user and read-only for
the others: `/Users/Shared/freefall-brain`, mode 755, files 644 (`umask 022`).
Two catches:

- Do not run `scripts/install.sh` for it in the main user: that rewrites the
  main user's own `brain.json`. Make the venv by hand there
  (`uv venv .venv --python /opt/homebrew/bin/python3.12 && uv pip install --python .venv/bin/python -e .`).
- The venv's Python must live outside every home folder too (Homebrew or
  python.org, not a Python uv downloaded into `~/.local/share/uv`), or the
  test user cannot run it.

Then, as the test user, record it:

```sh
mkdir -p ~/Library/Application\ Support/Freefall
printf '{"python": "/Users/Shared/freefall-brain/.venv/bin/python", "root": "/Users/Shared/freefall-brain"}\n' \
  > ~/Library/Application\ Support/Freefall/brain.json
```

### After a new build

The app does not record the commit it was built from; you know it from the
build. The script prints the brain's commit and compares the version.

1. In the main user: install the new `Freefall.app` into `/Applications`
   and note its commit.
2. Bring the brain to that commit. Own home: as the test user,
   `cd ~/freefall && git fetch && git checkout --detach <build commit> && scripts/install.sh --brain`
   (from a bundle: `git fetch /Users/Shared/freefall.bundle HEAD && git checkout --detach FETCH_HEAD`).
   Shared folder: the main user updates it the same way and reinstalls the venv.
3. In the test user: quit and reopen Freefall. A build signed with the stable
   identity keeps its grants; if one is gone, grant it again in this user.
4. Run the script again.

## Config

`~/.config/freefall/config.toml` of the test user:

```toml
provider = "ollama:qwen3-vl:8b"
decider = "local"
local_only = true
allowed_hosts = ["127.0.0.1"]

[base_urls]
ollama = "http://127.0.0.1:11434/v1"
```

And in Freefall > Settings > Models: Local. The model the config names wins
over the app's Local default.

## The checklist and why

| # | Item | Why |
| --- | --- | --- |
| 1 | Not the main user, standard, in front | Tests must not touch real data, must not be able to change the Mac, and capture and input work only for the user in front. |
| 2 | `/Applications/Freefall.app`, version, signature | The build under test, the same for every user. A broken signature loses its grants. |
| 3 | Brain readable by this user, Python 3.11+, `freefall --version`, same version as the app, commit | Without it the app cannot start a brain in this user. |
| 4 | Accessibility, Screen Recording, Input Monitoring for Freefall | Granted per user. Without them nothing is seen, clicked or typed, and touching the mouse does not stop a run. Read from `freefall doctor` when the brain runs, else from the file the app writes for it. Input Monitoring cannot be read: check it by hand. |
| 5 | `~/.freefall`, model Local, planner and decider local, `local_only`, Ollama address, `allowed_hosts` | Nothing from a test leaves the Mac, and the agent acts only on the lab's local pages. |
| 6 | Ollama answers within 3 s and lists the model | A run with no model fails at once. |
| 7 | Chrome and Safari versions; a Chrome test profile | Tests drive both. The profile (no Google account, sync off, no saved passwords, only needed extensions) is private to Chrome, so check it by hand. |
| 8 | Japanese and Korean input sources, keyboard layout | Input-method tests type through them. |
| 9 | Ports 8765, 8766 and the lab's (8080) free or held by this user's Freefall brain (`freefall serve` or `mcp`) or lab server (`site_server.py`) | A port held by another user means another user's brain or lab answers; any other program there (even another Python) answers in their place. |
| 10 | git, Python 3.11+ or uv, Chrome for headless runs | The lab's own tools. |
| 11 | Disk free, no sleep on power, no display sleep or screen saver, Do Not Disturb, no automatic updates | A long run must not stop for a locked screen, a restart or a banner over the screen. |
| 12 | No Apple Account, no password manager data, no real mail or saved logins | A test that goes wrong can then only touch fake data. |

## What the script cannot check

- **Input Monitoring**: macOS gives no way to read another app's grant
  without the privacy database, which the script does not read.
- **The Chrome profile**, **Mail and Internet Accounts**, **saved passwords**
  (Passwords app) and **Focus / Do Not Disturb**: macOS keeps that data
  private to those apps. The script does not open it; each line says where
  to look.
- **The build's commit**: the app does not record it; compare by hand.
- Whether a grant still works after a rebuild with another signature: open
  Freefall in the test user and run `freefall doctor` there.

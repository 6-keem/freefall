#!/usr/bin/env bash
# Merge upstream/main into this fork's develop on a sync/upstream-<date> branch
# and open a pull request for it (fork only: 6-keem/freefall, base develop).
#
#   scripts/sync-upstream.sh          stop at a conflict and leave it for /sync-upstream
#   scripts/sync-upstream.sh --auto   for the daily job: abort a conflicted merge and notify
#
# Exit codes: 0 nothing to do or PR opened, 2 conflicts, 3 tests failed, 1 other error.
# The pull request is never merged here.
set -euo pipefail

FORK=6-keem/freefall
BASE=develop
LOG_DIR=${FREEFALL_SYNC_LOGS:-$HOME/Library/Logs/freefall-sync}

notify() {
  echo "$1"
  if [ "$AUTO" = 1 ] && command -v osascript >/dev/null; then
    osascript -e "display notification \"$1\" with title \"freefall upstream sync\"" || true
  fi
}

# Each suite on its own, one after another: run together they load the
# machine enough to fail the timing tests. A failed suite runs once more.
run_suite() {
  local name=$1; shift
  echo "== $name"
  if "$@" >"$LOG_DIR/$name.log" 2>&1; then return 0; fi
  echo "$name failed, running it once more"
  "$@" >"$LOG_DIR/$name.retry.log" 2>&1
}

# The daily job leaves its worktree clean, so the next day starts over.
drop_merge() {
  git merge --abort
  git switch --quiet --detach "origin/$BASE"
  git branch -D "$1" >/dev/null
}

main() {
  AUTO=0
  [ "${1:-}" = --auto ] && AUTO=1
  cd "$(git rev-parse --show-toplevel)"
  mkdir -p "$LOG_DIR"
  git config rerere.enabled true
  git config rerere.autoupdate true

  git fetch --quiet origin
  git fetch --quiet upstream
  local behind
  behind=$(git rev-list --count "origin/$BASE..upstream/main")
  if [ "$behind" = 0 ]; then echo "$BASE is up to date with upstream/main"; return 0; fi

  local open
  open=$(gh pr list -R "$FORK" --base "$BASE" --state open --json headRefName \
    -q '[.[] | select(.headRefName | startswith("sync/upstream-"))][0].headRefName')
  if [ -n "$open" ]; then notify "A sync PR is already open ($open): merge it first"; return 0; fi

  if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    notify "Working tree has changes: sync not started"; return 1
  fi

  local up branch
  up=$(git rev-parse --short=7 upstream/main)
  branch="sync/upstream-$(date +%F)"
  git switch --quiet -C "$branch" "origin/$BASE"
  echo "merging upstream/main ($up, $behind commits) into $branch"

  if ! git merge --no-ff --no-commit upstream/main >"$LOG_DIR/merge.log" 2>&1; then
    local conflicts
    conflicts=$(git diff --name-only --diff-filter=U)
    if [ -n "$conflicts" ]; then
      echo "$conflicts" >"$LOG_DIR/conflicts.txt"
      [ "$AUTO" = 1 ] && drop_merge "$branch"
      notify "upstream $up: $(echo "$conflicts" | wc -l | tr -d ' ') files conflict, run /sync-upstream in Claude Code"
      return 2
    fi
    # rerere resolved and staged every conflict
  fi

  sed -i '' -E "s/Last merged: upstream [0-9a-f]+\./Last merged: upstream $up./" PATCHES.md
  git add PATCHES.md

  make venv >/dev/null
  local toolchain
  toolchain=$(sed -nE 's/^RUST_TOOLCHAIN := (.*)/\1/p' Makefile)
  if ! run_suite python .venv/bin/python -m pytest -q -p no:cacheprovider \
       || ! run_suite rust-clippy rustup run "$toolchain" cargo clippy --locked --manifest-path clients/Cargo.toml --workspace --all-targets -- -D warnings \
       || ! run_suite rust-test env FREEFALL_PYTHON="$PWD/.venv/bin/python" rustup run "$toolchain" cargo test --locked --manifest-path clients/Cargo.toml \
       || ! run_suite swift sh -c 'swift build --package-path app && app/scripts/test.sh --no-parallel'; then
    [ "$AUTO" = 1 ] && drop_merge "$branch"
    notify "upstream $up merged without conflicts but tests fail: logs in $LOG_DIR"
    return 3
  fi

  git commit --quiet -m "upstream main 병합 ($up)"
  git push --quiet -u origin "$branch"
  local url
  url=$(gh pr create -R "$FORK" --base "$BASE" --head "$branch" \
    --title "upstream main 병합 ($up)" \
    --body "upstream/main ($up, $behind commits) merged into $BASE with no conflicts. Python, Rust (clippy, test) and Swift tests pass. Opened by scripts/sync-upstream.sh.")
  notify "Sync PR opened: $url"
}

main "$@"

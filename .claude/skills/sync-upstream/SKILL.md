---
name: sync-upstream
description: Merge upstream/main (walidboulanouar/freefall) into this fork's develop, resolve conflicts against the fork's patches in PATCHES.md, test, and open a PR on the fork. Use when the user asks to sync or merge upstream, says develop is behind, or the daily sync job reported conflicts.
---

# Sync upstream into develop

Fork only: every `gh` call takes `-R 6-keem/freefall`, and the PR's base is `develop`. Never push to or open anything on upstream.

## 1. Run the script

```
scripts/sync-upstream.sh
```

- Exit 0: up to date, or a PR was opened (its URL is printed). Go to step 4.
- Exit 2: the merge stopped with conflicts on branch `sync/upstream-<date>`. Go to step 2.
- Exit 3: no conflicts, but a test suite failed twice. Logs are in `~/Library/Logs/freefall-sync/`. Fix as in step 3.
- If the script says a sync PR is already open, tell the user and stop.

## 2. Resolve the conflicts

Rule: keep both sides, that is every fork patch's behavior and every upstream change. When upstream now does what a fork patch did, take upstream's version and keep only what the fork adds on top (PATCHES.md writes this as "Upstream has it since X, and its version is used. Kept here: ..."). Read PATCHES.md first. For intent use `git log --oneline HEAD..upstream/main`, `git show <commit> -- <file>` and `git log origin/develop -- <file>`. Do not add features or refactor.

When a fork test and an upstream test disagree, keep the fork's privacy or safety behavior. If you take upstream's side on a safety point, say so in the PR.

For many conflicts, split them by area (Python `src/` and `tests/`; Swift `app/`; Rust and protocol `clients/` and `protocol/`) across subagents, each limited to its files. The protocol JSON goes first, because the other areas' tests read it. Subagents must not run their test suites at the same time: the load fails the timing tests. Stage only resolved files and do not commit until all areas are done.

## 3. Test, one suite at a time

```
.venv/bin/python -m pytest -q -p no:cacheprovider
rustup run 1.98.1 cargo clippy --locked --manifest-path clients/Cargo.toml --workspace --all-targets -- -D warnings
FREEFALL_PYTHON=$PWD/.venv/bin/python rustup run 1.98.1 cargo test --locked --manifest-path clients/Cargo.toml
swift build --package-path app && app/scripts/test.sh --no-parallel
```

Take the Rust toolchain from `RUST_TOOLCHAIN` in the Makefile. If only a timing test fails, run it again on its own before you treat it as a failure.

## 4. PATCHES.md, commit, PR

- Set `Last merged: upstream <hash>.` (the script does this when it gets that far).
- For each patch upstream took over, update its row: "Upstream has it since <hash>, and its version is used", plus what the fork still keeps; or "gone: nothing of this patch is left".
- Commit `upstream main 병합 (<hash>)`, push, then `gh pr create -R 6-keem/freefall --base develop`. The PR body lists the resolution choices the user should check.
- Merge only when the user asks: `gh pr merge <n> -R 6-keem/freefall --merge`, with a merge commit so the upstream history is kept.

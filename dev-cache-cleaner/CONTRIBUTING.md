# Contributing

## Running the tests

```bash
python3 -m unittest discover -s tests
```

No dependencies, no test framework beyond the stdlib. The suite must pass on a machine where
Xcode may be running — tests that touch the process guard patch it explicitly.

## Adding a detection rule

Rules live in `RULES` in `scripts/cleaner.py`. A new rule needs:

1. A pattern list matched against the entry name. A pattern containing `/` is matched against
   `<parent>/<name>`, which is how a generic name gets qualified by its parent (`.asc/artifacts`).
2. A risk tier. `Safe` means **a rebuild regenerates it, with no user decision involved** — if
   that is not unconditionally true, the rule is `Moderate` or the name belongs in
   `AMBIGUOUS_NAMES`, which downgrades it to `Review` unless `git check-ignore` vouches for it.
3. A test in `tests/test_cleaner.py` that builds the directory shape in a `tempfile` tree.
4. A row in `references/rules.md`.

## Adding a machine-wide cache target

Add to `CACHE_TARGETS` with a group name. If the directory is managed by a tool rather than being
a plain cache (the way `XCTestDevices` is managed by `simctl`), give it a `handler` so it is reset
through that tool instead of being deleted behind its back, and consider a `threshold_bytes` below
which it is only worth offering as `Review`.

## Things that are deliberate, not oversights

- `.worktree/` is walked into, never queued. Removing a worktree is `git worktree remove`.
- `~/Library/Developer/CoreSimulator/Devices` and Docker storage are out of scope.
- Sizes are `st_blocks * 512`, not `st_size` — APFS clones make the latter over-report ~3x.

Please do not add third-party dependencies, and do not add a code path that deletes without a
confirmation token.

## Code of conduct

Be decent. Harassment or personal attacks in issues or pull requests get you removed from the
project, at the maintainer's discretion.

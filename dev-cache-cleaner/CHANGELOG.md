# Changelog

## Unreleased

### Added

- AI toolchain cache groups: `--caches ai` (Safe caches, rotated T3/Cursor/Windsurf logs, old
  Claude/OMP CLI versions with active/newest & non-semver dirs exempt, Codex `.tmp`/install
  leftovers/`logs_*.sqlite*`, Cursor/Windsurf caches, Magpie/Copilot/Antigravity caches) and
  `--caches ai-heavy` (Moderate/Review: Claude Cowork VM, Codex runtime/history/images,
  folder-aggregated Claude `.jsonl` transcripts via `session_transcripts` handler with activity
  tagging, OMP puppeteer/sessions/blobs, HuggingFace/Ollama/LM Studio local models, and large
  `~/.cache/*` >= 200 MB fallback).
- `--report-protected` (auto-enabled for `ai`/`ai-heavy`) to explicitly report hard-protected AI
  memory & project configs with sizes without ever queuing them, `--read-only` strict zero-write
  mode, `scan --min-mb`/`--top`, and `prepare --category`/`--exclude-category`.
- Mid-flight updater guard (`updater_guard` + `check_open`) on Sparkle/GoogleUpdater/`*-updater`/
  `*/Updates` (downgrades to `Review` and skips at execute if open, written < 1h, or updater
  running), recent `DeviceSupport` (<= 30d) auto-downgrade to `Review`, `swiftpm_cache` moved to
  `Moderate`, `-updater`/`-helper`/`-shipit` + `com.openai.sky.cuaservice` orphan ownership fixes,
  and self-pruning of old compiled `.dylib`s and >7d stale `BATCH-*.json` in `STATE_DIR`.
- Single-source-of-truth dynamic rule passing from Python into C `scan_tree` (eliminating dual
  Python/C rule maintenance), batched Finder Trash (`move_to_trash_many`) for multi-file handlers,
  scoped updater-process matching, and Docker/OrbStack VM disk size reporting in `disk`.
- Expanded `apps` group: Chromium `Shared Dictionary`/`GraphiteDawnCache`/`Dawn*Cache`,
  `*-updater` and `*/Updates` leftovers, and `>= 50 MB` app logs via `rotated_logs` handler.
- Hard AI memory & config protection in `is_protected` (`~/.claude/projects/*/memory`,
  `~/.codex/memories*.sqlite*`, `~/.codex/state_*.sqlite*`, `~/.t3/userdata/state*.sqlite*`,
  `~/.agents`, `~/.omp/agent/memories`, `CLAUDE.md`, `AGENTS.md`, `MEMORY.md`) plus protected
  subtree closure for `.codex`/`.claude`.
- Native macOS C engine (`getattrlistbulk(2)` + `libproc`, auto-compiled & cached in `STATE_DIR`,
  clean `du -skx`/`ps`/`lsof` fallback): P-core QoS work-stealing `size_batch` (`nt=6` APFS sweet
  spot) with per-root hard-link inode dedup and same-FS guard, multi-threaded C `scan_tree` walker,
  8-thread single-pass `paths_open_mask`, two-phase unified CLI pipeline, O(1) `match_rule` and
  `installed_owner`, and `mtime`-keyed `installed_bundle_ids` cache (~15.8x faster full-Mac cold
  scan: `22.2s -> 1.4s`, ~96.6% kernel CPU; ~1,200x–15,000x faster open-handle/bundle-ID checks).
- `tests/test_invariants.py`: property-based tests & formal invariant verification covering all
  historical regressions and 9 newly audited invariants (including `SHARED_CAS` in `is_protected`,
  order-invariant 3-level `dedupe_nested`, `category` in batch digest, parent-symlink & rule
  revalidation, `tmp_agent_session` sub-session revalidation, and hard-link/sparse sizing).
- Whole-Mac sources, merged in from the separate `mac-cleanup` skill (now removed) and a full
  day of manual cleanup: `apps` cache group (Electron caches, Sparkle and GoogleUpdater leftovers,
  large `~/Library/Caches/*` as Review), device install deltas and XcodeBuildMCP workspaces in
  `apple`, `--orphans` for data of uninstalled apps, and a `disk` command that reports free space,
  Trash and Time Machine local snapshots.
- DerivedData is recognised by its contents, so agents' `/tmp/<name>-dd` directories are found.
- `references/manual-sources.md`: System Data, simulator runtimes, GB vs GiB, DeviceFS, in-app
  storage, agent git refs.

### Changed

- Orphan ownership also counts helper bundles inside installed apps, Electron package names
  and known command-line tools, which removes three false positives (UGREEN NAS, Microsoft
  AutoUpdate, Crashlytics `upload-symbols`). Orphans written to in the last 3 days say so.
- `XCTestDevices` is `Safe` above 20 GB **or** 20 devices, matching `xcode-concurrency`, and
  says its size is an upper bound (APFS clones).
- `*.xcarchive` is `Moderate` (category `build_archives`): a release archive in a repo can hold
  the only dSYMs of a shipped build.
- Nested items are no longer counted twice: the inner item is kept and subtracted from the outer.
- Scan data is written to `~/.cache/dev-cache-cleaner/scan-data.json` instead of the current
  directory.
- The skill takes the user's go-ahead in chat as the confirmation and recommends `--permanent`
  for `Safe` items.

### Security

- Global Xcode DerivedData is scanned one child at a time and the shared CAS is skipped.
  Previously the whole folder, CAS included, was one `Safe` item, so `--ids safe` could trash
  the 25 GB shared cache. Execute also refuses the shared CAS (or any parent of it).
- Protected paths are compared canonically. `/tmp`, `/var`, `/private/tmp` and `/private/var`
  previously reported as unprotected because they are symlinks into `/private`.
- Trash deletion passes the path as an `osascript` argument instead of interpolating it into the
  AppleScript source, so a filename containing a quote can no longer execute as script.
- Protected roots now protect their whole subtree. `/private/var/db`, `~/Library/Safari` and the
  like previously reported as unprotected, so an explicit `--path` into a protected root could
  walk in and queue name-matched directories. Sanctioned exceptions are enumerated: the
  `--caches` targets, `/private/tmp`, and the user's `$TMPDIR`.
- The batch id is now a digest of the batch contents and is re-verified at execution, so a batch
  file edited after confirmation is refused.

### Changed

- `.worktree/DerivedData` is reported per slot instead of as one Safe item: reusable `sim`/`device`
  and live-worktree `wt-*` slots are `Review` with their last-used date; orphaned `wt-*`, idle
  `tmp-*`/non-standard slots and private CAS dirs are `Safe`; a slot in use is skipped. The scan
  notes when the shared compilation cache exceeds 30 GB (Xcode prunes it to that limit; never queued).

- New `Review` risk tier, never selected by `--ids safe`: generically-named `build`/`out`/`dist`/
  `target` that `git check-ignore` does not vouch for, unrecognized `/private/tmp` entries
  (previously `Safe` on mtime alone), and idle agent scratch directories.
- `--permanent` unlinks file candidates such as `*.ipa` instead of calling `rmtree` on them.
- Execution guard covers more compilers, and skips Xcode/CoreSimulator-owned items while GUI Xcode
  or the Simulator is running rather than aborting the whole run.

# Design notes

Why the tool is shaped the way it is. Useful if you want to audit invariants or add a rule or cache target.

## Scan -> prepare -> confirm -> execute

Deletion is separated from discovery by a batch file and a confirmation token so that an *agent*
driving this tool cannot go from "user asked about disk space" to "40 GB deleted" in one step.
The token is `确认 <BATCH-ID>` or `confirm <BATCH-ID>`. The batch ID is derived from a SHA-256
digest over the canonical item list (`path`, `risk`, `category`, `handler`) plus the creation time,
and that digest is recomputed from the batch file at execute time. Editing the batch file to swap a
path, downgrade risk, or forge a category/handler invalidates the digest and execution refuses.

## Risk tiers, not a single "safe to delete" flag

`Safe` means a rebuild or normal app launch regenerates it with negligible cost. `Review` means the
tool has a candidate without proof of disposability (ambiguous folder names not ignored by git,
recently used `DeviceSupport`, active AI sessions, running app caches, or unowned Library folders)
and refuses to guess on the user's behalf. `Moderate` means it is reinstallable, but you pay real
network/rebuild cost or lose symbols (`swiftpm_cache`, `pnpm_store`, `Xcode Archives`,
`huggingface_cache`). Keeping these apart lets `--ids safe` stay genuinely zero-regret.

## Trash by default (and safe batch Trash)

Finder `delete` via `osascript` is used by default rather than `rm -rf`, so mistakes are
recoverable. Paths are always passed as `osascript` `argv` elements (`on run argv`), never
interpolated into AppleScript source — filenames containing quotes or shell metacharacters cannot
inject code. Multi-file handlers (`rotated_logs`, `session_transcripts`) batch their file list into
a single `move_to_trash_many()` Finder call instead of spawning one `osascript` per file.
`--permanent` exists for immediate space recovery and refuses anything not classified `Safe`.

## Native macOS C engine with single-source-of-truth rules

On macOS, scanning hundreds of thousands of files via Python `os.walk` + subprocess `du`/`lsof`/`ps`
takes 20+ seconds. `scripts/cleaner.py` embeds a small zero-dependency C helper compiled once into
`~/.cache/dev-cache-cleaner/native-<sha10>.dylib` (with clean `du -skx`/`ps`/`lsof` fallbacks and
automatic pruning of older `.dylib` builds):

- **`size_batch`**: P-core QoS (`QOS_CLASS_USER_INTERACTIVE`) work-stealing `getattrlistbulk(2)`
  pool tuned to `nt=6` (the APFS VFS scaling sweet spot on Apple Silicon, where ~98.9% of CPU time
  is kernel metadata traversal), with per-root hard-link inode deduplication (`nlink > 1`) and
  same-filesystem (`st_dev`) checks.
- **`scan_tree`**: Work-stealing `getattrlistbulk(2)` directory walker for workspace roots. All
  matching, pruning, and protection tables (`RULES`, `PROTECTED_NAMES`, `PRUNE_EXTS`,
  `WORKTREE_DIRS`) are passed from Python at call time so Python remains the single source of truth
  and the C walker can never drift.
- **`paths_open_mask`**: 8-thread single-pass `libproc` (`PROC_PIDVNODEPATHINFO` +
  `PROC_PIDLISTFDS`/`PROC_PIDFDVNODEPATHINFO`) checker that tests an entire batch of candidate
  paths against all open file descriptors in ~10 ms.
- **Two-phase CLI pipeline**: `main()` discovers all sources in parallel first, then dispatches one
  unified `size_batch` call concurrently with `paths_open_mask`, `git check-ignore`, and rotated-log
  evaluation to avoid thread oversubscription on XNU VFS locks.

## Why names, globs, and content checks

Build output is identified primarily by directory name because it is fast, predictable, and easy to
audit. Globs cover per-task DerivedData directories named by agents (`task-104-tests-derived`,
`CodexDerivedData-mac`), and content detection (`Build/Products` or `Build/Intermediates.noindex`
plus `info.plist`/`Logs`/`ModuleCache.noindex`/`SourcePackages`) catches DerivedData under any
name.

Ambiguous names (`build`, `out`, `dist`, `target`) are `Review` unless `git check-ignore` confirms
the repository treats them as ignored. The same evidence check is re-run at execute time.

## Protected paths, AI memory, and containment invariants

- `/tmp`, `/var`, and `/etc` are symlinks into `/private` on macOS, so both spellings are tracked
  and every candidate is canonically `resolve()`d before comparison.
- Protected roots protect their entire subtree; only explicitly enumerated targets (`CACHE_TARGETS`,
  `/private/tmp/*`, `$TMPDIR/*`, and direct bundle-ID orphan folders) are sanctioned exceptions.
- **Hard-protected subtrees** (`SHARED_CAS` = `CompilationCache.noindex`, `.git`, `.codex`,
  `.claude`, and `AI_PROTECTED_SPECS` covering Claude project `memory/`, Codex `memories*` &
  `state_*.sqlite*`, T3 `state*.sqlite*`, `~/.agents`, `CLAUDE.md`, `AGENTS.md`) are protected
  unconditionally — even against ancestor deletion (`_contains_hard_protected`).
- Folder-aggregated `session_transcripts` keeps `~/.claude/projects/<project>` itself protected as
  a directory while only inspecting/removing verified non-symlink `.jsonl` files inside it.

## Live-process, updater, and execute-time re-validation

- Compilers and test runners abort `execute` outright; GUI Xcode/Simulator skip only Apple-state
  items; running Electron/IDE apps skip their own caches.
- Updater caches (`sparkle_downloads`, `google_updater_crx`, `*-updater`, `*/Updates`) are guarded
  by open-handle checks, scoped updater process checks, and a 1-hour recent-write window so a
  mid-flight auto-update can never be corrupted.
- Every item is re-validated immediately before deletion (still exists, no symlink in path or any
  parent directory, not protected or containing hard-protected subtrees, still matches its exact
  target/rule, not in use).

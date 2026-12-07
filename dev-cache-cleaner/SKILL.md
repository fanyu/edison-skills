---
name: dev-cache-cleaner
description: Find and reclaim disk space on a developer's Mac - build outputs and agent leftovers (DerivedData under any name, /private/tmp, .worktree slots, xcresult), toolchain caches (Xcode, SPM, CocoaPods, npm, pip, cargo, Gradle, Homebrew), AI tool caches/logs/old binaries/local models (Claude, Codex, Cursor, Windsurf, T3 Code, Oh My Pi, Magpie, Copilot, Antigravity, HuggingFace, Ollama, LM Studio) while hard-protecting and reporting AI memory & configs, device install deltas, Electron app caches, updater leftovers, data of uninstalled apps, plus Trash and Time Machine local snapshots. Use when asked to clean caches, audit AI tool disk usage, free disk space, explain "System Data", or find leftovers of deleted apps.
---

# Dev Cache Cleaner

Reclaim disk space on a developer's Mac without deleting source, user data, or AI memory.
Engine: `scripts/cleaner.py` (`scan` → `prepare` → `execute`, plus `disk`). Zero third-party dependencies.

## 0. Start with `disk`

```bash
python3 "$SKILL_DIR/scripts/cleaner.py" disk
```

Shows free space, Trash size, and Time Machine local snapshots. Check before and after cleaning:
**deleted files stay allocated while a local snapshot or the Trash still holds them.**
Remove snapshots with `tmutil deletelocalsnapshots <date>`; empty the Trash with
`osascript -e 'tell application "Finder" to empty trash'` (retry on Finder prompt error `-128`).
Both are irreversible: ask first.

## 1. Scan (read-only)

```bash
python3 "$SKILL_DIR/scripts/cleaner.py" scan --preset all --caches apple,apps,ai --orphans
# Pure AI investigation (zero disk writes, includes Protected AI Memory & Configs table):
python3 "$SKILL_DIR/scripts/cleaner.py" scan --caches ai,ai-heavy --read-only
```

- `--preset all`: `~/Developer` (`DEV_CACHE_CLEANER_ROOT`), `/private/tmp`, global DerivedData.
- `--caches <groups|all>`: `apple`, `apps`, `ai`, `ai-heavy`, `node`, `python`, `rust`, `go`, `jvm`, `brew`
  (`scan --list-caches` prints every target).
  - `ai`: Safe AI caches, rotated logs, Cursor/Windsurf caches, and old Claude/OMP binaries (active/newest & non-semver dirs exempt).
  - `ai-heavy`: Moderate/Review AI VMs, runtimes, folder-aggregated Claude `.jsonl` transcripts with activity status, Codex/OMP sessions, local model weights (HuggingFace/Ollama/LM Studio), and large `~/.cache/*` (>= 200 MB) fallback.
- `--orphans`: `~/Library` folders named for a bundle ID not owned by any installed app or launchd job (`Review`).
- `--report-protected`: Prints `## Protected AI Memory & Configs (Kept — Never Queued)` with paths and sizes (auto-enabled whenever `ai` or `ai-heavy` is scanned).
- `--read-only`: Strict zero-write mode — skips writing `scan-data.json`, `app-owners.json`, and compiling new native dylibs. Use whenever the user asks for an investigation-only scan with zero file modifications.
- `--min-mb N` / `--top N`: Filter out items smaller than `N` MB or limit printed table rows to top `N` (full filtered list is still written to `scan-data.json`).
- Otherwise scan data goes to `~/.cache/dev-cache-cleaner/scan-data.json` (the default for `prepare`).

Show the total, top cleanable items (full absolute paths, sizes, risk, notes), and protected AI memory/configs when relevant. Sizes are allocated blocks, like `du`.

## 2. Prepare, confirm, execute

```bash
python3 "$SKILL_DIR/scripts/cleaner.py" prepare --ids safe [--exclude-category ...]   # or --category ... / --ids ITEM-001 ITEM-004
python3 "$SKILL_DIR/scripts/cleaner.py" execute --batch BATCH-XXXX --confirm "确认 BATCH-XXXX" [--permanent]
```

- **Confirmation.** The user's go-ahead in chat on the items you listed is the confirmation; pass the token yourself. When the user asked to clean `Safe` items without asking, a `Safe`-only batch needs no further question. `Moderate`, `Review`, and orphan items always need explicit approval on those named items.
- **`--permanent` for `Safe` items.** Trash does not free space until emptied. Use Trash (the default) for `Review`/`Moderate`/orphans so they remain restorable.
- `execute` aborts while compilers/test runners are running, skips Apple/Simulator state while those apps are open, skips app caches while their app is running, and re-validates every item before deletion.
- Run `disk` again afterwards and report the real change in free space.

## What it finds

| Source | Risk |
| :--- | :--- |
| Project build output: `.build`, `DerivedData`, `*DerivedData*`, `*-derived`, `TestResults`, `*.xcresult`, `*.ipa`, `.next`, `.asc/*`; `build`/`out`/`dist`/`target` only if git-ignored | Safe (else Review) |
| `*.xcarchive` anywhere (holds dSYMs of shipped builds) | Moderate |
| DerivedData **under any name**, recognised by contents (`Build/Products` + `info.plist`/`Logs`) | Safe |
| `.worktree/DerivedData/<slot>`: `sim`/`device`/live `wt-*` vs orphaned `wt-*`/idle `tmp-*` | Review / Safe |
| `/private/tmp`: build artifacts (any age); idle > 7d entries; idle unheld `claude-*/s/*` sub-sessions | Safe / Review |
| `apple`: global DerivedData (shared CAS protected), stale DeviceSupport (> 30d; recent <= 30d downgraded to `Review`), Previews, Xcode/CoreSimulator caches, XCTestDevices (> 20 GB or > 20 devices), CocoaPods/Carthage, `AppInstallationBinaryDeltas`, XcodeBuildMCP workspaces | Safe (recent DeviceSupport Review; SPM cache & Archives Moderate) |
| `apps`: Electron/Chromium caches (`Cache`, `Code Cache`, `GPUCache`, `Service Worker/CacheStorage`, `Shared Dictionary`, `Dawn*Cache`), Sparkle, GoogleUpdater, `*-updater`, `*/Updates` | Safe (Review if running, open, or updater active / written < 1h) |
| `apps`: large `~/Library/Logs/*` & `Application Support/*/Log` (>= 50 MB, rotated/non-open only); `~/Library/Caches/*` >= 500 MB | Review |
| `ai`: old Claude/OMP binaries (active/newest kept), Claude/Codex/Cursor/Windsurf/T3/OMP/Magpie/Copilot/Antigravity caches & rotated logs, Codex `logs_*.sqlite*` | Safe (open/rotated/version guarded) |
| `ai-heavy`: Claude Cowork VM, Codex runtime, HuggingFace (`Moderate`); folder-aggregated Claude `.jsonl` transcripts (`memory/` hard-protected), Codex/OMP sessions & `thread_history_*.sqlite*` (activity-tagged), Ollama/LM Studio models, large `~/.cache/*` >= 200 MB (`Review`) | Moderate / Review |
| `--orphans`: unowned bundle-ID folders across `~/Library/{Application Support,Caches,Containers,Group Containers,HTTPStorages,WebKit,Saved Application State,Logs}` | Review |
| `Pods`, `node_modules`, `.venv`, `vendor`, `SourcePackages`, pnpm store, Gradle/Maven/Go modules | Moderate |

Full rules: `references/rules.md`. Never-queued paths: `references/protected-paths.md`.
Manual sources (System Data, simulator runtimes, in-app storage, git refs): `references/manual-sources.md`.

## Judgement calls

- **Reused download caches** (SwiftPM, npm, pip, uv, HuggingFace) and **active DeviceSupport**: keep unless short on space; note re-download cost.
- **Xcode `Archives` / `*.xcarchive`**: hold dSYMs for shipped builds; offer archiving externally before deleting.
- **APFS clones**: `XCTestDevices` and cloned simulators share blocks, so `du` is an upper bound; report real free-space change from `disk`.
- **Orphans**: Spotlight can miss apps on external disks, and CLI tools can own bundle-ID folders (add to `TOOL_OWNED_IDS`). Recently written orphans (< 3 days) are flagged. For app-name folders (not bundle IDs), confirm removal via exact `mdfind "kMDItemFSName == '<Name>.app'"` (never substring wildcards).
- **Non-cache app state** (`Local Storage`, `IndexedDB`, `Cookies`, app databases): never queue.
- **AI memory & active sessions**: `memory/` / `memories/`, `CLAUDE.md`, `AGENTS.md`, `auth.json`, `state_*.sqlite*`, `state*.sqlite*`, and `~/.agents` are hard-protected and surfaced in the Protected table when scanning AI groups; keep `active` (< 7d) sessions for ongoing projects unless the user explicitly asks to clear them.
- **`du` vs System Settings**: see `references/manual-sources.md`.

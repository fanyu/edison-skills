# dev-cache-cleaner

A fast, zero-dependency **macOS Agent Skill + CLI** that audits and safely reclaims disk space left behind by build tools, desktop apps, and AI coding agents — while hard-protecting source code, git metadata, live worktrees, Xcode shared compilation caches, and AI memory/configs.

Every cleanup follows a strict **scan → prepare → confirm → execute** lifecycle: nothing is deleted without a content-signed batch token, deletions go to the macOS Trash by default, and every path is re-validated immediately before removal.

---

## Key Features

### 1. Developer & Apple Build Artifacts
- **Workspace build outputs**: `.build`, `DerivedData`, `*DerivedData*`, `*-derived`, `TestResults`, `*.xcresult`, `*.ipa`, `.next`, `.asc/*`, plus `build`/`out`/`dist`/`target` (**only `Safe` when `git check-ignore` confirms**, otherwise `Review`).
- **Content-detected DerivedData**: recognises agent-created Xcode DerivedData under *any* directory name (e.g. `/private/tmp/app-audit-dd-ios`) by structure (`Build/Products` or `Build/Intermediates.noindex` + `info.plist`/`Logs`).
- **Worktree-aware DerivedData slots**: never deletes `.worktree/` checkouts; classifies each `.worktree/DerivedData/<slot>` individually (`sim`/`device`/live `wt-*` → `Review`; orphaned `wt-*`/idle `tmp-*` → `Safe`; private CAS → `Safe`).
- **Apple toolchain caches (`--caches apple`)**: global DerivedData (one project at a time; **`CompilationCache.noindex` shared CAS is hard-protected**), `iOS DeviceSupport` (**recently used <= 30 days automatically downgraded to `Review`**, stale > 30 days → `Safe`), SwiftUI Previews, Xcode/CoreSimulator caches, `XCTestDevices` (reset safely via `xcrun simctl`, never `rm`), `AppInstallationBinaryDeltas`, XcodeBuildMCP workspaces, CocoaPods, Carthage, SwiftPM (`Moderate`), and Xcode Archives (`Moderate`).
- **Multi-language toolchains**: opt-in groups for `node` (npm, Yarn, pnpm), `python` (pip, uv), `rust` (Cargo), `go` (build & mod caches), `jvm` (Gradle, Maven), and `brew`.

### 2. AI Coding Tool Caches & Hard Memory Protection
- **`--caches ai` (`Safe`)**:
  - Old Claude Code CLI versions (`~/.local/share/claude/versions/*`, active binary & dotfiles exempt) and old Oh My Pi natives (newest semver & non-semver dirs like `grammars` exempt).
  - Caches & rotated logs for Claude CLI, Codex (`.tmp`, `cache`, `plugins/cache`, `backups`, `codex-runtime-install-*`, `logs_*.sqlite*`), Cursor & Windsurf (`CachedData`, `CachedExtensionVSIXs`, rotated `logs`), T3 Code rotated logs, Oh My Pi, GitHub Copilot, and Gemini/Antigravity CLI.
  - Rotated log handler (`rotated_logs`) removes only historical non-open rotated files while preserving active logs and `.lock` files.
- **`--caches ai-heavy` (`Moderate` / `Review`)**:
  - Claude Cowork VM (`vm_bundles`), Codex primary runtime, HuggingFace cache (`Moderate`).
  - **Folder-aggregated Claude session transcripts** (`~/.claude/projects/*`, `session_transcripts` handler): reports one clean row per project with `.jsonl` count, total size, and **active (<= 7d) vs idle** status — while keeping the project folder and sibling `memory/` hard-protected.
  - Codex `thread_history_*.sqlite*`/sessions/generated images, Oh My Pi sessions/puppeteer/blobs, Ollama & LM Studio local model weights, plus a large `~/.cache/*` (>= 200 MB) fallback to catch unlisted tools.
- **Explicit Protected AI Memory & Config Report (`--report-protected`)**:
  - Auto-enabled whenever `ai` or `ai-heavy` is scanned. Outputs a dedicated **`## Protected AI Memory & Configs (Kept — Never Queued)`** table listing paths, sizes, and reasons for `~/.claude/projects/*/memory`, `~/.claude/{CLAUDE.md,settings.json,skills,agents,hooks,plugins,profiles}`, `~/.claude.json`, `~/.codex/{config.toml,AGENTS.md,auth.json,memories*,state_*.sqlite*,skills,agents,rules}`, `~/.t3/userdata/{state*.sqlite*,settings.json,secrets}`, `~/.agents`, `~/.omp/agent/memories`, and project-level `.claude`/`.codex` directories.
  - Protected entries are never written to `scan-data.json` and can never be selected by `prepare` or `execute`.

### 3. Desktop Apps, Updaters, Orphans & Disk Health
- **App caches (`--caches apps`)**: Electron/Chromium `Cache`, `Code Cache`, `GPUCache`, `Service Worker/CacheStorage`, `Shared Dictionary`, `GraphiteDawnCache`, `DawnGraphiteCache`, `DawnWebGPUCache` (login state like `Local Storage`, `IndexedDB`, `Cookies` is never touched), large rotated app logs (>= 50 MB), and large `~/Library/Caches/*` (>= 500 MB, `Review`).
- **Mid-flight updater protection**: Sparkle (`org.sparkle-project.Sparkle`), GoogleUpdater, `*-updater`, and `*/Updates` are guarded by open-handle checks, scoped updater process checks, and a 1-hour recent-write window so an active auto-update can never be corrupted.
- **Uninstalled app leftovers (`--orphans`)**: inspects 8 `~/Library` roots for bundle-ID folders not owned by any installed `.app` (including nested helper bundles & Electron `app.asar` IDs), launchd job, or known CLI tool; handles `-updater`/`-helper`/`-shipit` suffixes and flags recently written (< 3 days) folders.
- **Disk & snapshot report (`disk`)**: reports real free space (decimal GB), Trash size, Docker/OrbStack VM disk size (if present), and Time Machine local snapshots (which hold deleted APFS blocks until pruned).

---

## Performance

Built for speed with **zero external dependencies**. On macOS, `scripts/cleaner.py` auto-compiles an embedded C helper once into `~/.cache/dev-cache-cleaner/native-<hash>.dylib` (auto-pruning older builds and falling back cleanly to `du -skx`/`ps`/`lsof` if `cc` is unavailable):

- **`size_batch`**: P-core QoS (`QOS_CLASS_USER_INTERACTIVE`) work-stealing `getattrlistbulk(2)` pool tuned to `nt=6` (the APFS VFS scaling optimum on Apple Silicon), with per-root hard-link inode deduplication (`nlink > 1`) and same-filesystem (`st_dev`) checks.
- **`scan_tree`**: Work-stealing `getattrlistbulk(2)` workspace scanner driven dynamically by Python's rule tables (single source of truth — zero Python/C rule drift).
- **`paths_open_mask`**: 8-thread single-pass `libproc` open-FD/vnode checker scanning all running processes once per batch.
- **Two-phase unified pipeline**: Parallel discovery followed by a single unified `size_batch` call overlapped with `paths_open_mask`, `git check-ignore`, and rotated-log scanning.

### Measured Benchmarks (12-core Apple Silicon Mac, ~100 GB / ~64,000 directories)

| Benchmark | Pure Python (`du`/`lsof`/`glob`) | Native C Engine | Speedup |
|---|---:|---:|---:|
| Full-Mac cold scan (`--preset all --caches apple,apps --orphans`) | `22.21 s` | **`1.40–1.43 s`** | **~15.8×** |
| Full-Mac + AI cold scan (`apple,apps,ai,ai-heavy --orphans`, 193 items / 100.9 GB) | — | **`1.46–1.49 s`** | — |
| Workspace scan (`--path ~/Developer`) | `5.79 s` | **`0.43 s`** | **~13.5×** |
| AI caches only (`--caches ai`) | — | **`0.09 s`** | — |
| AI full read-only audit (`--caches ai,ai-heavy --read-only`) | — | **`0.23 s`** | — |
| 27 GB shared compilation cache (`shared_cas_note`) | `1,371 ms` | **`86.3 ms`** | **~15.9×** |
| Open-handle checks (11 paths) | `~12,280 ms` (`lsof`) | **`10.1 ms`** (`libproc`) | **~1,200×** |
| Installed app bundle-ID discovery (`installed_bundle_ids`) | `2,323 ms` | **`0.15 ms`** | **~15,000×** |
| Full test suite (38 → 65 tests) | `11.31 s` | **`2.0–4.7 s`** | **~5×** |

> **Hardware ceiling verification**: On a full-Mac cold scan (`real 1.46s`, `user 0.26s`, `sys 7.45s`), **96.6%** of total CPU time (and **98.9%** inside `size_batch`) is spent inside Darwin's XNU/APFS kernel metadata traversal — userspace overhead is under 4%.

---

## Install

### As an AI Agent Skill (Claude Code, Codex, T3 Code, etc.)

```bash
git clone https://github.com/fanyu/edison-skills.git
cp -R edison-skills/dev-cache-cleaner ~/.agents/skills/
# or for Claude Code:
cp -R edison-skills/dev-cache-cleaner ~/.claude/skills/
```

Then ask your agent naturally, e.g.:
- *"Audit AI tool caches and logs on my Mac (read-only) and list which project configs and memories are protected."*
- *"Scan my Mac for safe build/cache space to reclaim and check Time Machine snapshots."*

### As a Standalone CLI

No installation or virtual environment required — just Python 3.9+:

```bash
python3 scripts/cleaner.py disk
python3 scripts/cleaner.py scan --caches ai,ai-heavy --read-only
```

---

## Quick Start (CLI)

```bash
# 0. Check free space, Trash, Docker/OrbStack VM disk, and Time Machine local snapshots
python3 scripts/cleaner.py disk

# 1a. Strict zero-write investigation (no files written anywhere, includes Protected AI table)
python3 scripts/cleaner.py scan --caches ai,ai-heavy --read-only

# 1b. Full developer Mac scan (saves JSON to ~/.cache/dev-cache-cleaner/scan-data.json)
python3 scripts/cleaner.py scan --preset all --caches apple,apps,ai,ai-heavy --orphans --min-mb 50 --top 25

# 2. Prepare a content-signed batch (all Safe items, or filter by category)
python3 scripts/cleaner.py prepare --ids safe
python3 scripts/cleaner.py prepare --ids safe --exclude-category xcode_derived_data
python3 scripts/cleaner.py prepare --category t3_rotated_logs codex_tmp codex_cache

# 3. Dry-run, then execute with the exact confirmation token printed by prepare
python3 scripts/cleaner.py execute --batch BATCH-XXXXXXXX --confirm "confirm BATCH-XXXXXXXX" --dry-run
python3 scripts/cleaner.py execute --batch BATCH-XXXXXXXX --confirm "confirm BATCH-XXXXXXXX"

# Optional: permanently delete Safe-only items immediately (refuses Moderate/Review)
python3 scripts/cleaner.py execute --batch BATCH-XXXXXXXX --confirm "confirm BATCH-XXXXXXXX" --permanent

# List every supported cache group and target path
python3 scripts/cleaner.py scan --list-caches
```

### Key CLI Flags

| Command | Flag | Purpose |
|---|---|---|
| `scan` | `--preset all` | Scan `~/Developer` (`DEV_CACHE_CLEANER_ROOT`), `/private/tmp`, and global DerivedData |
| `scan` | `--caches <groups\|all>` | Opt-in cache groups: `apple`, `apps`, `ai`, `ai-heavy`, `node`, `python`, `rust`, `go`, `jvm`, `brew` |
| `scan` | `--orphans` | Scan 8 `~/Library` roots for unowned bundle-ID folders (`Review`) |
| `scan` | `--report-protected` | Print hard-protected AI memory & config paths (auto-enabled for `ai`/`ai-heavy`) |
| `scan` | `--read-only` | Strict zero-write mode: skips writing `scan-data.json`, `app-owners.json`, and compiling new `.dylib`s |
| `scan` | `--min-mb N` / `--top N` | Filter items `< N` MB / cap printed table rows to top `N` |
| `prepare` | `--ids safe \| ITEM-...` | Select all `Safe` items or explicit IDs |
| `prepare` | `--category` / `--exclude-category` | Filter prepared batch by category |
| `execute` | `--dry-run` / `--permanent` | Preview re-validation without deleting / permanently delete `Safe`-only items |

---

## Safety Architecture

- **Four risk tiers**: `Safe` (zero-regret ephemeral output; only tier selected by `--ids safe` and allowed with `--permanent`), `Moderate` (re-downloadable/reinstallable with real cost), `Review` (requires human judgment), `Protected` (structurally impossible to queue or delete).
- **Content-signed batch tokens**: The batch ID is derived from a SHA-256 digest of `(path, risk, category, handler)` + creation time; editing the batch file after preparation invalidates the token and aborts execution.
- **Canonical & symlink safety**: Resolves macOS `/tmp`, `/var`, `/etc` → `/private/*` aliases; rejects symlinks in both the target and any ancestor directory at execute time.
- **Hard-protected containment**: Protected roots protect their entire subtree; `SHARED_CAS` (`CompilationCache.noindex`), `.git`, `.codex`, `.claude`, and all `AI_PROTECTED_SPECS` paths are protected unconditionally — including against ancestor deletion.
- **Safe Finder Trash**: Paths are passed strictly as `osascript` `argv` elements (immune to quote/command injection), with multi-file handlers batched into a single Finder call.
- **Live-process & execute-time re-validation**: Aborts while compilers/test runners run; skips open Apple/app/updater items; re-verifies every item's existence, rule match, `git check-ignore`, open handles, and version exemption right before removal.
- **No double counting**: Multi-level nested items subtract inner sizes from outer items canonically; allocated blocks (`st_blocks * 512` / `ATTR_FILE_ALLOCSIZE`) with hard-link inode dedup match `du` on APFS clones and sparse files.

Out of scope by design: `~/Library/Developer/CoreSimulator/Devices`, live `.worktree` git checkouts (`git worktree remove`), Docker image pruning (`docker system prune`), and non-cache app databases (`Local Storage`, `IndexedDB`, `Cookies`).

---

## Requirements

- **macOS** (Apple Silicon or Intel)
- **Python 3.9+** (standard library only — zero third-party packages)
- **Optional**: Xcode Command Line Tools (`cc`) for the auto-compiled native C engine (clean automatic fallback to `du`/`ps`/`lsof` without it)
- First Trash deletion prompts once for **Automation → Finder**; sizing/removing certain `~/Library` caches requires **Full Disk Access** for your terminal.

---

## Testing

```bash
python3 -m unittest discover -s tests -v
```

Includes **65 tests** across `tests/test_cleaner.py` (unit tests) and `tests/test_invariants.py` (deterministic randomized property & formal invariant tests):
- `SHARED_CAS` & hard AI memory/config protection boundaries (including wildcard future SQLite schemas)
- Canonical & parent-symlink equivalence
- Order-invariant multi-level `dedupe_nested` size conservation
- Batch digest tamper rejection (path, risk, category, handler)
- Execute-time re-validation & `Safe`-only `--permanent` enforcement
- AppleScript `argv` injection resistance (single & batch Trash)
- Sparse file & cross-directory hard-link sizing accuracy
- Native C `scan_tree` ≡ Python walker equivalence & single-source-of-truth dynamic rules
- Live child-process `paths_open_mask` detection, scoped updater guard, recent `DeviceSupport` downgrade, and `--read-only` zero-write proof.

---

## Documentation

- [`SKILL.md`](SKILL.md) — Agent skill instructions & workflow
- [`references/rules.md`](references/rules.md) — Complete detection rules & risk tiers
- [`references/protected-paths.md`](references/protected-paths.md) — Protected paths & invariants
- [`references/manual-sources.md`](references/manual-sources.md) — System Data, Simulator runtimes, Docker, and git refs
- [`docs/DESIGN.md`](docs/DESIGN.md) — Architecture, native C engine, and design rationale
- [`CHANGELOG.md`](CHANGELOG.md) — Release history
- [`SECURITY.md`](SECURITY.md) — Threat model & vulnerability reporting

## License

MIT — see [`LICENSE`](LICENSE).

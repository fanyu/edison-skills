<p align="center">
  <img src="assets/hero-banner.svg" alt="dev-cache-cleaner — Fast, Safe macOS Cleaner for Developers and AI Coding Agents" width="100%" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/platform-macOS%20(Apple%20Silicon%20%2F%20Intel)-0f172a?style=flat-square&logo=apple&logoColor=white" alt="macOS" />
  <img src="https://img.shields.io/badge/python-3.9%2B%20(stdlib%20only)-1e3a5f?style=flat-square&logo=python&logoColor=38bdf8" alt="Python 3.9+" />
  <img src="https://img.shields.io/badge/dependencies-0-064e3b?style=flat-square" alt="Zero Dependencies" />
  <img src="https://img.shields.io/badge/tests-65%20unit%20%2B%20invariant%20passing-065f46?style=flat-square" alt="65 Tests Passing" />
  <img src="https://img.shields.io/badge/full--Mac%20scan-1.4s%20(15.8%C3%97)-0c4a6e?style=flat-square" alt="1.4s Full-Mac Scan" />
  <img src="https://img.shields.io/badge/license-MIT-334155?style=flat-square" alt="MIT License" />
</p>

<p align="center">
  <a href="#why-dev-cache-cleaner">Why</a> ·
  <a href="#performance">Performance</a> ·
  <a href="#safety-architecture">Safety Model</a> ·
  <a href="#what-it-scans">Coverage</a> ·
  <a href="#install">Install</a> ·
  <a href="#how-to-use">How to Use</a> ·
  <a href="#sample-output">Sample Output</a> ·
  <a href="#testing">Testing</a>
</p>

---

A fast, zero-dependency **macOS Agent Skill + standalone CLI** built for developers using Xcode, modern toolchains, and AI coding agents (Claude Code, Codex, Cursor, Windsurf, T3 Code, Oh My Pi, Ollama, LM Studio).

It finds **tens of gigabytes** of hidden build outputs, device deltas, stale caches, and AI logs in **~1.4 seconds** — while structurally protecting source code, live git worktrees, Xcode's shared compilation cache, and every AI `memory/` & config file.

---

## Why `dev-cache-cleaner`?

Generic macOS cleaners don't understand developer workspaces or AI coding agents — they either miss 40 GB of per-task `DerivedData` and AI transcripts, or blindly wipe active sessions, `CompilationCache.noindex`, and `.claude`/`.codex` configs.

| Capability | `dev-cache-cleaner` | Generic macOS Cleaners | Manual `rm -rf` / `du` |
|---|:---:|:---:|:---:|
| **AI agent caches, logs & old binaries** (Claude, Codex, Cursor, T3, OMP…) | ✅ | ❌ | Manual |
| **Hard-protects & explicitly reports AI `memory/` & configs** | ✅ | ❌ | ❌ Error-prone |
| **Xcode `.worktree/DerivedData/<slot>` & content-detected `DerivedData`** | ✅ | ❌ | ❌ |
| **Protects Xcode Shared CAS (`CompilationCache.noindex`)** | ✅ | ❌ | ❌ |
| **Active device `iOS DeviceSupport` auto-downgraded (`<= 30d` → Review)** | ✅ | ❌ | ❌ |
| **Mid-flight updater guard** (Sparkle / GoogleUpdater / open FDs) | ✅ | ❌ | ❌ |
| **`git check-ignore` evidence for ambiguous `build`/`out`/`dist`/`target`** | ✅ | ❌ | ❌ |
| **SHA-256 content-signed batch confirmation + execute-time re-validation** | ✅ | ❌ | ❌ |
| **Strict zero-write `--read-only` audit mode** | ✅ | ❌ | ✅ |
| **Full-Mac cold scan speed (~100 GB / ~64k dirs)** | **~1.4 s** | 15–60 s | 20–90 s |
| **Dependencies / cost** | **Zero deps · MIT** | Paid / closed-source | Free |

---

## Performance

<p align="center">
  <img src="assets/benchmark-chart.svg" alt="dev-cache-cleaner performance benchmark chart" width="100%" />
</p>

On macOS, `scripts/cleaner.py` auto-compiles an embedded zero-dependency C engine on first run (`~/.cache/dev-cache-cleaner/native-<hash>.dylib`, auto-pruning older builds and falling back cleanly to `du -skx` / `ps` / `lsof` if `cc` is absent):

| Component | How It Works |
|---|---|
| **`size_batch`** | P-core QoS (`QOS_CLASS_USER_INTERACTIVE`) work-stealing `getattrlistbulk(2)` pool tuned to `nt=6` (the Apple Silicon APFS VFS optimum), with per-root hard-link inode deduplication (`nlink > 1`) and same-filesystem (`st_dev`) checks. |
| **`scan_tree`** | Multi-threaded `getattrlistbulk(2)` workspace walker driven dynamically by Python's rule tables at runtime (single source of truth — zero Python/C rule drift). |
| **`paths_open_mask`** | 8-thread single-pass `libproc` FD/vnode scanner checking all target paths against every running process in one sweep (~10 ms). |
| **Two-phase pipeline** | Parallel discovery first, then a single unified `size_batch` overlapped with `paths_open_mask`, `git check-ignore`, and rotated-log evaluation. |

### Measured Benchmarks (12-Core Apple Silicon Mac · ~100 GB · ~64,000 Dirs)

| Workload | Before (Pure Python) | After (Native C Engine) | Speedup |
|---|---:|---:|---:|
| Full-Mac cold scan (`--preset all --caches apple,apps --orphans`) | `22.21 s` | **`1.40–1.43 s`** | **15.8×** |
| Full-Mac + AI (`apple,apps,ai,ai-heavy --orphans`, 193 items / 100.9 GB) | — | **`1.46–1.49 s`** | — |
| Workspace scan (`--path ~/Developer`) | `5.79 s` | **`0.43 s`** | **13.5×** |
| AI caches only (`--caches ai`) | — | **`0.09 s`** | — |
| AI full read-only audit (`--caches ai,ai-heavy --read-only`) | — | **`0.23 s`** | — |
| 27 GB Xcode shared CAS (`shared_cas_note`) | `1,371 ms` | **`86.3 ms`** | **15.9×** |
| Open-handle checks (11 paths) | `~12,280 ms` (`lsof`) | **`10.1 ms`** (`libproc`) | **~1,200×** |
| Installed app bundle-ID scan (`installed_bundle_ids`) | `2,323 ms` | **`0.15 ms`** | **~15,000×** |
| Full test suite (38 → 65 tests) | `11.31 s` | **`2.0–4.2 s`** | **~5×** |

> **Verified hardware ceiling**: On a full-Mac cold scan (`real 1.46s`, `user 0.26s`, `sys 7.45s`), **96.6%** of total CPU time (**98.9%** inside `size_batch`) is spent inside Darwin's XNU/APFS kernel metadata traversal. Userspace overhead is under 4%.

---

## Safety Architecture

<p align="center">
  <img src="assets/safety-pipeline.svg" alt="Four-stage safety pipeline: Scan, Prepare, Re-Validate, Execute" width="100%" />
</p>

### Risk Tiers

| Tier | Badge | Meaning | Selected by `--ids safe`? | Allowed with `--permanent`? |
|---|:---:|---|:---:|:---:|
| **Safe** | 🟢 | Ephemeral output regenerated cleanly by a rebuild or app launch | ✅ Yes | ✅ Yes |
| **Moderate** | 🟡 | Reinstallable, but incurs real re-download / symbol cost (SPM cache, pnpm store, Xcode Archives, HuggingFace) | ❌ No | ❌ Refused |
| **Review** | ⚪ | Needs human judgment (non-git-ignored `build`/`out`, running app caches, recent `DeviceSupport`, active AI sessions, orphans) | ❌ No | ❌ Refused |
| **Protected** | 🔴 | Source code, git metadata, system trees, `SHARED_CAS`, AI `memory/` & configs — **structurally impossible to queue** | ❌ Never | ❌ Never |

### Hard Guarantees
- **Content-signed batches**: The batch ID is a SHA-256 digest of `(path, risk, category, handler)` + timestamp. Editing the JSON after preparation invalidates the token and aborts execution.
- **Canonical & parent-symlink defense**: Resolves macOS `/tmp`, `/var`, `/etc` → `/private/*` aliases and rejects symlinks anywhere in the path or its ancestors.
- **Injection-safe batched Finder Trash**: Passes paths strictly as `osascript` `argv` elements (never interpolated into AppleScript source) and batches multi-file handlers into a single Finder call.
- **Live-process & mid-flight updater guards**: Aborts if compilers/test runners (`xcodebuild`, `swift-build`, `xctest`, `clang`, `ld`) are running; skips open Apple/app items; guards Sparkle/GoogleUpdater caches via open FDs, scoped updater processes, and a 1-hour write window.
- **Exact allocated block sizes**: Uses `ATTR_FILE_ALLOCSIZE` / `st_blocks * 512` with hard-link inode dedup and canonical multi-level nested subtraction so APFS clones and sparse files are never double-counted.

---

## What It Scans

| Group | Targets Covered | Risk & Guards |
|---|---|---|
| **Workspace (`--preset all`)** | `.build`, `DerivedData`, `*DerivedData*`, `*-derived`, `TestResults`, `*.xcresult`, `*.ipa`, `.next`, `.asc/*`, content-detected DerivedData, `.worktree/DerivedData/<slot>`, `/private/tmp` | `build`/`out`/`dist`/`target` require `git check-ignore`; live slots & open `/private/tmp/claude-*/s/*` sub-sessions guarded |
| **`apple`** | Global DerivedData (`SHARED_CAS` protected), `DeviceSupport` (`<= 30d` → `Review`, stale → `Safe`), Previews, Xcode/CoreSimulator caches, `XCTestDevices` (`simctl`), `AppInstallationBinaryDeltas`, CocoaPods, Carthage, SwiftPM (`Moderate`), Archives (`Moderate`) | Skips Apple state while Xcode/Simulator run |
| **`ai`** | Old Claude Code CLI binaries (active kept), old Oh My Pi natives (newest semver & `grammars` kept), Claude/Codex/Cursor/Windsurf/T3/OMP/Copilot/Antigravity caches & rotated logs, Codex `logs_*.sqlite*` | Open-handle, version-keep, and `rotated_logs` guarded |
| **`ai-heavy`** | Claude Cowork VM, Codex runtime, HuggingFace (`Moderate`); folder-aggregated Claude `.jsonl` transcripts (`memory/` protected, activity-tagged), Codex `thread_history_*.sqlite*` & sessions, OMP sessions/puppeteer/blobs, Ollama/LM Studio models, `~/.cache/* >= 200 MB` fallback | Active `<= 7d` sessions flagged to keep while working |
| **`apps`** | Electron/Chromium `Cache`, `Code Cache`, `GPUCache`, `Service Worker/CacheStorage`, `Shared Dictionary`, `Dawn*Cache`; Sparkle, GoogleUpdater, `*-updater`, `*/Updates`; large rotated logs (`>= 50 MB`); `~/Library/Caches/* >= 500 MB` | Login state (`Local Storage`, `IndexedDB`, `Cookies`) never touched; running apps & mid-flight updaters guarded |
| **`node` / `python` / `rust` / `go` / `jvm` / `brew`** | npm, Yarn, pnpm, pip, uv, Cargo, Go build/mod, Gradle, Maven, Homebrew | Opt-in per ecosystem |
| **`--orphans`** | Unowned bundle-ID folders across 8 `~/Library` roots (checks installed `.app`s, nested helpers, Electron `app.asar`, launchd jobs, `-updater`/`-helper`/`-shipit` suffixes, CLI tools) | Always `Review`; flags folders written within 3 days |
| **Hard-Protected (`--report-protected`)** | `~/.claude/projects/*/memory`, `~/.claude/{CLAUDE.md,settings.json,skills,agents,hooks,plugins,profiles}`, `~/.claude.json`, `~/.codex/{config.toml,AGENTS.md,auth.json,memories*,state_*.sqlite*,skills,agents,rules}`, `~/.t3/userdata/{state*.sqlite*,settings.json,secrets}`, `~/.agents`, `~/.omp/agent/memories`, project `.claude`/`.codex` | **Never queued or deletable**; reported separately with sizes |

---

## Install

### Option 1: Copy & Paste to Your AI Agent (Fastest)

Click the copy button on either prompt below and paste it directly into **Claude Code, Codex, T3 Code, Cursor, or any coding agent**:

**English:**
```text
Please install the dev-cache-cleaner skill from https://github.com/fanyu/edison-skills (subdirectory `dev-cache-cleaner`) into my agent skills directory (~/.agents/skills/dev-cache-cleaner, and also ~/.claude/skills/dev-cache-cleaner if ~/.claude exists). Run its unit tests to verify the install, then run `disk` to show my current free space and Time Machine snapshots. Do not delete any files.
```

**中文：**
```text
请帮我从 https://github.com/fanyu/edison-skills 安装 `dev-cache-cleaner` skill 到我的技能目录（~/.agents/skills/dev-cache-cleaner；如果存在 ~/.claude 目录也同步一份到 ~/.claude/skills/dev-cache-cleaner）。安装后跑一下自带单元测试验证可用，然后执行 `disk` 看看我当前的磁盘可用空间和 Time Machine 本地快照。不要删除任何文件。
```

### Option 2: Install Manually via Terminal

```bash
git clone https://github.com/fanyu/edison-skills.git
mkdir -p ~/.agents/skills
cp -R edison-skills/dev-cache-cleaner ~/.agents/skills/
# Optional: also install for Claude Code
# mkdir -p ~/.claude/skills && cp -R edison-skills/dev-cache-cleaner ~/.claude/skills/
```

---

## How to Use

### Way 1: Just Ask Your Agent (Recommended)

Once installed, trigger it with natural language — copy any prompt below:

```text
# 1. Read-only AI cache & memory audit (writes 0 files)
Use dev-cache-cleaner in --read-only mode to audit AI tool caches and logs on my Mac, sorted by size descending, and list all protected project configs and memories that are kept. Do not delete anything.
```

```text
# 2. Full-Mac safe cleanup
Use dev-cache-cleaner to check disk/snapshots and scan my Mac (Xcode, apps, AI caches, orphans). Show the top items and clean Safe items after I confirm.
```

```text
# 中文示例：只读排查 AI 缓存与日志
用 dev-cache-cleaner 的只读模式（--read-only）排查我电脑上的 AI 工具缓存与日志，按体积从大到小列出完整绝对路径，并标注哪些项目配置和 memory 被强制保留了。仅做扫描，不要删除任何文件。
```

### Way 2: Standalone CLI (No Agent Needed)

No installation or virtualenv required — Python 3.9+ stdlib only:

```bash
CLEANER="python3 ~/.agents/skills/dev-cache-cleaner/scripts/cleaner.py"

# 0. Check real free space, Trash, Docker/OrbStack VM disk, and Time Machine local snapshots
$CLEANER disk

# 1a. Strict zero-write AI investigation (0 bytes written; includes Protected AI Memory table)
$CLEANER scan --caches ai,ai-heavy --read-only

# 1b. Full developer Mac scan (saves JSON to ~/.cache/dev-cache-cleaner/scan-data.json)
$CLEANER scan --preset all --caches apple,apps,ai,ai-heavy --orphans --min-mb 50 --top 25

# 2. Prepare a content-signed batch (Safe items, or filter by category)
$CLEANER prepare --ids safe
$CLEANER prepare --ids safe --exclude-category xcode_derived_data
$CLEANER prepare --category t3_rotated_logs codex_tmp codex_cache

# 3. Preview (dry-run), then execute with the exact token printed above
$CLEANER execute --batch BATCH-XXXXXXXX --confirm "confirm BATCH-XXXXXXXX" --dry-run
$CLEANER execute --batch BATCH-XXXXXXXX --confirm "confirm BATCH-XXXXXXXX"

# Optional: permanently delete Safe-only items immediately (refuses Moderate/Review)
$CLEANER execute --batch BATCH-XXXXXXXX --confirm "confirm BATCH-XXXXXXXX" --permanent

# Print every supported cache group and target path
$CLEANER scan --list-caches
```

### CLI Flag Reference

| Command | Flag | Description |
|---|---|---|
| `disk` | *(none)* | Show free space (GB), Trash size, Docker/OrbStack VM disk, and Time Machine local snapshots |
| `scan` | `--preset all` | Scan `~/Developer` (`DEV_CACHE_CLEANER_ROOT`), `/private/tmp`, and global DerivedData |
| `scan` | `--caches <groups\|all>` | `apple`, `apps`, `ai`, `ai-heavy`, `node`, `python`, `rust`, `go`, `jvm`, `brew` |
| `scan` | `--orphans` | Detect unowned bundle-ID folders across 8 `~/Library` directories (`Review`) |
| `scan` | `--report-protected` | Print `Protected AI Memory & Configs (Kept)` table (auto-on for `ai`/`ai-heavy`) |
| `scan` | `--read-only` | Strict zero-write mode: skips `scan-data.json`, `app-owners.json`, and dylib compilation |
| `scan` | `--min-mb N` / `--top N` | Hide items `< N` MB / cap printed table rows to top `N` |
| `prepare` | `--ids safe \| ITEM-...` | Select all `Safe` items or explicit item IDs |
| `prepare` | `--category` / `--exclude-category` | Include or exclude specific categories when creating a batch |
| `execute` | `--dry-run` / `--permanent` | Test execute-time re-validation / permanently remove `Safe`-only items |

---

## Sample Output

<details open>
<summary><strong>Example: <code>python3 scripts/cleaner.py scan --caches ai,ai-heavy --read-only</code></strong></summary>

```markdown
## Scan Report for caches:ai, caches:ai-heavy

**Total Reclaimable Space**: 19.54 GB (48 items)

| ID | Path | Risk | Category | Size | Notes |
|---|---|---|---|---|---|
| ITEM-001 | `/Users/alice/Library/Application Support/Claude/vm_bundles` | **Review** | `claude_cowork_vm` | 11.69 GB | [ai-heavy] Claude Cowork VM image - Claude is running |
| ITEM-002 | `/Users/alice/.codex/thread_history_1.sqlite` | **Review** | `codex_thread_history` | 1.28 GB | [ai-heavy] Codex thread history DB - active (2026-12-07, keep while working) |
| ITEM-003 | `/Users/alice/.cache/codex-runtimes/codex-primary-runtime` | **Moderate** | `codex_primary_runtime` | 1.24 GB | [ai-heavy] Codex primary runtime |
| ITEM-004 | `/Users/alice/.claude/projects/-Users-alice-Developer-SampleApp` | **Review** | `claude_session_transcripts` | 1.08 GB | [ai-heavy] Claude session transcripts (memory/ protected) (4 file(s)) - active (2026-12-07, keep while working) |
| ITEM-005 | `/Users/alice/.t3/userdata/logs` | **Safe** | `t3_rotated_logs` | 130.53 MB | [ai] T3 Code rotated logs (active kept) (18 rotated) |
| ITEM-006 | `/Users/alice/.codex/.tmp` | **Safe** | `codex_tmp` | 88.04 MB | [ai] Codex temp |

## Protected AI Memory & Configs (Kept — Never Queued)

**Total Protected Space**: 225.02 MB

| Path | Size | Reason |
|---|---|---|
| `/Users/alice/.t3/userdata/statev2.sqlite` | 145.91 MB | T3 Code state database |
| `/Users/alice/.claude/plugins` | 43.46 MB | Claude plugins |
| `/Users/alice/.claude/skills` | 8.80 MB | Claude skills |
| `/Users/alice/.agents` | 7.05 MB | Shared agent skills & config |
| `/Users/alice/.codex/state_5.sqlite` | 6.71 MB | Codex state database |
| `/Users/alice/.claude/projects/-Users-alice-Developer-SampleApp/memory` | 368.00 KB | Claude Code project memory |

Read-only mode: no scan data written.
```

</details>

---

## Testing

```bash
python3 -m unittest discover -s tests -v
```

**65 tests** across `tests/test_cleaner.py` (unit tests) and `tests/test_invariants.py` (deterministic randomized property & formal invariant tests):
- `SHARED_CAS` & hard AI memory/config protection (including wildcard future SQLite schemas)
- Canonical `/tmp`/`/var` & ancestor symlink rejection
- Order-invariant 3-level `dedupe_nested` size conservation
- Batch SHA-256 tamper rejection across `path`, `risk`, `category`, and `handler`
- AppleScript `argv` injection resistance (single & batch Trash)
- Sparse file & cross-directory hard-link sizing accuracy
- Native C `scan_tree` ≡ Python walker equivalence & single-source-of-truth dynamic rules
- Live child-process `paths_open_mask`, scoped updater guard, recent `DeviceSupport` downgrade, and `--read-only` zero-write guarantee

---

## Requirements & Documentation

- **Requirements**: macOS (Apple Silicon or Intel), Python 3.9+, zero third-party packages. Optional Xcode Command Line Tools (`cc`) for the auto-compiled native C engine (automatic `du`/`ps`/`lsof` fallback without it). First Trash deletion prompts once for **Automation → Finder**; certain `~/Library` caches require **Full Disk Access**.
- **Docs**: [`SKILL.md`](SKILL.md) · [`references/rules.md`](references/rules.md) · [`references/protected-paths.md`](references/protected-paths.md) · [`references/manual-sources.md`](references/manual-sources.md) · [`docs/DESIGN.md`](docs/DESIGN.md) · [`CHANGELOG.md`](CHANGELOG.md) · [`SECURITY.md`](SECURITY.md)

## License

MIT — see [`LICENSE`](LICENSE).

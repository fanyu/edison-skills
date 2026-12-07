# edison-skills

> Production-grade, zero-dependency skills for AI coding agents (Claude Code, Codex, T3 Code, Cursor, and standalone CLI).

<p align="center">
  <a href="./dev-cache-cleaner/">
    <img src="./dev-cache-cleaner/assets/hero-banner.svg" alt="dev-cache-cleaner — Fast, Safe macOS Cleaner for Developers and AI Coding Agents" width="100%" />
  </a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/platform-macOS%20(Apple%20Silicon%20%2F%20Intel)-0f172a?style=flat-square&logo=apple&logoColor=white" alt="macOS" />
  <img src="https://img.shields.io/badge/python-3.9%2B%20(stdlib%20only)-1e3a5f?style=flat-square&logo=python&logoColor=38bdf8" alt="Python 3.9+" />
  <img src="https://img.shields.io/badge/dependencies-0-064e3b?style=flat-square" alt="Zero Dependencies" />
  <img src="https://img.shields.io/badge/tests-65%20passing-065f46?style=flat-square" alt="65 Tests Passing" />
  <img src="https://img.shields.io/badge/license-MIT-334155?style=flat-square" alt="MIT License" />
</p>

<p align="center">
  <a href="#install-in-10-seconds">Install</a> ·
  <a href="#how-to-use">How to Use</a> ·
  <a href="#why-dev-cache-cleaner">Comparison</a> ·
  <a href="#measured-performance-12-core-apple-silicon">Performance</a> ·
  <a href="#four-stage-safety-architecture">Safety</a>
</p>

---

## Featured Skills

| Skill | Focus | Speed | Safety | Tests |
|---|---|---|---|:---:|
| **[dev-cache-cleaner](./dev-cache-cleaner/)** | Reclaim GBs from Xcode, toolchains, desktop apps & AI coding agents (Claude, Codex, Cursor, Windsurf, T3, Oh My Pi, Ollama, LM Studio) | **1.4s** full-Mac cold scan (**15.8×** via auto-compiled C `getattrlistbulk` + `libproc`) | **SHA-256 signed batches**, Trash by default, hard-protects AI `memory/` & Xcode Shared CAS, `--read-only` zero-write mode | **65 / 65** |

---

## Install in 10 Seconds

### Option 1: Copy & Paste to Your AI Agent (Recommended)

Click the **Copy** icon on either prompt below and send it straight to **Claude Code, Codex, T3 Code, Cursor, or any coding agent**:

**English:**
```text
Please install the dev-cache-cleaner skill from https://github.com/fanyu/edison-skills (subdirectory `dev-cache-cleaner`) into my agent skills directory (~/.agents/skills/dev-cache-cleaner, and also ~/.claude/skills/dev-cache-cleaner if ~/.claude exists). Run its unit tests to verify the install, then run `disk` to show my current free space and Time Machine snapshots. Do not delete any files.
```

**中文：**
```text
请帮我从 https://github.com/fanyu/edison-skills 安装 `dev-cache-cleaner` skill 到我的技能目录（~/.agents/skills/dev-cache-cleaner；如果存在 ~/.claude 目录也同步一份到 ~/.claude/skills/dev-cache-cleaner）。安装后跑一下自带单元测试验证可用，然后执行 `disk` 看看我当前的磁盘可用空间和 Time Machine 本地快照。不要删除任何文件。
```

### Option 2: Manual Terminal Install

```bash
git clone https://github.com/fanyu/edison-skills.git
mkdir -p ~/.agents/skills
cp -R edison-skills/dev-cache-cleaner ~/.agents/skills/
# Optional: also install for Claude Code
# mkdir -p ~/.claude/skills && cp -R edison-skills/dev-cache-cleaner ~/.claude/skills/
```

---

## How to Use

### Way 1: Talk to Your AI Agent

Once installed, just ask your agent in natural language (copy any prompt below):

```text
# Read-only AI cache & memory audit (writes 0 bytes)
Use dev-cache-cleaner in --read-only mode to audit AI tool caches and logs on my Mac, sorted by size descending, and list all protected project configs and memories that are kept. Do not delete anything.
```

```text
# Full-Mac scan & safe cleanup
Use dev-cache-cleaner to check disk/snapshots and scan my Mac (Xcode, apps, AI caches, orphans). Show the top items and clean Safe items after I confirm.
```

```text
# 中文示例：只读排查 AI 缓存与日志
用 dev-cache-cleaner 的只读模式（--read-only）排查我电脑上的 AI 工具缓存与日志，按体积从大到小列出完整绝对路径，并标注哪些项目配置和 memory 被强制保留了。仅做扫描，不要删除任何文件。
```

### Way 2: Standalone CLI (Zero Dependencies)

```bash
CLEANER="python3 ~/.agents/skills/dev-cache-cleaner/scripts/cleaner.py"

# 0. Check real free space, Trash, Docker/OrbStack VM disk, and Time Machine local snapshots
$CLEANER disk

# 1a. Strict zero-write AI audit (0 bytes written; includes Protected AI Memory & Configs table)
$CLEANER scan --caches ai,ai-heavy --read-only

# 1b. Full developer Mac scan
$CLEANER scan --preset all --caches apple,apps,ai,ai-heavy --orphans --min-mb 50 --top 25

# 2. Prepare a SHA-256 signed batch (all Safe items, or filter by category)
$CLEANER prepare --ids safe
$CLEANER prepare --ids safe --exclude-category xcode_derived_data

# 3. Dry-run first, then execute with the exact confirmation token printed above
$CLEANER execute --batch BATCH-XXXXXXXX --confirm "confirm BATCH-XXXXXXXX" --dry-run
$CLEANER execute --batch BATCH-XXXXXXXX --confirm "confirm BATCH-XXXXXXXX"
# Optional: permanently delete Safe-only items immediately (refuses Moderate/Review)
$CLEANER execute --batch BATCH-XXXXXXXX --confirm "confirm BATCH-XXXXXXXX" --permanent
```

---

## Why `dev-cache-cleaner`?

| Capability | `dev-cache-cleaner` | Generic macOS Cleaners | Manual `rm -rf` |
|---|:---:|:---:|:---:|
| AI agent caches, rotated logs & old CLI versions | ✅ | ❌ | Manual |
| **Hard-protects & explicitly reports AI `memory/` & configs** | ✅ | ❌ | ❌ |
| Xcode `.worktree/DerivedData/<slot>` & Shared CAS protection | ✅ | ❌ | ❌ |
| Recent `iOS DeviceSupport` (`<= 30d`) & mid-flight updater guards | ✅ | ❌ | ❌ |
| `git check-ignore` evidence + SHA-256 signed confirmation | ✅ | ❌ | ❌ |
| Strict zero-write `--read-only` audit mode | ✅ | ❌ | ✅ |
| Full-Mac cold scan (~100 GB / ~64k dirs) | **~1.4 s** | 15–60 s | 20–90 s |

---

## Measured Performance (12-Core Apple Silicon)

<p align="center">
  <img src="./dev-cache-cleaner/assets/benchmark-chart.svg" alt="dev-cache-cleaner benchmark chart" width="100%" />
</p>

## Four-Stage Safety Architecture

<p align="center">
  <img src="./dev-cache-cleaner/assets/safety-pipeline.svg" alt="Four-stage safety pipeline" width="100%" />
</p>

---

See [`dev-cache-cleaner/README.md`](./dev-cache-cleaner/README.md) for the complete coverage table, CLI flag reference, sample output, and architecture notes.

## License

Individual skills declare their own licenses. `dev-cache-cleaner` is released under the [MIT License](./dev-cache-cleaner/LICENSE).

# edison-skills

> Production-grade, zero-dependency skills for AI coding agents (Claude Code, Codex, T3 Code, and standalone CLI).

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

---

## Featured Skills

| Skill | Focus | Speed | Safety | Tests |
|---|---|---|---|:---:|
| **[dev-cache-cleaner](./dev-cache-cleaner/)** | Reclaim GBs from Xcode, toolchains, desktop apps & AI coding agents (Claude, Codex, Cursor, Windsurf, T3, Oh My Pi, Ollama, LM Studio) | **1.4s** full-Mac cold scan (**15.8×** via auto-compiled C `getattrlistbulk` + `libproc`) | **SHA-256 signed batches**, Trash by default, hard-protects AI `memory/` & Xcode Shared CAS, `--read-only` zero-write mode | **65 / 65** |

---

## Why `dev-cache-cleaner`?

| Capability | `dev-cache-cleaner` | Generic macOS Cleaners | Manual `rm -rf` |
|---|:---:|:---:|:---:|
| AI agent caches, rotated logs & old CLI versions | ✅ | ❌ | Manual |
| **Hard-protects & explicitly reports AI `memory/` & configs** | ✅ | ❌ | ❌ |
| Xcode `.worktree/DerivedData/<slot>` & Shared CAS protection | ✅ | ❌ | ❌ |
| Recent `iOS DeviceSupport` (`<= 30d`) & mid-flight updater guards | ✅ | ❌ | ❌ |
| `git check-ignore` evidence + SHA-256 signed confirmation | ✅ | ❌ | ❌ |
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

## Quick Install & Try

```bash
git clone https://github.com/fanyu/edison-skills.git
cp -R edison-skills/dev-cache-cleaner ~/.agents/skills/
# or for Claude Code:
cp -R edison-skills/dev-cache-cleaner ~/.claude/skills/

# Zero-write read-only AI audit (includes Protected AI Memory & Configs table):
python3 ~/.agents/skills/dev-cache-cleaner/scripts/cleaner.py scan --caches ai,ai-heavy --read-only
```

See [`dev-cache-cleaner/README.md`](./dev-cache-cleaner/README.md) for the full feature matrix, CLI flags, sample output, and architecture notes.

## License

Individual skills declare their own licenses. `dev-cache-cleaner` is released under the [MIT License](./dev-cache-cleaner/LICENSE).

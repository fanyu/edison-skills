---
name: dev-cache-cleaner
description: Audit, scan, and safely clean caches and build outputs left by AI coding agents (Claude Code, Codex, ASC) and dev toolchains (Xcode, SPM, CocoaPods, npm, pip, cargo, Gradle). Use when asked to scan or clean agent cache, /private/tmp, build/.build, DerivedData, .worktree artifacts, simulator/device support caches, or to recover disk space.
---

# Dev Cache Cleaner Skill

Reclaim disk space from build and agent caches, without ever deleting source.

Always follow **Scan -> Prepare -> Confirm -> Execute**. Deleting without a scan and an explicit
user confirmation token is STRICTLY PROHIBITED.

## Workflow

### 1. Read-only scan

Projects + global Xcode DerivedData + stale `/private/tmp`:

```bash
python3 "$SKILL_DIR/scripts/cleaner.py" scan --preset all
```

A single project, or explicit roots:

```bash
python3 "$SKILL_DIR/scripts/cleaner.py" scan --path ~/Developer/MyApp
```

Machine-wide toolchain caches are **opt-in** per ecosystem (`apple`, `node`, `python`, `rust`,
`go`, `jvm`, `brew`, or `all`) — this is usually where the multi-GB wins are:

```bash
python3 "$SKILL_DIR/scripts/cleaner.py" scan --preset all --caches apple
python3 "$SKILL_DIR/scripts/cleaner.py" scan --list-caches   # what each group covers
```

Items are sorted largest first. Show the user the total and the top items — not all 60 rows.
If the scan warns that `xcodebuild`/`xctest` is running, stop and wait; cleaning mid-build
corrupts it (`execute` refuses outright). If Xcode or the Simulator is open, `execute` still runs
but skips items under `~/Library/Developer/Xcode|CoreSimulator|XCTestDevices`, since those apps
own that state — quit them and re-run to include those items.

Default scan root for `--preset all` is `~/Developer`; override with `DEV_CACHE_CLEANER_ROOT`.

### 2. Prepare a batch

Ask which items to clean, or take every `Safe` one. **`--ids safe` never picks up a `Review`
item** — those are the ones you have to put in front of the user by name and ask about:

```bash
python3 "$SKILL_DIR/scripts/cleaner.py" prepare --scan-data scan-data.json --ids safe
python3 "$SKILL_DIR/scripts/cleaner.py" prepare --scan-data scan-data.json --ids ITEM-001 ITEM-002
```

### 3. Ask for confirmation

> "Please confirm batch execution by replying with: `确认 BATCH-A1B2C3D4`" (or `confirm BATCH-A1B2C3D4`)

### 4. Execute

```bash
python3 "$SKILL_DIR/scripts/cleaner.py" execute --batch BATCH-A1B2C3D4 --confirm "确认 BATCH-A1B2C3D4"
```

Every item's status is printed; a `failed` item (usually a missing Finder automation permission)
keeps the batch file so it can be retried, and the command exits non-zero.

Items go to the macOS Trash and can be restored. **Trash does not free the disk until it is
emptied** — say so after a multi-GB clean, and offer `--permanent` (`rm -rf`, `Safe` items only)
when the user is actually short on space.

## What gets found

| Where | What |
| :--- | :--- |
| Any scanned project root | `.build`, `build`, `DerivedData`, `*DerivedData*`, `*-derived`, `TestResults`, `*.xcresult`, `*.ipa`, `out`, `dist`, `.next`, `target`, `.asc/artifacts\|runs\|release`, `.sc` |
| `.worktree/`, `.worktrees/` | walked into — artifacts inside are queued, the git worktree checkouts themselves never are |
| `/private/tmp` | (a) build artifacts at any depth, **age ignored**, `Safe`; (b) other top-level entries idle > 7 days (`--tmp-days N`) as `Review` — age alone is not evidence they are disposable. `cc-socks` and dotfiles are never queued; idle `claude-*`/`codex-*`/`cursor-*` scratch appears only as `Review` |
| `--caches <group>` | machine-wide caches: Xcode DeviceSupport/Previews/Archives, CoreSimulator caches, XCTestDevices, SPM, CocoaPods, Carthage, npm/yarn/pnpm, pip/uv, cargo, Go, Gradle/Maven, Homebrew |
| `Review` (never auto-selected) | generically-named `build`/`out`/`dist`/`target` that git does not confirm is ignored, unknown `/private/tmp` entries, idle agent scratch dirs |
| Moderate (never auto-selected) | `Pods`, `node_modules`, `.venv`, `vendor`, `SourcePackages`, Xcode `Archives`, pnpm store, Gradle/Maven/Go module caches |

Risk tiers, every rule, and every cache target: `references/rules.md`.
Paths that can never be queued: `references/protected-paths.md`.

## Judgement calls to make for the user

- **`Review` items** — the tool deliberately refuses to decide. Show the item, its reason, and let
  the user answer. Never quietly promote one into a batch.

- **`SourcePackages` / `Pods` / `node_modules`** — cheap in space, expensive in re-download. Only
  queue them when the user is genuinely out of disk.
- **Xcode `Archives`** — holds the dSYMs for builds already shipped. Deleting them loses crash
  symbolication for those releases. Never include without saying this out loud.
- **`pnpm store`** — existing `node_modules` hard-link into it; removing it breaks installed trees.
- **Global Xcode DerivedData while Xcode is open** — it is recreated and re-indexed immediately;
  usually not worth the churn.

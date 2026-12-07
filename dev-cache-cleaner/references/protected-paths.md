# Protected Paths & Whitelist Rules

The following paths and patterns MUST NEVER be queued or moved to Trash under any circumstances:

## System & Root Directories
- `/`
- `/System`, `/Library`, `/usr`, `/bin`, `/sbin`, `/etc`, `/opt`
- `/var`, `/tmp`, `/private`, `/private/var`, `/private/tmp`, `/private/etc`
- `/Applications`, `/Volumes`, `/Users`
- `$HOME` (`~`)
- `$HOME/Desktop`, `$HOME/Documents`, `$HOME/Downloads`, `$HOME/Library`
- `$HOME/Movies`, `$HOME/Music`, `$HOME/Pictures`, `$HOME/Public`

On macOS `/tmp`, `/var` and `/etc` are symlinks into `/private`. Every candidate is `resolve()`d
and checked against both spellings, so neither form can slip past the check.

**Descendants are protected too.** For every entry above except `/`, `/Users`, `/Volumes`,
`/Applications` and `$HOME` — which merely contain ordinary working space — the whole subtree is
off-limits, so an explicit `--path` into one of them returns nothing. The only sanctioned
exceptions are the `--caches` targets, the contents of `/private/tmp`, the user's `$TMPDIR`, and
a bundle-ID-named folder directly under an `--orphans` root (not its contents, never `com.apple.*`).

## Repository Core Metadata
- `.git` (Directory and all subpaths)
- `.gitmodules`
- `.gitignore`

## Never-queued state (holds real data, not caches)
- `~/Library/Developer/CoreSimulator/Devices` - installed apps and their data
- Any `.worktree/<task>` / `.worktrees/<task>` git checkout (use `git worktree remove`)
- Docker storage - reclaim it with `docker system prune`, not by deleting files
- App data that is not a cache: `Local Storage`, `IndexedDB`, `Cookies`, message databases
- Simulator runtimes - `xcrun simctl runtime delete`, see `manual-sources.md`

## Essential Project Definition Files & AI Memory / Config (Hard-Protected)
- `CMakeLists.txt`, `Makefile`, `.asc/workflow.json`
- Project-level `.claude/`, `.codex/`, `.codex/environments/environment.toml`, `CLAUDE.md`, `AGENTS.md`, `MEMORY.md` (entire subtrees protected unless explicitly sanctioned as a cache target)
- Global AI memory, auth & active state (hard-protected even against cache target globs):
  - `~/.claude/projects/*/memory` (and descendants), `~/.claude/{CLAUDE.md,settings.json,skills,agents,hooks,plugins,profiles}`, `~/.claude.json`
  - `~/.codex/{config.toml,AGENTS.md,auth.json,memories,memories*.sqlite*,memories_v2,memories_v2*.sqlite*,skills,agents,rules,state_*.sqlite*}`
  - `~/.t3/userdata/{state*.sqlite*,settings.json,client-settings.json,keybindings.json,secrets}`
  - `~/.agents`, `~/.omp/agent/memories`
- Global shared compilation cache: `~/Library/Developer/Xcode/DerivedData/CompilationCache.noindex` (and descendants)

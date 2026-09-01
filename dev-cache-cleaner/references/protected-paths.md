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
exceptions are the `--caches` targets, the contents of `/private/tmp`, and the user's `$TMPDIR`.

## Repository Core Metadata
- `.git` (Directory and all subpaths)
- `.gitmodules`
- `.gitignore`

## Never-queued state (holds real data, not caches)
- `~/Library/Developer/CoreSimulator/Devices` - installed apps and their data
- Any `.worktree/<task>` / `.worktrees/<task>` git checkout (use `git worktree remove`)
- Docker storage - reclaim it with `docker system prune`, not by deleting files

## Essential Project Definition Files
- `CMakeLists.txt`
- `Makefile`
- `.asc/workflow.json`
- `.codex/` and `.codex/environments/environment.toml`

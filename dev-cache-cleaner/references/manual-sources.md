# Space the engine reports but does not delete

These need a tool other than file deletion, or the user's own judgement. Measure, explain, and
run the command only on the user's yes.

## Why the numbers disagree

- **GB vs GiB.** System Settings and apps count 10^9 bytes; `du -h` prints GiB (2^30). 500 GB is
  465 GiB.
- **`~/Library/Developer/CoreDevice/DeviceFS`** is a virtual mount of paired devices. `du` counts
  tens of GB that are not on this disk. Exclude it (`du -x`) or skip it.
- **APFS clones** (copied simulators, DerivedData copies) share blocks, and `du` counts each
  copy in full. Free space is the only reliable total.
- **`Library/Containers/*/Data/{Pictures,Music,Downloads,…}`** are symlinks to the real
  folders; don't count them twice. Size big trees one subfolder at a time: `du` on all of `~`
  can run for minutes.
- **Sparse files** (the compilation cache) look huge in Finder and `ls`; `du` is right.
- **An app's own storage page** (WeChat, Telegram) counts its message database and media.
  Clean those in the app (WeChat: Settings > General > Storage; Telegram: Settings > Data and
  Storage), not by deleting files under its container.

## "System Data" in System Settings

Mostly Time Machine local snapshots, simulator runtimes, VM swap and caches.

- Local snapshots: `tmutil listlocalsnapshots /` and `tmutil deletelocalsnapshots <date>`.
- Simulator runtimes are disk images under `/System/Library/AssetsV2` (cryptexes), managed by
  simctl: `xcrun simctl runtime list`, then `xcrun simctl runtime delete <id>` for unused ones.
  Simulators on a deleted runtime: `xcrun simctl delete unavailable`.
- Simulator devices themselves (`CoreSimulator/Devices`) hold installed apps and data. Delete a
  device only with `xcrun simctl delete <udid>`, never a project's standing Simulator.

## Toolchains

- Rust: old toolchains with `rustup toolchain list` / `rustup toolchain uninstall <name>`.
- Docker: `docker system df`, then `docker system prune` (ask; it removes stopped containers).
- Homebrew: `brew cleanup --prune=all`.

## Git repositories

Agents leave refs outside branches (`refs/t3/*`, `refs/codex/*`, `refs/agent-backup/*`) that
keep old objects alive.

```bash
git -C <repo> for-each-ref --format='%(refname) %(committerdate:short)' refs/t3 refs/codex
git -C <repo> update-ref -d <ref>          # per ref, after the user agrees
git -C <repo> reflog expire --expire-unreachable=now --all && git -C <repo> gc --prune=now
```

A ref can hold the only copy of unmerged work: list them with dates and ask first. Never touch
branches, tags or stashes this way.

## Agent and tool state

- `~/.claude/jobs/<id>/tmp`, `~/.codex/worktrees`, `~/.codex` caches: check the session or
  worktree is finished before deleting; `git worktree remove` for worktrees.
- Agents that build into `/tmp` instead of `<repo>/.worktree/DerivedData` leave orphaned build
  trees behind; the scan finds those directories by content. Point it out so the habit is fixed.

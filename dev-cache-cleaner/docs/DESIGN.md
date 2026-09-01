# Design notes

Why the tool is shaped the way it is. Useful if you want to add a rule or a cache target.

## Scan -> prepare -> confirm -> execute

Deletion is separated from discovery by a batch file and a confirmation token so that an *agent*
driving this tool cannot go from "user asked about disk space" to "40 GB deleted" in one step.
The token is `确认 <BATCH-ID>` or `confirm <BATCH-ID>`. The batch id is the first bytes of a
SHA-256 digest over the canonical item list (each path, its risk, its handler) plus the creation
time, and that digest is recomputed from the batch file at execute time. So the token is a
signature over *contents*, not just a nonce: editing the batch file to add a path the user never
saw changes the digest, and execution refuses. Without this the earlier design claim — "one
confirmation cannot approve a changed batch" — was simply false, since the JSON on disk is
writable by anything running as the user.

## Risk tiers, not a single "safe to delete" flag

`Safe` means a rebuild regenerates it. `Review` means the tool has a candidate but no evidence,
and refuses to guess on the user's behalf — it is what a name-based scanner owes you when the name
is ambiguous. `Moderate` means you get it back, but you pay a download,
and in some cases (pnpm store, Xcode Archives) losing it has a consequence no rebuild restores.
Keeping these apart is what lets an agent auto-select `--ids safe` without a judgement call, while
everything else stays a conversation.

## Trash by default

`osascript`/Finder `delete` is used rather than `rm -rf`, so a mistake is recoverable. The cost is
that space is not freed until the Trash is emptied — the CLI reports what it freed, and the skill
is told to say this out loud after a large clean. `--permanent` exists for when the user is
actually out of disk, and refuses anything not `Safe`.

## Why names, and why globs

Build output is identified by directory name, not by content sniffing: it is fast, predictable and
easy to audit. Globs were added after per-task DerivedData directories named by agents
(`fan-104-tests-derived`, `CodexDerivedData-mac`) slipped through exact-name matching for months,
leaving tens of GB behind while the tool cheerfully reported it had cleaned the project.

Two-segment patterns (`.asc/artifacts`) exist so a generic name can be qualified by its parent
without matching that name everywhere.

The limit of name matching is `build`, `out`, `dist` and `target`: those are build output in most
repos and checked-in source in some. Claiming "never deletes source" while matching them by name
is not defensible, so they are `Review` unless `git check-ignore` says the repo itself considers
the path disposable — the project's own configuration is the only evidence available that is
cheap, local, and not a guess.

The same reasoning applies to `/private/tmp`: an old mtime says nothing about whether an entry
matters, and a `claude-*` prefix says nothing about whether that session is live. Recognized build
artifacts there are `Safe` at any age; everything else is `Review`.

## Worktrees are containers, not artifacts

`.worktree/` looked like agent scratch space, and treating it as deletable would have destroyed
live checkouts. It is walked into instead, and only the build output inside is queued. Removing a
worktree is `git worktree remove`; this tool refuses to guess about unmerged branches.

## Protected paths are compared canonically

`/tmp`, `/var` and `/etc` are symlinks into `/private` on macOS, so `Path("/tmp") != Path("/private/tmp")`
while both name the same directory. The protected set is stored in both spellings and every
candidate is `resolve()`d before comparison; comparing raw strings left the entire real `/tmp`
and `/var` unprotected.

A protected root also protects everything under it, which is the difference between "we never
delete `/private/var`" and "we never delete anything in `/private/var`" — only the second is worth
anything, since nobody deletes the root by name. The exceptions are enumerated rather than
inferred: the `CACHE_TARGETS` entries, `/private/tmp/*`, and `$TMPDIR/*`. `$HOME`, `/Users`,
`/Volumes` and `/Applications` are deliberately self-only; making them containment roots would
protect `~/Developer` and leave the tool with nothing to do.

## Deletion never builds a script string

The Trash handler passes the path as an `osascript` argv element (`on run argv`) rather than
interpolating it into the AppleScript source. A directory named with a quote character would
otherwise close the string literal and let the rest of the name execute as AppleScript.

## Sizes are allocated blocks

Summing `st_size` over a DerivedData tree over-reports by ~3x on APFS because of cloned files. The
scanner uses `st_blocks * 512` so the reported number matches `du` and the space the user actually
gets back.

## Refusing to run mid-build

`pgrep` for the compilers and test runners gates execution outright: deleting DerivedData under a
running build produces failures that look like compiler bugs.

GUI Xcode and the Simulator are a weaker signal — they are open on a developer machine most of the
day, and aborting on them would make the tool unusable. They are handled per item instead: while
they run, items under `~/Library/Developer/Xcode|CoreSimulator|XCTestDevices` are skipped and
reported, and everything else proceeds.

## Re-validation at execute time

The tree can change between scan and execute. Before each deletion the item is re-checked: still
present, not protected, not a symlink, still matching a cleanup rule. Anything that changed is
skipped and reported rather than deleted.

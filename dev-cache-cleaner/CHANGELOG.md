# Changelog

## Unreleased

### Security

- Protected paths are compared canonically. `/tmp`, `/var`, `/private/tmp` and `/private/var`
  previously reported as unprotected because they are symlinks into `/private`.
- Trash deletion passes the path as an `osascript` argument instead of interpolating it into the
  AppleScript source, so a filename containing a quote can no longer execute as script.
- Finder Trash deletion now coerces the POSIX path argument to an alias, fixing failures when
  moving scan results to the Trash.
- Protected roots now protect their whole subtree. `/private/var/db`, `~/Library/Safari` and the
  like previously reported as unprotected, so an explicit `--path` into a protected root could
  walk in and queue name-matched directories. Sanctioned exceptions are enumerated: the
  `--caches` targets, `/private/tmp`, and the user's `$TMPDIR`.
- The batch id is now a digest of the batch contents and is re-verified at execution, so a batch
  file edited after confirmation is refused.

### Changed

- New `Review` risk tier, never selected by `--ids safe`: generically-named `build`/`out`/`dist`/
  `target` that `git check-ignore` does not vouch for, unrecognized `/private/tmp` entries
  (previously `Safe` on mtime alone), and idle agent scratch directories.
- `--permanent` unlinks file candidates such as `*.ipa` instead of calling `rmtree` on them.
- Execution guard covers more compilers, and skips Xcode/CoreSimulator-owned items while GUI Xcode
  or the Simulator is running rather than aborting the whole run.

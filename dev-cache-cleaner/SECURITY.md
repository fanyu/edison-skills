# Security Policy

## Reporting a vulnerability

Please open a **private** security advisory on this repository's GitHub Security tab rather than a
public issue. Include the version (commit SHA), the exact command line, and what was deleted or
could have been deleted. Expect an initial response within 7 days.

## Threat model

This tool deletes files. The interesting failures are all "deletes something it should not", and
it is assumed to be driven by an **AI agent** on behalf of a user, which is the reason for the
scan/prepare/confirm/execute split.

In scope:

- A path that should be protected being queued for deletion — in particular system paths reachable
  through their alternate macOS spelling (`/tmp` vs `/private/tmp`).
- A filename that changes the meaning of the AppleScript used for Trash deletion. Paths are passed
  as `osascript` arguments, never interpolated into the script source.
- A prepared batch being modified between confirmation and execution. The batch id is a digest of
  the item list and is re-verified at execute time.
- Source, git metadata, or live git worktrees being classified as build output.

Out of scope:

- An attacker who already runs code as the user. They can delete files directly; nothing here
  raises that bar.
- Data loss from deleting something you told it to delete (`Moderate` and `Review` items are
  presented with their consequence — they are your call).
- Recovery of items that were trashed and then had the Trash emptied.

## Safe defaults you should not remove downstream

Deletion goes to the Trash unless `--permanent` is passed, `--permanent` refuses anything not
`Safe`, and `--ids safe` never selects a `Review` item. If you fork this, keep those.

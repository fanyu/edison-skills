#!/usr/bin/env python3
"""Dev Cache Cleaner - scan, confirm, then reclaim disk space from build and agent caches.

Workflow: scan (read-only) -> prepare (batch) -> execute (needs the exact confirmation token).
Deletion goes to the macOS Trash by default; --permanent is opt-in and Safe-only.
"""
import os
import sys
import json
import argparse
import hashlib
import shutil
import subprocess
import tempfile
import time
from fnmatch import fnmatch
from pathlib import Path

HOME = Path.home()
DEV_ROOT = Path(os.environ.get("DEV_CACHE_CLEANER_ROOT", HOME / "Developer"))
TMP_ROOT = Path("/private/tmp")
GLOBAL_DERIVED = HOME / "Library/Developer/Xcode/DerivedData"
XCTEST_DEVICES = HOME / "Library/Developer/XCTestDevices"
STATE_DIR = Path(os.environ.get("XDG_CACHE_HOME", HOME / ".cache")) / "dev-cache-cleaner"

# /private/tmp entries that belong to live agent sessions - never queue these
# Sockets and dotfiles of live tooling: never queued at all, at any age.
TMP_KEEP = {"cc-socks", ".*", "com.apple.*"}
# Agent session scratch: skipped while fresh, surfaced as Review (never Safe) once idle, because a
# name prefix cannot prove a session is dead - only that it looks like one.
TMP_AGENT_PREFIXES = {"claude-*", "codex-*", "cursor-*"}
TMP_STALE_DAYS = 7

# Directories that are off-limits themselves, but whose children are ordinary working space:
# ~/Developer lives under $HOME, and every scan root lives under /Users.
_PROTECTED_SELF = {"/", "/Users", "/Volumes", "/Applications", str(HOME)}
# Directories where the whole subtree is off-limits. Nothing in here is ours to delete except the
# specific targets listed in CACHE_TARGETS and the artifacts the /private/tmp scanner recognises.
_PROTECTED_TREE = {
    "/System", "/Library", "/usr", "/bin", "/sbin", "/etc", "/opt",
    "/var", "/tmp", "/private", "/private/var", "/private/tmp", "/private/etc",
    str(HOME / "Desktop"), str(HOME / "Documents"), str(HOME / "Downloads"),
    str(HOME / "Library"), str(HOME / "Movies"), str(HOME / "Music"),
    str(HOME / "Pictures"), str(HOME / "Public"),
}
_PROTECTED_LITERAL = _PROTECTED_SELF | _PROTECTED_TREE
def _resolve(p) -> Path:
    try:
        return Path(p).resolve()
    except Exception:
        return Path(p)
# macOS has two names for the same directory (/tmp -> /private/tmp, /var -> /private/var).
# Both sides must be canonicalised or the guard is trivially bypassed by using the other spelling.
PROTECTED_EXACT = {_resolve(p) for p in _PROTECTED_LITERAL} | {Path(p) for p in _PROTECTED_LITERAL}
PROTECTED_TREES = {_resolve(p) for p in _PROTECTED_TREE} | {Path(p) for p in _PROTECTED_TREE}

PROTECTED_NAMES = {".git", ".gitignore", ".gitmodules", "Podfile", "Podfile.lock",
                   "package.json", "CMakeLists.txt", "Makefile", "environment.toml",
                   "environments", ".codex"}

# --- in-project rules: matched by shell glob against the directory (or file) name -----------
RULES = [
    {"key": "agent_asc_artifacts", "patterns": [".asc/artifacts", ".asc/runs", ".asc/release"], "risk": "Safe", "desc": "ASC agent outputs & build artifacts"},
    {"key": "agent_debug_logs", "patterns": [".sc"], "risk": "Safe", "desc": "Superconductor debug logs"},
    {"key": "build_compiler_output", "patterns": [".build", "build", "DerivedData", "*DerivedData*", "*-derived", "*-Derived", "fastlane_build", "out", "dist", ".next", "target"], "risk": "Safe", "desc": "Compiler & DerivedData outputs (hidden & non-hidden)"},
    {"key": "xcode_test_results", "patterns": ["TestResults", "*.xcresult"], "risk": "Safe", "desc": "Xcode test result bundles"},
    {"key": "build_packages", "patterns": ["*.ipa", "*.xcarchive"], "risk": "Safe", "desc": "Built app packages (rebuildable; archives you shipped live in Xcode Organizer)"},
    {"key": "pkg_dependencies", "patterns": ["Pods", "node_modules", ".venv", "vendor"], "risk": "Moderate", "desc": "Downloaded package dependencies"},
    {"key": "spm_checkouts", "patterns": ["SourcePackages"], "risk": "Moderate", "desc": "Shared SPM checkouts (re-resolved on next build)"},
]
# NOTE: `.worktree/` and `.worktrees/` are deliberately NOT rules - they hold live git
# worktrees. The scanner walks into them and matches only the build artifacts inside.
# Removing a worktree checkout is `git worktree remove`, out of scope for this tool.

FILE_PATTERNS = {"*.ipa"}   # rules that may match files, not just directories

# Generic names that are build output in most projects but legitimately hold checked-in source or
# assets in others. A name alone is not evidence, so these are only Safe when the repository
# itself declares them disposable (git-ignored); otherwise they are Review and a human must look.
AMBIGUOUS_NAMES = {"build", "out", "dist", "target"}

# Risk tiers. Only Safe is ever auto-selected (`prepare --ids safe`).
SAFE, MODERATE, REVIEW = "Safe", "Moderate", "Review"


def git_ignored(path: Path):
    """True/False when `path` is inside a git repo, None when it is not."""
    parent = str(path.parent)
    inside = subprocess.run(["git", "-C", parent, "rev-parse", "--is-inside-work-tree"],
                            capture_output=True, text=True)
    if inside.returncode != 0:
        return None
    return subprocess.run(["git", "-C", parent, "check-ignore", "-q", str(path)],
                          capture_output=True).returncode == 0

# --- machine-wide caches, opt in per group with --caches ------------------------------------
# `path` is globbed; every match becomes one item.
CACHE_TARGETS = [
    # Apple / Xcode
    {"group": "apple", "key": "xcode_derived_data", "path": "~/Library/Developer/Xcode/DerivedData", "risk": "Safe", "desc": "Global Xcode DerivedData"},
    {"group": "apple", "key": "xcode_device_support", "path": "~/Library/Developer/Xcode/*DeviceSupport/*", "risk": "Safe", "desc": "Per-OS device symbols; re-downloaded when you next attach that device"},
    {"group": "apple", "key": "xcode_previews", "path": "~/Library/Developer/Xcode/UserData/Previews", "risk": "Safe", "desc": "SwiftUI preview caches"},
    {"group": "apple", "key": "xcode_caches", "path": "~/Library/Caches/com.apple.dt.Xcode", "risk": "Safe", "desc": "Xcode application caches"},
    {"group": "apple", "key": "coresimulator_caches", "path": "~/Library/Developer/CoreSimulator/Caches", "risk": "Safe", "desc": "Simulator runtime caches (NOT the simulators themselves)"},
    {"group": "apple", "key": "xctest_devices", "path": "~/Library/Developer/XCTestDevices", "risk": "Safe", "desc": "Throwaway simulators created by `xcodebuild test`", "handler": "simctl", "threshold_bytes": 20 * 1024 ** 3},
    {"group": "apple", "key": "swiftpm_cache", "path": "~/Library/Caches/org.swift.swiftpm", "risk": "Safe", "desc": "SPM download cache; re-fetched on next resolve"},
    {"group": "apple", "key": "cocoapods_cache", "path": "~/Library/Caches/CocoaPods", "risk": "Safe", "desc": "CocoaPods spec/pod cache"},
    {"group": "apple", "key": "carthage_cache", "path": "~/Library/Caches/org.carthage.CarthageKit", "risk": "Safe", "desc": "Carthage build cache"},
    {"group": "apple", "key": "xcode_archives", "path": "~/Library/Developer/Xcode/Archives", "risk": "Moderate", "desc": "Shipped archives + dSYMs - deleting these loses crash symbolication for released builds"},
    # Node
    {"group": "node", "key": "npm_cache", "path": "~/.npm/_cacache", "risk": "Safe", "desc": "npm download cache"},
    {"group": "node", "key": "yarn_cache", "path": "~/Library/Caches/Yarn", "risk": "Safe", "desc": "Yarn download cache"},
    {"group": "node", "key": "pnpm_store", "path": "~/Library/pnpm/store", "risk": "Moderate", "desc": "pnpm content-addressed store - existing node_modules hard-link into it and break if it goes"},
    # Python
    {"group": "python", "key": "pip_cache", "path": "~/Library/Caches/pip", "risk": "Safe", "desc": "pip wheel/download cache"},
    {"group": "python", "key": "uv_cache", "path": "~/.cache/uv", "risk": "Safe", "desc": "uv package cache"},
    # Rust / Go / JVM
    {"group": "rust", "key": "cargo_registry_cache", "path": "~/.cargo/registry/cache", "risk": "Safe", "desc": "Cargo crate download cache"},
    {"group": "go", "key": "go_build_cache", "path": "~/Library/Caches/go-build", "risk": "Safe", "desc": "Go build cache"},
    {"group": "go", "key": "go_mod_cache", "path": "~/go/pkg/mod", "risk": "Moderate", "desc": "Go module cache; re-downloaded on next build"},
    {"group": "jvm", "key": "gradle_caches", "path": "~/.gradle/caches", "risk": "Moderate", "desc": "Gradle caches; large re-download"},
    {"group": "jvm", "key": "maven_repository", "path": "~/.m2/repository", "risk": "Moderate", "desc": "Maven local repository; large re-download"},
    # Homebrew
    {"group": "brew", "key": "homebrew_cache", "path": "~/Library/Caches/Homebrew", "risk": "Safe", "desc": "Homebrew download cache"},
]
CACHE_GROUPS = sorted({t["group"] for t in CACHE_TARGETS})
# Deliberately out of scope: ~/Library/Developer/CoreSimulator/Devices (holds installed apps and
# their data), and Docker (needs `docker system prune`, not file deletion).


# The only paths inside a protected tree this tool may ever touch: the machine-wide cache targets
# it knows by name, and whatever the /private/tmp scanner finds under a top-level temp entry.
# `tempfile.gettempdir()` is the user's own per-user temp dir (`$TMPDIR`, normally
# /var/folders/<x>/<y>/T) - scratch space like /private/tmp, even though it sits inside /private/var.
SANCTIONED_PATTERNS = [Path(os.path.expanduser(t["path"])).parts for t in CACHE_TARGETS] + \
                      [(TMP_ROOT / "*").parts, (Path("/tmp") / "*").parts,
                       (_resolve(tempfile.gettempdir()) / "*").parts]


def _sanctioned(resolved: Path) -> bool:
    """True when `resolved` is one of our known targets, or lives inside one."""
    parts = resolved.parts
    for pat in SANCTIONED_PATTERNS:
        if len(parts) >= len(pat) and all(fnmatch(a, b) for a, b in zip(parts, pat)):
            return True
    return False


def is_protected(path: Path) -> bool:
    resolved = _resolve(path)
    if Path(path) in PROTECTED_EXACT or resolved in PROTECTED_EXACT:
        return True
    if resolved.name in PROTECTED_NAMES:
        return True
    if ".git" in resolved.parts:
        return True
    # Descendants count too: an explicit `--path /private/var` or `--path ~/Library` must not be
    # able to walk into a protected tree and queue whatever happens to be named `build` there.
    for parent in resolved.parents:
        if parent in PROTECTED_TREES:
            return not _sanctioned(resolved)
    return False


def get_dir_size(path: Path) -> int:
    """Actual disk usage (allocated blocks), not apparent size - APFS clones and sparse files
    make DerivedData report several times more than it really occupies."""
    try:
        if path.is_file() and not path.is_symlink():
            return path.lstat().st_blocks * 512
    except OSError:
        return 0
    total = 0
    for root, dirs, files in os.walk(path):
        for f in files:
            fp = Path(root) / f
            try:
                if not fp.is_symlink():
                    total += fp.lstat().st_blocks * 512
            except OSError:
                pass
    return total


def format_size(size_bytes: int) -> str:
    size = float(size_bytes)
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if size < 1024.0:
            return f"{size:.2f} {unit}"
        size /= 1024.0
    return f"{size:.2f} PB"


def match_rule(name: str, is_dir: bool = True, parent: str = ""):
    """`name` is the entry name; `parent` its containing directory name, so a two-segment
    pattern like `.asc/artifacts` can be matched without knowing the whole path."""
    for rule in RULES:
        for pat in rule["patterns"]:
            if not is_dir and pat not in FILE_PATTERNS:
                continue
            if "/" in pat:
                if fnmatch(f"{parent}/{name}", pat):
                    return rule
            elif fnmatch(name, pat):
                return rule
    return None


def classify(path: Path, rule: dict):
    """Risk + description for a rule match, demoting ambiguous names without evidence."""
    if path.name not in AMBIGUOUS_NAMES:
        return rule["risk"], rule["desc"]
    ignored = git_ignored(path)
    if ignored is True:
        return rule["risk"], f"{rule['desc']} (git-ignored)"
    reason = "not git-ignored" if ignored is False else "not inside a git repository"
    return REVIEW, f"Generic name `{path.name}` - {reason}, so it may hold real source or assets. Check before deleting."


def make_item(path: Path, key: str, risk: str, desc: str, size: int = None) -> dict:
    size = get_dir_size(path) if size is None else size
    return {"id": "", "path": str(path), "category": key, "risk": risk,
            "description": desc, "size_bytes": size, "size_human": format_size(size)}


class Scanner:
    def __init__(self, root_path: Path):
        self.root_path = root_path.resolve()

    def scan(self):
        found_items = []
        root_rule = match_rule(self.root_path.name)
        if root_rule and not is_protected(self.root_path) and self.root_path.is_dir():
            risk, desc = classify(self.root_path, root_rule)
            return [make_item(self.root_path, root_rule["key"], risk, desc)]

        for root, dirs, files in os.walk(self.root_path):
            current_dir = Path(root)
            dirs[:] = [d for d in dirs if not is_protected(current_dir / d)]

            matched_dirs = []
            for d in list(dirs):
                dir_path = current_dir / d
                rule = match_rule(d, parent=current_dir.name)
                if rule:
                    risk, desc = classify(dir_path, rule)
                    found_items.append(make_item(dir_path, rule["key"], risk, desc))
                    matched_dirs.append(d)
            for d in matched_dirs:
                dirs.remove(d)          # never descend into something already queued

            for f in files:
                rule = match_rule(f, is_dir=False, parent=current_dir.name)
                if rule:
                    fp = current_dir / f
                    if not fp.is_symlink():
                        found_items.append(make_item(fp, rule["key"], rule["risk"], rule["desc"]))

        for n, item in enumerate(found_items, 1):
            item["id"] = f"ITEM-{n:03d}"
        return found_items


BLOCKING_PROCESSES = ("xcodebuild", "swift-build", "swift-frontend", "xctest",
                      "SwiftCompiler", "clang", "ld", "swift-driver")
# GUI writers: they do not corrupt an unrelated clean, but they do own Xcode/simulator state.
APPLE_STATE_WRITERS = ("Xcode", "Simulator", "launchd_sim", "CoreSimulatorService", "SourceKitService")
APPLE_STATE_PREFIXES = ("Library/Developer/Xcode", "Library/Developer/CoreSimulator",
                        "Library/Developer/XCTestDevices", "Library/Caches/com.apple.dt.Xcode")


def _running(names) -> list:
    return [n for n in names
            if subprocess.run(["pgrep", "-x", n], capture_output=True).returncode == 0]


def builds_running() -> list:
    """Compilers/test runners whose output we would be deleting out from under them."""
    return _running(BLOCKING_PROCESSES)


def apple_state_writers_running() -> list:
    """GUI Xcode / Simulator - they own the shared Xcode and CoreSimulator directories."""
    return _running(APPLE_STATE_WRITERS)


def touches_apple_state(path: Path) -> bool:
    try:
        rel = path.resolve().relative_to(HOME)
    except ValueError:
        return False
    return str(rel).startswith(APPLE_STATE_PREFIXES)


def scan_tmp(days: int = TMP_STALE_DAYS, root: Path = TMP_ROOT) -> list:
    """Two passes over /private/tmp:
    1. build artifacts (*.xcresult, DerivedData, .build, TestResults ...) at any depth - age is
       irrelevant, a test bundle written 5 minutes ago is still garbage;
    2. whatever is left at the top level, if it has been idle for `days` - no rule identifies it
       and an old mtime does not prove it is disposable, so it is surfaced as Review, never Safe.
    Sockets and dotfiles (cc-socks, .*) are never queued at all. Agent scratch dirs (claude-*,
    codex-*, cursor-*) are skipped while fresh and surfaced as Review once idle - a name prefix
    cannot prove a session is dead.
    """
    items = []
    if not root.is_dir():
        return items
    cutoff = time.time() - days * 86400
    for entry in sorted(root.iterdir()):
        if any(fnmatch(entry.name, keep) for keep in TMP_KEEP):
            continue
        try:
            st = entry.lstat()
            if st.st_uid != os.getuid():
                continue
        except OSError:
            continue

        is_agent = any(fnmatch(entry.name, pat) for pat in TMP_AGENT_PREFIXES)
        if is_agent:
            if st.st_mtime > cutoff:
                continue                      # touched recently: assume the session is alive
            items.append(make_item(entry, "tmp_agent_session", REVIEW,
                                   f"Agent session scratch idle >{days}d - verify the session is "
                                   f"really gone before deleting"))
            continue

        if entry.is_dir() and not entry.is_symlink():
            artifacts = Scanner(entry).scan()
            if artifacts:
                for a in artifacts:
                    a["category"] = "tmp_build_artifact"
                    a["description"] = f"{a['description']} (in /private/tmp)"
                items.extend(artifacts)
                continue          # entry is in use for something; only its artifacts go

        if st.st_mtime > cutoff:
            continue
        size = get_dir_size(entry) if entry.is_dir() else st.st_blocks * 512
        # No rule recognises this; "old" is not the same as "disposable" (a file can be held open
        # without its mtime moving), so it is listed for a human, never auto-selected.
        items.append(make_item(entry, "tmp_stale", REVIEW,
                               f"Unrecognised /private/tmp entry, idle >{days}d - no rule "
                               f"identifies it as build output", size))
    return items


def scan_caches(groups: list) -> list:
    """Machine-wide toolchain caches for the requested groups (see CACHE_GROUPS)."""
    items = []
    for target in CACHE_TARGETS:
        if target["group"] not in groups:
            continue
        pattern = os.path.expanduser(target["path"])
        for match in sorted(Path("/").glob(pattern.lstrip("/"))):
            if is_protected(match) or not match.exists():
                continue
            item = make_item(match, target["key"], target["risk"],
                             f"[{target['group']}] {target['desc']}")
            if target.get("handler"):
                item["handler"] = target["handler"]
            if target.get("threshold_bytes") and item["size_bytes"] < target["threshold_bytes"]:
                item["risk"] = REVIEW
                item["description"] += (f" - under the {format_size(target['threshold_bytes'])} "
                                        f"threshold, not worth resetting yet")
            if item["size_bytes"] > 0:
                items.append(item)
    return items


def move_to_trash(path: Path) -> bool:
    if not path.exists():
        return False
    if is_protected(path):
        raise PermissionError(f"Path {path} is protected and cannot be moved to Trash.")

    # the path is passed as an argv item, never interpolated into the script source:
    # a directory named `foo" -- ` would otherwise rewrite the AppleScript being run
    res = subprocess.run(
        ["osascript",
         "-e", "on run argv",
         "-e", "tell application \"Finder\" to delete (POSIX file (item 1 of argv) as alias)",
         "-e", "end run",
         str(path.resolve())],
        capture_output=True, text=True)
    return res.returncode == 0


def delete_xctest_devices(path: Path, dry_run: bool = False) -> bool:
    """XCTestDevices is simctl-managed state; deleting the directory behind simctl's back
    leaves stale entries, so ask simctl to drop the devices instead."""
    if dry_run:
        return True
    res = subprocess.run(["xcrun", "simctl", "--set", str(path), "delete", "all"],
                         capture_output=True, text=True)
    return res.returncode == 0


class BatchManager:
    def __init__(self, work_dir: Path = None):
        self.runs_dir = (Path(work_dir) / ".cleaner_runs") if work_dir else STATE_DIR
        self.runs_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def digest(items: list, created_at: float) -> str:
        """Canonical digest of what the batch will delete. The batch id IS this digest, so the
        confirmation token the user types is a signature over the exact item list: editing the
        batch file afterwards changes the digest and the token no longer matches."""
        canonical = json.dumps(
            [[i["path"], i["risk"], i.get("handler", "")] for i in sorted(items, key=lambda x: x["path"])],
            sort_keys=True, ensure_ascii=False)
        seed = f"{canonical}|{created_at!r}"
        return hashlib.sha256(seed.encode("utf-8")).hexdigest()

    def create_batch(self, items: list) -> dict:
        created_at = time.time()
        full = self.digest(items, created_at)
        batch_id = "BATCH-" + full[:8].upper()

        batch_data = {
            "batch_id": batch_id,
            "created_at": created_at,
            "digest": full,
            "items": items,
            "total_bytes": sum(i["size_bytes"] for i in items),
            "total_human": format_size(sum(i["size_bytes"] for i in items)),
        }
        (self.runs_dir / f"{batch_id}.json").write_text(json.dumps(batch_data, indent=2))
        return batch_data

    @staticmethod
    def valid_confirmation(batch_id: str, confirmation: str) -> bool:
        accepted = {f"确认 {batch_id}", f"confirm {batch_id}", f"CONFIRM {batch_id}"}
        return confirmation.strip() in accepted

    def _revalidate(self, item: dict) -> str:
        """Between scan and execute the tree may have changed. Re-prove every path is still
        something we are allowed to delete; returns "" when fine, else a reason to skip."""
        path = Path(item["path"])
        if not path.exists():
            return "vanished"
        if is_protected(path):
            return "protected"
        if path.is_symlink():
            return "symlink"
        known_cache = any(item["category"] == t["key"] for t in CACHE_TARGETS)
        if not known_cache and item["category"] not in ("tmp_stale",):
            if not match_rule(path.name, is_dir=path.is_dir(), parent=path.parent.name):
                return "no_longer_matches_rule"
        return ""

    def execute_batch(self, batch_id: str, confirmation: str, dry_run: bool = False,
                      permanent: bool = False) -> dict:
        if not self.valid_confirmation(batch_id, confirmation):
            raise ValueError(f"Invalid confirmation token. Expected '确认 {batch_id}' "
                             f"or 'confirm {batch_id}', got: '{confirmation}'")

        batch_file = self.runs_dir / f"{batch_id}.json"
        if not batch_file.exists():
            raise FileNotFoundError(f"Batch file {batch_id} not found.")

        busy = builds_running()
        if busy and not dry_run:
            raise RuntimeError(f"Refusing to clean while {', '.join(busy)} is running. Retry when idle.")
        gui = apple_state_writers_running() if not dry_run else []

        batch_data = json.loads(batch_file.read_text())
        expected = self.digest(batch_data["items"], batch_data.get("created_at"))
        if expected != batch_data.get("digest") or not batch_id.endswith(expected[:8].upper()):
            raise ValueError(f"Batch {batch_id} does not match its confirmed contents - it was "
                             f"modified after preparation. Re-scan and prepare a new batch.")

        executed_items = []
        freed = 0

        for item in batch_data["items"]:
            item_path = Path(item["path"])
            reason = self._revalidate(item)
            if not reason and gui and touches_apple_state(item_path):
                reason = f"{'_'.join(gui)}_running"
            if reason:
                executed_items.append({"id": item["id"], "path": str(item_path), "status": f"skipped_{reason}"})
                continue

            if dry_run:
                status = "dry_run_success"
            elif item.get("handler") == "simctl":
                status = "reset" if delete_xctest_devices(item_path) else "failed"
            elif permanent:
                if item.get("risk") != "Safe":
                    status = "skipped_not_safe"
                else:
                    if item_path.is_dir() and not item_path.is_symlink():
                        shutil.rmtree(item_path, ignore_errors=True)
                    else:
                        try:
                            item_path.unlink()
                        except OSError:
                            pass
                    status = "deleted" if not item_path.exists() else "failed"
            else:
                status = "trashed" if move_to_trash(item_path) else "failed"

            if status in ("trashed", "deleted", "reset"):
                freed += item["size_bytes"]
            executed_items.append({"id": item["id"], "path": str(item_path), "status": status})

        failures = [i for i in executed_items if i["status"] == "failed"]
        if not dry_run and not failures:
            batch_file.unlink(missing_ok=True)

        return {"batch_id": batch_id, "success": not failures, "executed_items": executed_items,
                "freed_bytes": freed, "freed_human": format_size(freed)}


def print_report(items: list, scanned: list, output: str):
    with open(output, "w") as f:
        json.dump(items, f, indent=2)
    total = sum(i["size_bytes"] for i in items)
    print(f"## Scan Report for {', '.join(scanned)}\n")
    print(f"**Total Reclaimable Space**: {format_size(total)}\n")
    print("| ID | Path | Risk | Category | Size |")
    print("|---|---|---|---|---|")
    for item in items:
        print(f"| {item['id']} | `{item['path']}` | **{item['risk']}** | `{item['category']}` | {item['size_human']} |")
    print(f"\nScan data written to {output}")


def main():
    parser = argparse.ArgumentParser(description="Dev Cache Cleaner CLI")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    scan_parser = subparsers.add_parser("scan")
    scan_parser.add_argument("--path", type=str, nargs="+", default=["."], help="Root directories to scan")
    scan_parser.add_argument("--preset", choices=["all"], help=f"'all' = {DEV_ROOT} + /private/tmp + global Xcode DerivedData")
    scan_parser.add_argument("--caches", type=str, help="Machine-wide caches to include: 'all' or a comma list of " + ",".join(CACHE_GROUPS))
    scan_parser.add_argument("--list-caches", action="store_true", help="List the machine-wide cache targets and exit")
    scan_parser.add_argument("--tmp-days", type=int, default=TMP_STALE_DAYS, help="/private/tmp entries idle at least this many days")
    scan_parser.add_argument("--output", type=str, default="scan-data.json", help="Output JSON scan data path")

    prep_parser = subparsers.add_parser("prepare")
    prep_parser.add_argument("--scan-data", type=str, default="scan-data.json", help="Path to scan JSON data")
    prep_parser.add_argument("--ids", nargs="+", required=True, help="Item IDs to include, or 'safe' for every Safe item")

    exec_parser = subparsers.add_parser("execute")
    exec_parser.add_argument("--batch", type=str, required=True, help="Batch ID (e.g., BATCH-12345678)")
    exec_parser.add_argument("--confirm", type=str, required=True, help="Exact confirmation text: '确认 BATCH-XXXX' or 'confirm BATCH-XXXX'")
    exec_parser.add_argument("--dry-run", action="store_true", help="Simulate execution without deleting anything")
    exec_parser.add_argument("--permanent", action="store_true", help="rm -rf instead of Trash; Safe items only (Trash does not free the space until emptied)")

    args = parser.parse_args()

    if args.subcommand == "scan":
        if args.list_caches:
            print("| Group | Key | Path | Risk |")
            print("|---|---|---|---|")
            for t in CACHE_TARGETS:
                print(f"| {t['group']} | `{t['key']}` | `{t['path']}` | {t['risk']} |")
            return 0

        busy = builds_running()
        if busy:
            print(f"> WARNING: {', '.join(busy)} running - do not clean build outputs until it finishes.\n")

        roots = [Path(p).expanduser().resolve() for p in args.path]
        include_tmp = False
        if args.preset == "all":
            roots = [DEV_ROOT, GLOBAL_DERIVED]
            include_tmp = True
        if TMP_ROOT in roots:               # /private/tmp uses its own two-pass logic
            include_tmp = True
            roots = [r for r in roots if r != TMP_ROOT]

        groups = []
        if args.caches:
            groups = CACHE_GROUPS if args.caches == "all" else [g.strip() for g in args.caches.split(",")]
            unknown = [g for g in groups if g not in CACHE_GROUPS]
            if unknown:
                parser.error(f"unknown cache group(s): {', '.join(unknown)}. Known: {', '.join(CACHE_GROUPS)}")

        items = []
        for root in roots:
            if root.exists():
                items.extend(Scanner(root).scan())
        if include_tmp:
            items.extend(scan_tmp(args.tmp_days))
        if groups:
            items.extend(scan_caches(groups))

        # de-duplicate (a cache target can also be reachable from a scanned root)
        seen, unique = set(), []
        for item in items:
            if item["path"] not in seen:
                seen.add(item["path"])
                unique.append(item)
        unique.sort(key=lambda i: i["size_bytes"], reverse=True)
        for n, item in enumerate(unique, 1):
            item["id"] = f"ITEM-{n:03d}"

        scanned = [str(r) for r in roots] + (["/private/tmp"] if include_tmp else [])
        scanned += [f"caches:{g}" for g in groups]
        print_report(unique, scanned, args.output)
        return 0

    if args.subcommand == "prepare":
        all_items = json.loads(Path(args.scan_data).read_text())
        if args.ids == ["safe"]:
            selected = [i for i in all_items if i["risk"] == "Safe"]
        else:
            selected = [i for i in all_items if i["id"] in args.ids]
        missing = set(args.ids) - {i["id"] for i in selected} - {"safe"}
        if missing:
            print(f"WARNING: not found in scan data: {', '.join(sorted(missing))}")
        if not selected:
            print("Nothing selected.")
            return 1
        bm = BatchManager()
        batch = bm.create_batch(selected)
        print(f"Batch prepared: {batch['batch_id']}  ({len(selected)} items, {batch['total_human']})")
        for i in selected:
            print(f"  {i['id']}  {i['size_human']:>10}  [{i['risk']}] {i['path']}")
        print(f"\nTo execute:\n  {sys.argv[0]} execute --batch {batch['batch_id']} "
              f"--confirm \"确认 {batch['batch_id']}\"")
        return 0

    if args.subcommand == "execute":
        bm = BatchManager()
        try:
            res = bm.execute_batch(args.batch, args.confirm,
                                   dry_run=args.dry_run, permanent=args.permanent)
        except (ValueError, RuntimeError, FileNotFoundError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        for i in res["executed_items"]:
            print(f"  {i['status']:<24} {i['path']}")
        print(f"\nBatch {res['batch_id']}: {len(res['executed_items'])} items, freed {res['freed_human']}")
        if not res["success"]:
            print("Some items FAILED (Finder automation permission is the usual cause). "
                  "The batch file was kept so you can retry.", file=sys.stderr)
            return 1
        return 0


if __name__ == "__main__":
    sys.exit(main())

import os
import sys
import subprocess
import json
import shutil
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

# Add scripts directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from scripts.cleaner import (Scanner, is_protected, BatchManager, match_rule, scan_tmp,
                             scan_caches, CACHE_GROUPS, HOME)

class TestDevAgentCleaner(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.tmp_path = Path(self.temp_dir)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_is_protected(self):
        self.assertTrue(is_protected(Path("/System")))
        self.assertTrue(is_protected(HOME))
        self.assertTrue(is_protected(HOME / "Developer/Project/.git"))
        self.assertTrue(is_protected(HOME / "Developer/Project/.gitignore"))
        self.assertFalse(is_protected(HOME / "Developer/Project/.build"))
        self.assertFalse(is_protected(HOME / "Developer/Project/build"))

    def test_scanner_detects_hidden_and_non_hidden_build(self):
        project = self.tmp_path / "IOSApp"
        project.mkdir()
        (project / ".build").mkdir()
        (project / ".build" / "cache.bin").write_text("12345")
        (project / "build").mkdir()
        (project / "build" / "app.ipa").write_text("abcdef")
        (project / ".asc").mkdir()
        (project / ".asc" / "artifacts").mkdir()
        (project / ".asc" / "artifacts" / "test.ipa").write_text("99999")

        scanner = Scanner(root_path=project)
        items = scanner.scan()

        categories = [item["category"] for item in items]
        self.assertIn("build_compiler_output", categories)
        self.assertIn("agent_asc_artifacts", categories)
        self.assertGreaterEqual(len(items), 3)

    def test_worktree_artifacts_and_globs(self):
        wt = self.tmp_path / "Proj" / ".worktree"
        (wt / "task-a" / "build").mkdir(parents=True)
        (wt / "task-a" / "build" / "o.o").write_text("x")
        (wt / "DerivedData").mkdir()
        (wt / "DerivedData" / "big.bin").write_text("y")
        (wt / "TestResults").mkdir()
        (wt / "run.xcresult").mkdir()
        (wt / "run.xcresult" / "info.plist").write_text("z")

        paths = {Path(i["path"]).name for i in Scanner(self.tmp_path / "Proj").scan()}
        # artifacts inside .worktree are found, the worktree checkout itself is never queued
        self.assertSetEqual(paths, {"build", "DerivedData", "TestResults", "run.xcresult"})

    def test_custom_named_derived_data(self):
        # agents name per-task DerivedData like `fan-104-tests-derived` / `CodexDerivedData-mac`
        proj = self.tmp_path / "Proj" / ".worktree"
        for name in ("fan-104-tests-derived", "CodexDerivedData-mac", "src"):
            (proj / name).mkdir(parents=True)
            (proj / name / "f").write_text("x")
        found = {Path(i["path"]).name for i in Scanner(self.tmp_path / "Proj").scan()}
        self.assertSetEqual(found, {"fan-104-tests-derived", "CodexDerivedData-mac"})

    def test_root_itself_reported_as_item(self):
        derived = self.tmp_path / "DerivedData"
        derived.mkdir()
        (derived / "a.o").write_text("data")
        items = Scanner(derived).scan()
        self.assertEqual(len(items), 1)
        self.assertEqual(Path(items[0]["path"]), derived.resolve())

    def test_tmp_agent_dirs_are_never_auto_selected(self):
        # An agent scratch dir is never matched by a deletion rule, and even when idle it can
        # only ever be offered as Review - the user decides, `--ids safe` never picks it up.
        self.assertIsNone(match_rule("claude-501"))
        items = scan_tmp(days=0)
        for item in items:
            name = Path(item["path"]).name
            self.assertFalse(name.startswith(".") or name == "cc-socks", f"keep-list leaked {name}")
            if name.startswith(("claude-", "codex-", "cursor-")):
                self.assertEqual(item["risk"], "Review")
                self.assertEqual(item["category"], "tmp_agent_session")

    def test_unknown_tmp_entries_are_review_not_safe(self):
        # P0: age alone is not evidence that a top-level temp entry is disposable.
        fake_tmp = self.tmp_path / "tmp"
        stale = fake_tmp / "someones-important-scratch"
        stale.mkdir(parents=True)
        (stale / "notes.txt").write_text("data")
        os.utime(stale, (0, 0))
        items = {Path(i["path"]).name: i for i in scan_tmp(days=1, root=fake_tmp)}
        self.assertEqual(items["someones-important-scratch"]["risk"], "Review")

    def test_canonical_system_paths_are_protected(self):
        # P0: /tmp and /var are symlinks into /private on macOS - both spellings must be protected.
        for p in ("/tmp", "/private/tmp", "/var", "/private/var", "/private", "/Users",
                  "/System", "/Library", "/Applications", "/Volumes"):
            self.assertTrue(is_protected(Path(p)), f"{p} is not protected")

    def test_protected_tree_descendants_are_protected(self):
        # A protected root protects its whole subtree, not just itself.
        for p in ("/private/var/db", "/var/db", "/private/etc/hosts", "/usr/local",
                  str(HOME / "Library/Developer/Xcode/UserData"),
                  str(HOME / "Documents/Project"), str(HOME / "Desktop/build")):
            self.assertTrue(is_protected(Path(p)), f"{p} is not protected")
        # ...except the targets this tool is explicitly built to clean.
        for p in ("/private/tmp/some-scratch", "/tmp/some-scratch",
                  str(HOME / "Library/Developer/Xcode/DerivedData"),
                  str(HOME / "Library/Caches/org.swift.swiftpm")):
            self.assertFalse(is_protected(Path(p)), f"{p} should be scannable")
        # Ordinary working space under $HOME stays scannable.
        self.assertFalse(is_protected(HOME / "Developer/App/build"))

    def test_explicit_scan_of_a_protected_root_finds_nothing(self):
        # `--path /private/var` / `--path ~/Library` must not walk in and queue a `build` it finds.
        self.assertEqual(Scanner(Path("/private/var")).scan(), [])
        self.assertEqual(Scanner(HOME / "Library").scan(), [])

    def test_ambiguous_names_need_git_evidence(self):
        # P1: `build` is only Safe when git itself says it is disposable.
        proj = self.tmp_path / "Proj"
        (proj / "build").mkdir(parents=True)
        (proj / "build" / "o.o").write_text("x")
        (proj / ".build").mkdir()
        (proj / ".build" / "o.o").write_text("x")
        risks = {Path(i["path"]).name: i["risk"] for i in Scanner(proj).scan()}
        self.assertEqual(risks["build"], "Review")      # no git repo, no evidence
        self.assertEqual(risks[".build"], "Safe")       # unambiguous tool-owned name

        subprocess.run(["git", "init", "-q", str(proj)], check=True)
        (proj / ".gitignore").write_text("build/\n")
        risks = {Path(i["path"]).name: i["risk"] for i in Scanner(proj).scan()}
        self.assertEqual(risks["build"], "Safe")        # git says it is ignored

    def test_batch_tampering_is_rejected(self):
        # P1: the confirmation token signs the item list, so an edited batch cannot execute.
        keep = self.tmp_path / "Sources"
        keep.mkdir()
        (keep / "main.swift").write_text("x")
        item = {"id": "ITEM-001", "path": str(self.tmp_path / "build"), "risk": "Safe",
                "category": "build_compiler_output", "size_bytes": 1, "size_human": "1 B"}
        manager = BatchManager(work_dir=self.tmp_path)
        batch = manager.create_batch([item])

        bf = manager.runs_dir / f"{batch['batch_id']}.json"
        data = json.loads(bf.read_text())
        data["items"][0]["path"] = str(keep)          # swap in a path the user never saw
        bf.write_text(json.dumps(data))

        with patch("scripts.cleaner.builds_running", return_value=[]):
            with self.assertRaises(ValueError):
                manager.execute_batch(batch["batch_id"], f"确认 {batch['batch_id']}")
        self.assertTrue((keep / "main.swift").exists())

    def test_permanent_deletes_file_candidates(self):
        # P1: .ipa candidates are files - rmtree cannot remove them.
        ipa = self.tmp_path / "App.ipa"
        ipa.write_text("payload")
        item = {"id": "ITEM-001", "path": str(ipa), "category": "build_packages",
                "risk": "Safe", "size_bytes": 7, "size_human": "7 B"}
        manager = BatchManager(work_dir=self.tmp_path)
        batch = manager.create_batch([item])
        with patch("scripts.cleaner.builds_running", return_value=[]):
            res = manager.execute_batch(batch["batch_id"], f"确认 {batch['batch_id']}", permanent=True)
        self.assertEqual(res["executed_items"][0]["status"], "deleted")
        self.assertFalse(ipa.exists())

    def test_quoted_path_is_passed_as_argument_not_script(self):
        # P0: a filename containing quotes must not be able to close the AppleScript string.
        import scripts.cleaner as cleaner
        evil = self.tmp_path / 'build" & (do shell script "touch pwned") & "'
        evil.mkdir()
        with patch("scripts.cleaner.subprocess.run") as run:
            run.return_value.returncode = 0
            cleaner.move_to_trash(evil)
        argv = run.call_args[0][0]
        self.assertEqual(argv[0], "osascript")
        self.assertEqual(argv[-1], str(evil.resolve()))
        self.assertFalse(any(str(evil) in a for a in argv[:-1]), "path was interpolated into the script")

    def test_trash_command_coerces_posix_path_to_alias(self):
        # Finder's delete command needs an alias; a bare POSIX file value fails with -1728.
        import scripts.cleaner as cleaner
        target = self.tmp_path / "build"
        target.mkdir()
        with patch("scripts.cleaner.subprocess.run") as run:
            run.return_value.returncode = 0
            cleaner.move_to_trash(target)
        script = run.call_args[0][0][4]
        self.assertIn("(POSIX file (item 1 of argv) as alias)", script)

    def test_tmp_artifacts_found_regardless_of_age(self):
        fake_tmp = self.tmp_path / "tmp"
        (fake_tmp / "xcode-run" / "Test.xcresult").mkdir(parents=True)
        (fake_tmp / "xcode-run" / "Test.xcresult" / "b.bin").write_text("data")
        (fake_tmp / "xcode-run" / "keep-me.txt").write_text("not an artifact")
        (fake_tmp / "claude-501").mkdir()      # live session dir - never touched
        (fake_tmp / "claude-501" / "DerivedData").mkdir()

        items = scan_tmp(days=9999, root=fake_tmp)   # brand new files, huge age threshold
        self.assertEqual([Path(i["path"]).name for i in items], ["Test.xcresult"])
        self.assertEqual(items[0]["category"], "tmp_build_artifact")
        self.assertTrue((fake_tmp / "xcode-run" / "keep-me.txt").exists())

    def test_batch_state_stays_out_of_the_project(self):
        # a public tool must not litter .cleaner_runs/ into whatever directory it runs from
        from scripts.cleaner import STATE_DIR
        self.assertNotEqual(BatchManager().runs_dir, Path.cwd() / ".cleaner_runs")
        self.assertEqual(BatchManager().runs_dir, STATE_DIR)

    def test_confirmation_accepts_both_languages(self):
        self.assertTrue(BatchManager.valid_confirmation("BATCH-X", "确认 BATCH-X"))
        self.assertTrue(BatchManager.valid_confirmation("BATCH-X", "confirm BATCH-X"))
        self.assertFalse(BatchManager.valid_confirmation("BATCH-X", "确认 BATCH-Y"))
        self.assertFalse(BatchManager.valid_confirmation("BATCH-X", "yes"))

    def test_revalidation_skips_paths_changed_since_scan(self):
        target = self.tmp_path / "build"
        target.mkdir()
        (target / "o").write_text("x")
        item = {"id": "ITEM-001", "path": str(target), "category": "build_compiler_output",
                "risk": "Safe", "size_bytes": 1, "size_human": "1 B"}
        manager = BatchManager(work_dir=self.tmp_path)
        batch = manager.create_batch([item])
        shutil.rmtree(target)
        target.mkdir()                       # same path, but now it is a source dir
        (target / "main.swift").write_text("x")
        target.rename(self.tmp_path / "Sources")
        with patch("scripts.cleaner.builds_running", return_value=[]):
            res = manager.execute_batch(batch["batch_id"], f"确认 {batch['batch_id']}")
        self.assertEqual(res["executed_items"][0]["status"], "skipped_vanished")

    def test_cache_groups_are_opt_in(self):
        self.assertEqual(scan_caches([]), [])
        for item in scan_caches(["apple"]):
            self.assertTrue(item["description"].startswith("[apple]"))
            self.assertIn(item["risk"], ("Safe", "Moderate", "Review"))
        self.assertIn("apple", CACHE_GROUPS)

    def test_permanent_skips_non_safe(self):
        target = self.tmp_path / "Pods"
        target.mkdir()
        (target / "f").write_text("d")
        item = {"id": "ITEM-001", "path": str(target), "category": "pkg_dependencies",
                "risk": "Moderate", "size_bytes": 1, "size_human": "1 B"}
        manager = BatchManager(work_dir=self.tmp_path)
        batch = manager.create_batch([item])
        with patch("scripts.cleaner.builds_running", return_value=[]):
            res = manager.execute_batch(batch["batch_id"], f"确认 {batch['batch_id']}", permanent=True)
        self.assertEqual(res["executed_items"][0]["status"], "skipped_not_safe")
        self.assertTrue(target.exists())

    def test_execute_refuses_while_building(self):
        item = {"id": "ITEM-001", "path": str(self.tmp_path / "x"), "category": "build_compiler_output",
                "risk": "Safe", "size_bytes": 1, "size_human": "1 B"}
        manager = BatchManager(work_dir=self.tmp_path)
        batch = manager.create_batch([item])
        with patch("scripts.cleaner.builds_running", return_value=["xcodebuild"]):
            with self.assertRaises(RuntimeError):
                manager.execute_batch(batch["batch_id"], f"确认 {batch['batch_id']}")

    def test_batch_prepare_and_execution_with_trash(self):
        target = self.tmp_path / "test_cache"
        target.mkdir()
        (target / "file.txt").write_text("data")

        item = {
            "id": "ITEM-001",
            "path": str(target),
            "category": "build_compiler_output",
            "risk": "Safe",
            "size_bytes": 100,
            "size_human": "100 B"
        }

        manager = BatchManager(work_dir=self.tmp_path)
        batch = manager.create_batch([item])

        self.assertTrue(batch["batch_id"].startswith("BATCH-"))
        self.assertEqual(len(batch["items"]), 1)

        # Verify invalid confirmation fails
        with self.assertRaises(ValueError):
            manager.execute_batch(batch["batch_id"], confirmation="wrong", dry_run=True)

        # Verify valid confirmation succeeds in dry-run
        result = manager.execute_batch(batch["batch_id"], confirmation=f"确认 {batch['batch_id']}", dry_run=True)
        self.assertTrue(result["success"])

if __name__ == "__main__":
    unittest.main()

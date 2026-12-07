"""Property-based tests & formal invariant verification for dev-cache-cleaner.

Every historical bug from git history + every implicit invariant audited is verified
across randomized inputs (deterministic seed for reproducibility) and boundary state spaces.
Zero third-party dependencies (Python 3.9+ stdlib only).
"""
import json, os, random, shutil, string, subprocess, sys, tempfile, time, unittest
from itertools import permutations
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))
import scripts.cleaner as c


def _rand_name(rng: random.Random, alphabet=string.ascii_letters + string.digits + "_-."):
    n = rng.randint(1, 14)
    s = "".join(rng.choice(alphabet) for _ in range(n)).strip(".")
    return s or "x"


class TestPropertyInvariants(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.rng = random.Random(20261207)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # --- Invariant I1: Shared CAS & descendants are ALWAYS protected & refused at execute ----
    def test_invariant_I1_shared_cas_protection(self):
        cas = c.SHARED_CAS
        for candidate in (cas, cas / "obj", cas / "a/b/c", c.GLOBAL_DERIVED, c.HOME / "Library/Developer/Xcode"):
            self.assertTrue(c.is_protected(candidate), f"SHARED_CAS boundary breached: {candidate}")
        # Even with patched SHARED_CAS in a temp tree, ancestor/self/descendant are refused
        fake_root = self.tmp / "DerivedData"
        fake_cas = fake_root / "CompilationCache.noindex"
        (fake_cas / "sub").mkdir(parents=True)
        with patch.object(c, "GLOBAL_DERIVED", fake_root), patch.object(c, "SHARED_CAS", fake_cas):
            bm = c.BatchManager(self.tmp)
            for p in (fake_root, fake_cas, fake_cas / "sub"):
                self.assertEqual(bm._revalidate({"path": str(p), "category": "xcode_derived_data"}), "shared_cas")
                if p != fake_root:
                    self.assertTrue(c.is_protected(p))

    # --- Invariant I2: Protected subtree closure + hard AI memory/config protection ----------
    def test_invariant_I2_protected_subtrees_and_ai_memory(self):
        # Historical bug + Counterexample I2: files inside .git, .codex, .claude, AI memory MUST stay protected
        must_protect = [
            c.HOME / "Developer/App/.git/config",
            c.HOME / "Developer/App/.codex/config.toml",
            c.HOME / "Developer/App/.codex/environments/environment.toml",
            c.HOME / "Developer/App/.claude/settings.local.json",
            c.HOME / "Developer/App/CLAUDE.md",
            c.HOME / "Developer/App/AGENTS.md",
            c.HOME / ".claude.json",
            c.HOME / ".claude/CLAUDE.md",
            c.HOME / ".claude/settings.json",
            c.HOME / ".claude/skills/my-skill/SKILL.md",
            c.HOME / ".claude/projects/-Users-alice-Developer-SampleApp/memory",
            c.HOME / ".claude/projects/-Users-alice-Developer-SampleApp/memory/MEMORY.md",
            c.HOME / ".claude/projects/-Users-alice-Developer-SampleApp",  # whole project dir protected!
            c.HOME / ".codex/auth.json",
            c.HOME / ".codex/config.toml",
            c.HOME / ".codex/memories/MEMORY.md",
            c.HOME / ".codex/memories_1.sqlite",
            c.HOME / ".codex/memories_v2/summary.md",
            c.HOME / ".codex/state_5.sqlite",
            c.HOME / ".t3/userdata/statev2.sqlite",
            c.HOME / ".t3/userdata/secrets/token",
            c.HOME / ".agents/skills/dev-cache-cleaner/SKILL.md",
            c.HOME / ".omp/agent/memories/flow.md",
        ]
        for p in must_protect:
            self.assertTrue(c.is_protected(p), f"AI/project memory or config NOT protected: {p}")

        # Sanctioned AI cache subpaths remain scannable (never protected)
        must_allow = [
            c.HOME / ".codex/.tmp",
            c.HOME / ".codex/cache",
            c.HOME / ".codex/logs_2.sqlite",
            c.HOME / ".claude/projects/-Users-alice-Developer-SampleApp/session-1.jsonl",
            c.HOME / ".t3/userdata/logs",
            c.HOME / ".omp/cache",
            c.HOME / ".cache/codex-runtimes/codex-runtime-install-abc",
        ]
        for p in must_allow:
            self.assertFalse(c.is_protected(p), f"Sanctioned AI cache wrongly protected: {p}")

        # Property: 200 random descendants inside protected trees (non-sanctioned) are ALWAYS protected
        roots = [Path("/private/var/db"), Path("/System/Library"), c.HOME / "Documents",
                 c.HOME / "Desktop", c.HOME / ".agents", c.HOME / ".codex/memories",
                 c.HOME / ".claude/projects/any-proj/memory"]
        for _ in range(200):
            base = self.rng.choice(roots)
            depth = self.rng.randint(0, 4)
            p = base.joinpath(*(_rand_name(self.rng) for _ in range(depth)))
            self.assertTrue(c.is_protected(p), f"Protected subtree leak: {p}")

    # --- Invariant I3: dedupe_nested order-invariance & multi-level size conservation --------
    def test_invariant_I3_dedupe_order_invariant_and_no_double_count(self):
        mb = 1024 ** 2
        # Explicit 3-level counterexample from audit: A(1000) > A/B(600) > A/B/C(400)
        base_items = [
            {"path": "/x/A", "size_bytes": 1000 * mb, "description": "A"},
            {"path": "/x/A/B", "size_bytes": 600 * mb, "description": "B"},
            {"path": "/x/A/B/C", "size_bytes": 400 * mb, "description": "C"},
        ]
        for perm in permutations(base_items):
            out = {i["path"]: i["size_bytes"] for i in c.dedupe_nested(list(perm))}
            self.assertEqual(out, {"/x/A": 400 * mb, "/x/A/B": 200 * mb, "/x/A/B/C": 400 * mb})
            self.assertEqual(sum(out.values()), 1000 * mb)

        # Randomized property test: 100 random nested trees under random permutations
        for _ in range(100):
            # Build a random tree of directories with own weights >= 0, then compute true inclusive sizes
            nodes = {"/r": self.rng.randint(0, 50) * mb}
            for _ in range(self.rng.randint(2, 12)):
                parent = self.rng.choice(list(nodes.keys()))
                child = f"{parent}/{_rand_name(self.rng, string.ascii_lowercase)}"
                if child not in nodes:
                    nodes[child] = self.rng.randint(0, 50) * mb
            # Inclusive size of each node = sum of own sizes of its subtree
            inclusive = {
                n: sum(w for m, w in nodes.items() if m == n or m.startswith(n + "/"))
                for n in nodes
            }
            # Choose random subset of nodes to report (with possible exact duplicates)
            chosen = self.rng.sample(list(nodes.keys()), k=self.rng.randint(1, len(nodes)))
            items = [{"path": p, "size_bytes": inclusive[p], "description": p} for p in chosen]
            if chosen:
                items.append(dict(items[0]))  # exact duplicate

            # Property: invariant across random shuffles, never exceeds true union size, non-negative, unique paths
            ref = None
            for _ in range(5):
                shuffled = list(items)
                self.rng.shuffle(shuffled)
                res = c.dedupe_nested(shuffled)
                res_map = {i["path"]: i["size_bytes"] for i in res}
                self.assertEqual(len(res), len(res_map))  # unique paths
                self.assertTrue(all(v >= 0 for v in res_map.values()))
                true_union = sum(
                    w for m, w in nodes.items()
                    if any(m == p or m.startswith(p + "/") for p in chosen)
                )
                self.assertLessEqual(sum(res_map.values()), true_union)
                if ref is None:
                    ref = res_map
                else:
                    self.assertEqual(res_map, ref, "dedupe_nested depended on input order!")

    # --- Invariant I4: Batch digest signs ALL security-relevant fields -----------------------
    def test_invariant_I4_batch_digest_tamper_property(self):
        bm = c.BatchManager(self.tmp)
        for _ in range(50):
            items = [{
                "id": f"ITEM-{i:03d}",
                "path": str(self.tmp / f"p{i}" / "DerivedData"),
                "risk": self.rng.choice([c.SAFE, c.MODERATE, c.REVIEW]),
                "category": self.rng.choice(["build_compiler_output", "pkg_dependencies", "tmp_stale"]),
                "handler": self.rng.choice(["", "simctl", "rotated_logs"]),
                "size_bytes": self.rng.randint(1, 10 ** 6),
                "size_human": "1 KB",
            } for i in range(self.rng.randint(1, 4))]
            batch = bm.create_batch(items)
            bf = bm.runs_dir / f"{batch['batch_id']}.json"
            orig_text = bf.read_text()

            # Mutating ANY of path / risk / category / handler / created_at MUST be rejected
            for field, new_val in (
                ("path", str(self.tmp / "Sources")),
                ("risk", c.SAFE if items[0]["risk"] != c.SAFE else c.REVIEW),
                ("category", "tmp_stale" if items[0]["category"] != "tmp_stale" else "npm_cache"),
                ("handler", "simctl" if items[0]["handler"] != "simctl" else ""),
            ):
                data = json.loads(orig_text)
                data["items"][0][field] = new_val
                bf.write_text(json.dumps(data))
                with patch("scripts.cleaner.builds_running", return_value=[]):
                    with self.assertRaises(ValueError, msg=f"Tampering {field} was NOT rejected!"):
                        bm.execute_batch(batch["batch_id"], f"确认 {batch['batch_id']}", dry_run=True)

            # Mutating created_at MUST also be rejected
            data = json.loads(orig_text)
            data["created_at"] += 1.0
            bf.write_text(json.dumps(data))
            with patch("scripts.cleaner.builds_running", return_value=[]):
                with self.assertRaises(ValueError):
                    bm.execute_batch(batch["batch_id"], f"确认 {batch['batch_id']}", dry_run=True)

    # --- Invariant I5: _revalidate soundness & completeness ----------------------------------
    def test_invariant_I5_revalidation_soundness(self):
        bm = c.BatchManager(self.tmp)
        # 5a: tmp_agent_session under /private/tmp passes when not in use, skipped when in use
        fake_tmp = self.tmp / "fake_tmp"
        sess = fake_tmp / "claude-501" / "s" / "12345"
        sess.mkdir(parents=True)
        with patch.object(c, "TMP_ROOT", fake_tmp), patch.object(c, "path_in_use", return_value=False):
            self.assertEqual(bm._revalidate({"path": str(sess), "category": "tmp_agent_session", "risk": c.REVIEW}), "")
        with patch.object(c, "TMP_ROOT", fake_tmp), patch.object(c, "path_in_use", return_value=True):
            self.assertEqual(bm._revalidate({"path": str(sess), "category": "tmp_agent_session", "risk": c.REVIEW}), "in_use")

        # 5b: crafted item claiming category="npm_cache" or "tmp_stale" on a source dir MUST fail
        src = self.tmp / "MyApp"
        src.mkdir()
        for fake_cat in ("npm_cache", "tmp_stale", "tmp_agent_session", "orphan_app_data"):
            self.assertEqual(bm._revalidate({"path": str(src), "category": fake_cat, "risk": c.SAFE}),
                             "no_longer_matches_rule", f"Crafted category {fake_cat} bypassed _revalidate!")

        # 5c: ambiguous `build` dir whose .gitignore is removed before execute MUST fail
        repo = self.tmp / "Repo"
        (repo / "build").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        (repo / ".gitignore").write_text("build/\n")
        item = {"path": str(repo / "build"), "category": "build_compiler_output", "risk": c.SAFE}
        self.assertEqual(bm._revalidate(item), "")
        (repo / ".gitignore").unlink()
        self.assertEqual(bm._revalidate(item), "no_longer_matches_rule")

        # 5d: parent swapped to symlink between scan and execute MUST be caught as "symlink"
        real_tgt = self.tmp / "real_target"
        (real_tgt / "DerivedData").mkdir(parents=True)
        link_parent = self.tmp / "linked_parent"
        link_parent.symlink_to(real_tgt)
        self.assertEqual(bm._revalidate({"path": str(link_parent / "DerivedData"), "category": "build_compiler_output", "risk": c.SAFE}), "symlink")

    # --- Invariant I6: Historical AppleScript injection property test ------------------------
    def test_invariant_I6_applescript_injection_property(self):
        nasty = ['"', "'", "\\", "$", "`", ";", "&", "(", ")", " ", "\t", "中文"]
        for _ in range(60):
            name = "b" + "".join(self.rng.choice(nasty + list(string.ascii_lowercase)) for _ in range(12))
            p = self.tmp / name
            p.mkdir(exist_ok=True)
            with patch("scripts.cleaner.subprocess.run") as run:
                run.return_value.returncode = 0
                c.move_to_trash(p)
            argv = run.call_args[0][0]
            self.assertEqual(argv[0], "osascript")
            self.assertEqual(argv[-1], str(p.resolve()))
            self.assertIn("(POSIX file (item 1 of argv) as alias)", argv[4])
            self.assertFalse(any(name in a for a in argv[:-1]), f"Path leaked into AppleScript source: {argv}")

    # --- Invariant I7: Canonical symlink equivalence (/tmp <-> /private/tmp etc.) ------------
    def test_invariant_I7_canonical_symlink_equivalence(self):
        pairs = [("/tmp", "/private/tmp"), ("/var", "/private/var"), ("/etc", "/private/etc"),
                 ("/var/db", "/private/var/db"), ("/tmp/foo", "/private/tmp/foo")]
        for a, b in pairs:
            self.assertEqual(c.is_protected(Path(a)), c.is_protected(Path(b)), f"Mismatch for {a} vs {b}")

    # --- Invariant I8: Sparse files & hard links sizing accuracy (du -x semantics) -----------
    def test_invariant_I8_sparse_and_hardlink_sizing(self):
        d = self.tmp / "sz"
        d.mkdir()
        # Sparse file: 10 MB apparent, ~0 allocated blocks
        sparse = d / "sparse.bin"
        with open(sparse, "wb") as f:
            f.truncate(10 * 1024 * 1024)
        self.assertLess(c.get_dir_size(d), 1024 * 1024)

        # Hard-linked files: 64 KB file linked 5 times must be counted ONCE, not 5x
        f1 = d / "orig.bin"
        f1.write_bytes(b"A" * 65536)
        one_sz = c.get_dir_size(d)
        for i in range(4):
            os.link(f1, d / f"link_{i}.bin")
        linked_sz = c.get_dir_size(d)
        self.assertEqual(linked_sz, one_sz, f"Hard links double-counted: {one_sz} -> {linked_sz}")

        # Symlink inside dir must NOT add target size
        outside = self.tmp / "outside.bin"
        outside.write_bytes(b"B" * 131072)
        (d / "sym.bin").symlink_to(outside)
        self.assertEqual(c.get_dir_size(d), one_sz)

    # --- Invariant I9: Permanent deletion strictly Safe-only (files & dirs) ------------------
    def test_invariant_I9_permanent_safe_only_property(self):
        bm = c.BatchManager(self.tmp)
        for _ in range(25):
            sub = self.tmp / f"run_{self.rng.randint(0, 999999)}"
            sub.mkdir()
            items, expected_kept = [], set()
            for idx in range(4):
                risk = self.rng.choice([c.SAFE, c.MODERATE, c.REVIEW])
                is_file = self.rng.choice([True, False])
                p = sub / (f"a{idx}.ipa" if is_file else f"App{idx}-derived")
                if is_file:
                    p.write_text("x")
                    cat = "build_packages"
                else:
                    p.mkdir(); (p / "f").write_text("x")
                    cat = "build_compiler_output"
                items.append({"id": f"ITEM-{idx:03d}", "path": str(p), "category": cat,
                              "risk": risk, "size_bytes": 1, "size_human": "1 B"})
                if risk != c.SAFE:
                    expected_kept.add(p)
            batch = bm.create_batch(items)
            with patch("scripts.cleaner.builds_running", return_value=[]), \
                 patch("scripts.cleaner.apple_state_writers_running", return_value=[]):
                bm.execute_batch(batch["batch_id"], f"confirm {batch['batch_id']}", permanent=True)
            for it in items:
                p = Path(it["path"])
                if p in expected_kept:
                    self.assertTrue(p.exists(), f"Non-Safe item was permanently deleted: {it}")
                else:
                    self.assertFalse(p.exists(), f"Safe item was NOT deleted: {it}")

    # --- Exhaustive state-space proof for .worktree/DerivedData slot classification ----------
    def test_exhaustive_slot_state_space(self):
        now = 10_000_000.0
        for kind in ("sim", "device", "CompilationCache.noindex", "wt-x", "tmp-1", "custom"):
            for wt_exists in (False, True):
                for idle in (False, True):
                    for busy in (False, True):
                        wt = self.tmp / f"s_{kind}_{wt_exists}_{idle}_{busy}" / ".worktree"
                        slot = wt / "DerivedData" / kind
                        slot.mkdir(parents=True)
                        if wt_exists and kind == "wt-x":
                            (wt / "x").mkdir()
                        ts = now - (10 * 86400 if idle else 60)
                        os.utime(slot, (ts, ts))
                        with patch("scripts.cleaner.slot_busy", return_value=busy):
                            risk, _ = c.classify_slot(slot, now=now)
                        if busy:
                            self.assertEqual(risk, c.REVIEW)
                        elif kind == "CompilationCache.noindex":
                            self.assertEqual(risk, c.SAFE)
                        elif kind in ("sim", "device"):
                            self.assertEqual(risk, c.REVIEW)
                        elif kind == "wt-x":
                            self.assertEqual(risk, c.REVIEW if wt_exists else c.SAFE)
                        else:
                            self.assertEqual(risk, c.SAFE if idle else c.REVIEW)

    # --- AI features: rotated_logs, version_keep, sub-session /private/tmp/claude-* ----------
    def test_ai_rotated_logs_keeps_active_and_deletes_rotated(self):
        logs = self.tmp / "t3_logs"
        logs.mkdir()
        active = logs / "server.trace.ndjson"
        rot1 = logs / "server.trace.ndjson.1"
        rot2 = logs / "old.log"
        lock = logs / ".lock"
        for f in (active, rot1, rot2, lock):
            f.write_bytes(b"x" * 4096)
        old = time.time() - 7200
        os.utime(rot2, (old, old))
        with patch("scripts.cleaner._open_files", return_value={str(active.resolve())}):
            found = {fp.name for fp, _ in c._rotated_log_files(logs, check_open=True)}
        self.assertEqual(found, {"server.trace.ndjson.1", "old.log"})

    def test_ai_version_keep_exempts_active_claude_and_newest_omp(self):
        vers = self.tmp / "versions"
        vers.mkdir()
        v1, v2 = vers / "2.1.331", vers / "2.1.337"
        v1.write_bytes(b"a" * 4096); v2.write_bytes(b"b" * 4096)
        link = self.tmp / ".local/bin/claude"
        link.parent.mkdir(parents=True)
        link.symlink_to(v2)
        with patch.object(c, "HOME", self.tmp):
            self.assertTrue(c._version_keep_exempt(v2, "claude"))
            self.assertFalse(c._version_keep_exempt(v1, "claude"))

        nat = self.tmp / "natives"
        (nat / "19.2.1").mkdir(parents=True); (nat / "19.3.0").mkdir(parents=True)
        self.assertTrue(c._version_keep_exempt(nat / "19.3.0", "newest_sibling"))
        self.assertFalse(c._version_keep_exempt(nat / "19.2.1", "newest_sibling"))

    def test_tmp_claude_subsession_granularity_and_lsof_guard(self):
        ftmp = self.tmp / "tmp"
        live_s = ftmp / "claude-501" / "s" / "live_sess"
        dead_s = ftmp / "claude-501" / "s" / "dead_sess"
        for s in (live_s, dead_s):
            s.mkdir(parents=True)
            (s / "rec.mov").write_bytes(b"x" * 4096)
            os.utime(s, (0, 0))
        with patch("scripts.cleaner.path_in_use", side_effect=lambda p: p.name == "live_sess"):
            items = c.scan_tmp(days=1, root=ftmp)
        self.assertEqual([Path(i["path"]).name for i in items], ["dead_sess"])
        self.assertEqual(items[0]["risk"], c.REVIEW)
        self.assertEqual(items[0]["category"], "tmp_agent_session")

    # --- Property test for bundle_id_of & orphan ownership -----------------------------------
    def test_bundle_id_and_ownership_properties(self):
        for _ in range(100):
            a, b, d = (_rand_name(self.rng, string.ascii_lowercase) for _ in range(3))
            if a == "com" and b == "apple":
                continue
            bid = f"{a}.{b}.{d}"
            self.assertEqual(c.bundle_id_of(bid), bid)
            self.assertEqual(c.bundle_id_of(f"ABCDE12345.{bid}"), bid)
            self.assertEqual(c.bundle_id_of(f"group.{bid}"), bid)
            self.assertEqual(c.bundle_id_of(f"{bid}.savedState"), bid)
            self.assertIsNone(c.bundle_id_of(f"com.apple.{b}.{d}"))
            with patch.object(c, "installed_bundle_ids", return_value={bid}), \
                 patch.object(c, "launch_job_ids", return_value=set()):
                self.assertTrue(c.installed_owner(bid))
                self.assertTrue(c.installed_owner(f"{bid}.helper"))
                self.assertTrue(c.installed_owner(f"{bid}.savedState"))

    # --- Native C engine equivalence properties (scan_tree, size_batch, paths_open_mask) -----
    def test_native_scan_tree_matches_python_walker_property(self):
        if c._load_native() is None:
            self.skipTest("native C helper unavailable")
        dir_choices = ["src", "lib", "pkg", ".build", "build", "node_modules", "Pods",
                       "TestResults", "foo.xcresult", "bar.xcarchive", "my-derived",
                       "Icons.xcassets", ".git", ".codex", ".asc", ".worktree"]
        for trial in range(15):
            root = self.tmp / f"tree_{trial}"
            root.mkdir()
            for i in range(6):
                proj = root / f"proj_{i}"
                proj.mkdir()
                for _ in range(self.rng.randint(2, 6)):
                    nm = self.rng.choice(dir_choices)
                    d = proj / nm
                    d.mkdir(exist_ok=True)
                    if nm == ".asc":
                        (d / "artifacts").mkdir(exist_ok=True)
                        (d / "artifacts" / "a.bin").write_bytes(b"x" * 16)
                    elif nm == ".worktree":
                        (d / "DerivedData" / "wt-gone").mkdir(parents=True, exist_ok=True)
                        (d / "DerivedData" / "wt-gone" / "f").write_bytes(b"y" * 16)
                    elif nm in ("src", "lib", "pkg"):
                        if self.rng.random() < 0.3:
                            (d / "Build" / "Products").mkdir(parents=True, exist_ok=True)
                            (d / "info.plist").write_text("x")
                        if self.rng.random() < 0.3:
                            (d / "app.ipa").write_bytes(b"z" * 32)
                    else:
                        (d / "f.bin").write_bytes(b"w" * 16)
                # Add a symlink dir that neither walker may follow
                sym = proj / "sym_build"
                if not sym.exists():
                    sym.symlink_to(root)
            with patch.object(c, "slot_busy", return_value=False):
                c_res = {(i["path"], i["category"], i["risk"]) for i in c.Scanner(root).scan()}
                with patch.object(c, "_load_native", return_value=None):
                    py_res = {(i["path"], i["category"], i["risk"]) for i in c.Scanner(root).scan()}
            self.assertEqual(c_res, py_res, f"C scan_tree diverged from Python walker on trial {trial}")

    def test_native_size_batch_hardlinks_and_multiroot_property(self):
        if c._load_native() is None:
            self.skipTest("native C helper unavailable")
        roots = []
        expected = {}
        for r in range(8):
            rd = self.tmp / f"sroot_{r}"
            rd.mkdir()
            roots.append(rd)
            inodes = set()
            tot = 0
            first_file = None
            for sub in range(4):
                sd = rd / f"sub_{sub}" / f"leaf_{sub}"
                sd.mkdir(parents=True)
                f = sd / "blob.bin"
                f.write_bytes(os.urandom(self.rng.randint(1, 32) * 1024))
                st = f.lstat()
                inodes.add(st.st_ino)
                tot += st.st_blocks * 512
                if first_file is None:
                    first_file = f
                else:
                    # Cross-subdirectory hardlink: must NEVER be double-counted across worker threads
                    hl = sd / "hardlink.bin"
                    os.link(first_file, hl)
                # Symlink to file: must count as 0
                (sd / "sym.bin").symlink_to(f)
            expected[rd] = tot
        got = c._size_many(roots)
        self.assertEqual(got, expected)

    def test_native_paths_open_mask_live_process(self):
        if c._load_native() is None:
            self.skipTest("native C helper unavailable")
        held_dir = self.tmp / "held_dir"
        idle_dir = self.tmp / "idle_dir"
        held_dir.mkdir(); idle_dir.mkdir()
        held_file = held_dir / "active.db"
        held_file.write_bytes(b"hello")
        proc = subprocess.Popen(
            [sys.executable, "-c",
             "import sys, time; f = open(sys.argv[1], 'rb'); print('READY', flush=True); time.sleep(30)",
             str(held_file)],
            stdout=subprocess.PIPE, text=True,
        )
        try:
            self.assertEqual(proc.stdout.readline().strip(), "READY")
            res = c._paths_in_use([held_dir, held_file, idle_dir])
            self.assertTrue(res[held_dir])
            self.assertTrue(res[held_file])
            self.assertFalse(res[idle_dir])
        finally:
            if proc.stdout:
                proc.stdout.close()
            proc.terminate()
            proc.wait(timeout=5)

    def test_ai_session_transcripts_aggregates_folder_and_preserves_memory(self):
        proj = self.tmp / ".claude/projects/demo-proj"
        mem = proj / "memory"
        mem.mkdir(parents=True)
        mem_file = mem / "MEMORY.md"
        mem_file.write_bytes(b"M" * 8192)
        s1 = proj / "sess1.jsonl"
        s2 = proj / "sess2.jsonl"
        s1.write_bytes(b"1" * 4096)
        s2.write_bytes(b"2" * 4096)
        sym = proj / "sym.jsonl"
        sym.symlink_to(mem_file)
        old = time.time() - 30 * 86400
        os.utime(s2, (old, old))

        # Whole project directory remains hard-protected against normal deletion
        target = next(t for t in c.CACHE_TARGETS if t["key"] == "claude_session_transcripts")
        patched_target = {**target, "path": str(self.tmp / ".claude/projects/*")}
        patched_ai_pats = [c._pat_parts(str(self.tmp / ".claude/projects/*/memory"))]
        with patch.object(c, "CACHE_TARGETS", [patched_target]), \
             patch.object(c, "AI_PROTECTED_PATTERNS", patched_ai_pats), \
             patch.object(c, "_SANC_CACHE", (None, None)):
            self.assertTrue(c.is_protected(mem_file))
            self.assertTrue(c._contains_hard_protected(proj))
            items = c.scan_caches(["ai-heavy"])
            self.assertEqual(len(items), 1)
            it = items[0]
            self.assertEqual(Path(it["path"]), proj)
            self.assertEqual(it["handler"], "session_transcripts")
            self.assertEqual(it["size_bytes"], s1.lstat().st_blocks * 512 + s2.lstat().st_blocks * 512)
            self.assertIn("2 file(s)", it["description"])
            self.assertIn("active", it["description"])

            bm = c.BatchManager(self.tmp)
            # Forged item without session_transcripts handler is refused as protected
            self.assertEqual(bm._revalidate({"path": str(proj), "category": "build_compiler_output", "risk": c.SAFE}), "protected")
            # Genuine session_transcripts item revalidates and removes ONLY .jsonl transcripts
            it["id"] = "ITEM-001"
            batch = bm.create_batch([it])
            trashed = []
            def fake_trash(fp):
                trashed.append(fp)
                fp.unlink()
                return True
            with patch.object(c, "builds_running", return_value=[]), \
                 patch.object(c, "apple_state_writers_running", return_value=[]), \
                 patch.object(c, "move_to_trash", side_effect=fake_trash):
                res = bm.execute_batch(batch["batch_id"], f"确认 {batch['batch_id']}")
            self.assertEqual(res["executed_items"][0]["status"], "trashed")
            self.assertEqual({p.name for p in trashed}, {"sess1.jsonl", "sess2.jsonl"})
            self.assertTrue(proj.exists())
            self.assertTrue(mem_file.exists())
            self.assertTrue(sym.is_symlink())

    def test_ai_wildcard_sqlite_protection_and_version_keep_non_semver(self):
        # Future schema versions of Codex & T3 SQLite DBs remain protected
        for p in (
            c.HOME / ".codex/state_6.sqlite",
            c.HOME / ".codex/state_99.sqlite-wal",
            c.HOME / ".codex/memories_3.sqlite",
            c.HOME / ".codex/memories_v2_7.sqlite-shm",
            c.HOME / ".t3/userdata/statev3.sqlite",
        ):
            self.assertTrue(c.is_protected(p), f"Future SQLite schema not protected: {p}")

        # Non-semver dirs (e.g. grammars) and dotfiles (.DS_Store) are exempt from version cleanup
        nat = self.tmp / "natives"
        for nm in ("19.2.1", "19.3.0", "grammars"):
            (nat / nm).mkdir(parents=True)
        ds = nat / ".DS_Store"
        ds.write_bytes(b"x")
        self.assertTrue(c._version_keep_exempt(nat / "19.3.0", "newest_sibling"))
        self.assertTrue(c._version_keep_exempt(nat / "grammars", "newest_sibling"))
        self.assertTrue(c._version_keep_exempt(ds, "claude"))
        self.assertFalse(c._version_keep_exempt(nat / "19.2.1", "newest_sibling"))

    def test_read_only_mode_writes_zero_files_and_reports_protected(self):
        empty_xdg = self.tmp / "xdg_cache"
        empty_xdg.mkdir()
        out_file = self.tmp / "should_not_exist.json"
        proj = self.tmp / "proj"
        (proj / ".claude").mkdir(parents=True)
        (proj / ".claude/settings.json").write_text("{}")
        env = {**os.environ, "XDG_CACHE_HOME": str(empty_xdg)}
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).parent.parent / "scripts/cleaner.py"),
             "scan", "--path", str(self.tmp), "--caches", "ai", "--read-only", "--output", str(out_file)],
            capture_output=True, text=True, env=env, check=True,
        )
        self.assertFalse(out_file.exists())
        self.assertEqual(list(empty_xdg.rglob("*")), [])
        self.assertIn("Protected AI Memory & Configs (Kept", proc.stdout)
        self.assertIn("Read-only mode: no scan data written.", proc.stdout)

    def test_sparkle_updater_guard_blocks_midflight_update(self):
        sp = self.tmp / "Caches/com.tencent.xinWeChat/org.sparkle-project.Sparkle"
        sp.mkdir(parents=True)
        payload = sp / "WeChat.dmg"
        payload.write_bytes(b"x" * 8192)
        target = {
            **next(t for t in c.CACHE_TARGETS if t["key"] == "sparkle_downloads"),
            "path": str(self.tmp / "Caches/*/org.sparkle-project.Sparkle"),
        }
        with patch.object(c, "CACHE_TARGETS", [target]), \
             patch.object(c, "is_protected", return_value=False), \
             patch.object(c, "installed_owner", return_value=True), \
             patch.object(c, "_proc_paths", return_value=[]):
            # Freshly written (<1h) -> Review at scan & skipped_updater_active at execute
            items = c.scan_caches(["apps"])
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["risk"], c.REVIEW)
            self.assertIn("updater active", items[0]["description"])
            bm = c.BatchManager(self.tmp)
            self.assertEqual(bm._revalidate(items[0]), "updater_active")

            # Make stale (>2h): becomes Safe and passes revalidation
            old = time.time() - 7200
            os.utime(payload, (old, old))
            os.utime(sp, (old, old))
            items2 = c.scan_caches(["apps"])
            self.assertEqual(items2[0]["risk"], c.SAFE)
            self.assertEqual(bm._revalidate(items2[0]), "")

            # Even when stale, running Autoupdate process blocks deletion
            with patch.object(c, "_proc_paths", return_value=[("Autoupdate", "/Sparkle/Autoupdate", "autoupdate")]):
                self.assertEqual(bm._revalidate(items2[0]), "updater_active")

    def test_device_support_recent_is_review_and_stale_is_safe(self):
        root = self.tmp / "iOS DeviceSupport"
        recent = root / "iPhone18,1 27.3 (24C5049f)"
        stale = root / "iPhone14,2 17.0 (21A329)"
        for d in (recent, stale):
            d.mkdir(parents=True)
            (d / "Symbols").write_bytes(b"s" * 4096)
        (root / ".DS_Store").write_bytes(b"d" * 16)
        old = time.time() - 60 * 86400
        os.utime(stale / "Symbols", (old, old))
        os.utime(stale, (old, old))
        target = {
            **next(t for t in c.CACHE_TARGETS if t["key"] == "xcode_device_support"),
            "path": str(root / "*"),
        }
        with patch.object(c, "CACHE_TARGETS", [target]), \
             patch.object(c, "is_protected", return_value=False):
            by_name = {Path(i["path"]).name: i for i in c.scan_caches(["apple"])}
        self.assertNotIn(".DS_Store", by_name)
        self.assertEqual(by_name[recent.name]["risk"], c.REVIEW)
        self.assertIn("recently used", by_name[recent.name]["description"])
        self.assertEqual(by_name[stale.name]["risk"], c.SAFE)

    def test_orphan_helper_suffixes_and_tool_owned_ids(self):
        with patch.object(c, "installed_bundle_ids", return_value={"com.vendor.desktop", "com.vendor.app"}), \
             patch.object(c, "launch_job_ids", return_value=set()):
            self.assertTrue(c.installed_owner("com.vendor.desktop-updater"))
            self.assertTrue(c.installed_owner("com.vendor.app-helper"))
            self.assertTrue(c.installed_owner("com.vendor.app-shipit"))
            self.assertTrue(c.installed_owner("com.openai.sky.CUAService"))
            self.assertTrue(c.installed_owner("com.openai.sky.CUAService.cli"))
            self.assertTrue(c.installed_owner("ABCDE12345.com.openai.sky.CUAService"))
            self.assertFalse(c.installed_owner("com.uninstalled.ghost-updater"))

    def test_prepare_category_filters_and_state_dir_self_cleanup(self):
        fake_state = self.tmp / "state"
        fake_state.mkdir()
        stale_batch = fake_state / "BATCH-DEADBEEF.json"
        stale_batch.write_text("{}")
        old = time.time() - 10 * 86400
        os.utime(stale_batch, (old, old))
        scan_json = fake_state / "scan-data.json"
        scan_json.write_text(json.dumps([
            {"id": "ITEM-001", "path": str(self.tmp / "a"), "category": "xcode_derived_data", "risk": c.SAFE, "size_bytes": 100, "size_human": "100 B"},
            {"id": "ITEM-002", "path": str(self.tmp / "b"), "category": "xcode_device_support", "risk": c.SAFE, "size_bytes": 200, "size_human": "200 B"},
            {"id": "ITEM-003", "path": str(self.tmp / "c"), "category": "t3_rotated_logs", "risk": c.SAFE, "size_bytes": 50, "size_human": "50 B"},
        ]))
        env = {**os.environ, "XDG_CACHE_HOME": str(self.tmp / "xdg")}
        (self.tmp / "xdg/dev-cache-cleaner").mkdir(parents=True)
        stale_b2 = self.tmp / "xdg/dev-cache-cleaner/BATCH-OLD00001.json"
        stale_b2.write_text("{}")
        os.utime(stale_b2, (old, old))
        p = subprocess.run(
            [sys.executable, str(Path(__file__).parent.parent / "scripts/cleaner.py"),
             "prepare", "--scan-data", str(scan_json), "--ids", "safe", "--exclude-category", "xcode_device_support"],
            capture_output=True, text=True, env=env, check=True,
        )
        self.assertIn("ITEM-001", p.stdout)
        self.assertIn("ITEM-003", p.stdout)
        self.assertNotIn("ITEM-002", p.stdout)
        # Stale >7d BATCH file in STATE_DIR was auto-pruned
        self.assertFalse(stale_b2.exists())

    def test_native_scan_tree_uses_python_rules_single_source_of_truth(self):
        if c._load_native() is None:
            self.skipTest("native C helper unavailable")
        root = self.tmp / "dyn_root"
        target = root / "proj" / "my_brand_new_cache_dir"
        target.mkdir(parents=True)
        (target / "a.bin").write_bytes(b"x" * 1024)
        new_rule = {"key": "custom_test_cache", "patterns": ["my_brand_new_cache_dir"], "risk": c.SAFE, "desc": "custom"}
        with patch.object(c, "RULES", c.RULES + [new_rule]), \
             patch.object(c, "_EXACT_DIR_RULES", {**c._EXACT_DIR_RULES, "my_brand_new_cache_dir": new_rule}), \
             patch.object(c, "_RULE_BY_KEY", {**c._RULE_BY_KEY, "custom_test_cache": new_rule}):
            items = c.Scanner(root).scan()
        self.assertEqual([Path(i["path"]).name for i in items], ["my_brand_new_cache_dir"])
        self.assertEqual(items[0]["category"], "custom_test_cache")

    def test_batch_move_to_trash_many_single_call_and_safe_argv(self):
        files = []
        for nm in ('log "1".ndjson', "log '2'.ndjson", "log 3.ndjson"):
            fp = self.tmp / nm
            fp.write_bytes(b"x")
            files.append(fp)
        with patch("scripts.cleaner.subprocess.run") as run:
            run.return_value.returncode = 0
            ok = c.move_to_trash_many(files)
        self.assertTrue(ok)
        self.assertEqual(run.call_count, 1)
        argv = run.call_args[0][0]
        self.assertEqual(argv[0], "osascript")
        # All 3 paths passed strictly as trailing argv elements, never interpolated into script body
        self.assertEqual(argv[-3:], [str(f.resolve()) for f in files])
        script_args = " ".join(argv[:-3])
        for f in files:
            self.assertNotIn(f.name, script_args)
        # Protected path in batch must raise PermissionError before invoking osascript
        with self.assertRaises(PermissionError):
            c.move_to_trash_many(files + [c.HOME / ".claude.json"])

    def test_updater_active_is_scoped_by_app(self):
        sp = self.tmp / "Caches/com.tencent.xinWeChat/org.sparkle-project.Sparkle"
        sp.mkdir(parents=True)
        old = time.time() - 7200
        os.utime(sp, (old, old))
        # Unrelated GoogleUpdater or Slack's Autoupdate must NOT falsely block WeChat's Sparkle cache
        with patch.object(c, "_proc_paths", return_value=[
            ("GoogleUpdater", "/Library/Google/GoogleUpdater", "googleupdater"),
            ("Autoupdate", "/Applications/Slack.app/Contents/Frameworks/Sparkle.framework/Autoupdate", "autoupdate"),
        ]):
            self.assertFalse(c.updater_active(sp))
        # WeChat's own Autoupdate DOES block WeChat's Sparkle cache
        with patch.object(c, "_proc_paths", return_value=[
            ("Autoupdate", "/Applications/WeChat.app/Contents/Frameworks/Sparkle.framework/Autoupdate", "autoupdate"),
        ]):
            self.assertTrue(c.updater_active(sp))


if __name__ == "__main__":
    unittest.main()

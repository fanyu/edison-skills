#!/usr/bin/env python3
"""Dev Cache Cleaner - fast, safe macOS cleaner for build, toolchain, app, and AI caches."""
import argparse
import ctypes
import hashlib
import json
import os
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from fnmatch import fnmatch
from pathlib import Path

HOME = Path.home()
DEV_ROOT = Path(os.environ.get("DEV_CACHE_CLEANER_ROOT", Path.home() / "Developer"))
TMP_ROOT = Path("/private/tmp")
GLOBAL_DERIVED = HOME / "Library/Developer/Xcode/DerivedData"
XCTEST_DEVICES = HOME / "Library/Developer/XCTestDevices"
SHARED_CAS = GLOBAL_DERIVED / "CompilationCache.noindex"
STATE_DIR = Path(os.environ.get("XDG_CACHE_HOME", HOME / ".cache")) / "dev-cache-cleaner"

_MB, _GB = 1024 ** 2, 1024 ** 3
SAFE, MODERATE, REVIEW = "Safe", "Moderate", "Review"
CAS_LIMIT_BYTES = 30 * _GB
ORPHAN_MIN_BYTES = _MB
ORPHAN_RECENT_DAYS = 3
TMP_STALE_DAYS = 7
SLOT_STALE_DAYS = 7
AI_ACTIVE_DAYS = 7
DEVICE_SUPPORT_RECENT_DAYS = 30
UPDATER_RECENT_SECS = 3600
BATCH_RETENTION_DAYS = 7

TMP_KEEP = {"cc-socks", ".*", "com.apple.*"}
TMP_AGENT_PREFIXES = {"claude-*", "codex-*", "cursor-*"}
WORKTREE_DIRS = {".worktree", ".worktrees"}
REUSABLE_SLOTS = {"sim", "device"}
AMBIGUOUS_NAMES = {"build", "out", "dist", "target"}
PRUNE_EXTS = (
    ".xcassets", ".imageset", ".colorset", ".appiconset", ".lproj",
    ".xcodeproj", ".xcworkspace", ".framework", ".xcframework",
)
ORPHAN_ROOTS = [
    HOME / "Library" / d for d in (
        "Application Support", "Caches", "Containers", "Group Containers",
        "HTTPStorages", "WebKit", "Saved Application State", "Logs",
    )
]
TOOL_OWNED_IDS = {"com.firebase.crashlytics.upload-symbols", "com.openai.sky.cuaservice"}
UPDATER_PROCESSES = ("Autoupdate", "Updater", "GoogleUpdater")
BLOCKING_PROCESSES = (
    "xcodebuild", "swift-build", "swift-frontend", "xctest",
    "SwiftCompiler", "clang", "ld", "swift-driver",
)
APPLE_STATE_WRITERS = ("Xcode", "Simulator", "launchd_sim", "CoreSimulatorService", "SourceKitService")
APPLE_STATE_PREFIXES = (
    "Library/Developer/Xcode",
    "Library/Developer/CoreSimulator",
    "Library/Developer/XCTestDevices",
    "Library/Caches/com.apple.dt.Xcode",
)
_READ_ONLY = False


def _resolve(p) -> Path:
    try:
        return Path(p).resolve()
    except Exception:
        return Path(p)


def _pat_parts(pattern: str) -> tuple:
    parts = Path(os.path.expanduser(pattern)).parts
    for i, part in enumerate(parts):
        if any(c in part for c in "*?["):
            return _resolve(Path(*parts[:i])).parts + parts[i:]
    return _resolve(Path(*parts)).parts


_P_SELF = {"/", "/Users", "/Volumes", "/Applications", str(HOME)}
_P_TREE = {
    "/System", "/Library", "/usr", "/bin", "/sbin", "/etc", "/opt",
    "/var", "/tmp", "/private", "/private/var", "/private/tmp", "/private/etc",
    *(str(HOME / d) for d in ("Desktop", "Documents", "Downloads", "Library", "Movies", "Music", "Pictures", "Public")),
}
PROTECTED_EXACT = {_resolve(p) for p in _P_SELF | _P_TREE} | {Path(p) for p in _P_SELF | _P_TREE}
PROTECTED_TREES = {_resolve(p) for p in _P_TREE} | {Path(p) for p in _P_TREE}
PROTECTED_NAMES = {
    ".git", ".gitignore", ".gitmodules", "Podfile", "Podfile.lock",
    "package.json", "CMakeLists.txt", "Makefile", "environment.toml", "environments",
    ".codex", ".claude", "CLAUDE.md", "AGENTS.md", "MEMORY.md",
}
PROTECTED_SUBTREE_NAMES = {".git", ".codex", ".claude"}

AI_PROTECTED_SPECS = (
    ("~/.claude/projects/*/memory", "Claude Code project memory"),
    ("~/.claude/CLAUDE.md", "Claude global instructions"),
    ("~/.claude/settings.json", "Claude settings"),
    ("~/.claude/skills", "Claude skills"),
    ("~/.claude/agents", "Claude custom agents"),
    ("~/.claude/hooks", "Claude hooks"),
    ("~/.claude/plugins", "Claude plugins"),
    ("~/.claude/profiles", "Claude profiles"),
    ("~/.claude.json", "Claude auth & account state"),
    ("~/.codex/config.toml", "Codex configuration"),
    ("~/.codex/AGENTS.md", "Codex global instructions"),
    ("~/.codex/auth.json", "Codex credentials"),
    ("~/.codex/memories", "Codex memory store"),
    ("~/.codex/memories*.sqlite*", "Codex memory database"),
    ("~/.codex/memories_v2", "Codex v2 memory store"),
    ("~/.codex/memories_v2*.sqlite*", "Codex v2 memory database"),
    ("~/.codex/skills", "Codex skills"),
    ("~/.codex/agents", "Codex custom agents"),
    ("~/.codex/rules", "Codex rules"),
    ("~/.codex/state_*.sqlite*", "Codex state database"),
    ("~/.t3/userdata/state*.sqlite*", "T3 Code state database"),
    ("~/.t3/userdata/settings.json", "T3 Code settings"),
    ("~/.t3/userdata/client-settings.json", "T3 Code client settings"),
    ("~/.t3/userdata/keybindings.json", "T3 Code keybindings"),
    ("~/.t3/userdata/secrets", "T3 Code secrets"),
    ("~/.agents", "Shared agent skills & config"),
    ("~/.omp/agent/memories", "Oh My Pi agent memory"),
)
AI_PROTECTED_PATTERNS = [_pat_parts(p) for p, _ in AI_PROTECTED_SPECS]

RULES = [
    {"key": k, "patterns": ps, "risk": r, "desc": d}
    for k, ps, r, d in (
        ("agent_asc_artifacts", [".asc/artifacts", ".asc/runs", ".asc/release"], SAFE, "ASC agent outputs"),
        ("agent_debug_logs", [".sc"], SAFE, "Superconductor debug logs"),
        ("build_compiler_output", [".build", "build", "DerivedData", "*DerivedData*", "*-derived", "*-Derived", "fastlane_build", "out", "dist", ".next", "target"], SAFE, "Compiler & DerivedData outputs"),
        ("xcode_test_results", ["TestResults", "*.xcresult"], SAFE, "Xcode test results"),
        ("build_packages", ["*.ipa"], SAFE, "Built app package"),
        ("build_archives", ["*.xcarchive"], MODERATE, "Xcode archive (dSYMs)"),
        ("pkg_dependencies", ["Pods", "node_modules", ".venv", "vendor"], MODERATE, "Package dependencies"),
        ("spm_checkouts", ["SourcePackages"], MODERATE, "Shared SPM checkouts"),
    )
]
DERIVED_RULE = {"key": "build_compiler_output", "risk": SAFE, "desc": "Xcode DerivedData (by contents)"}
_EXACT_DIR_RULES = {pat: r for r in RULES for pat in r["patterns"] if "/" not in pat and not any(c in pat for c in "*?[")}
_RULE_BY_KEY = {r["key"]: r for r in RULES}


def _build_targets() -> list:
    L, AS, C = "~/Library", "~/Library/Application Support", "~/Library/Caches"
    out = [
        {"group": g, "key": k, "path": p, "risk": r, "desc": d}
        for g, r, items in (
            ("apple", SAFE, (
                ("xcode_derived_data", f"{L}/Developer/Xcode/DerivedData/*", "Global Xcode DerivedData"),
                ("xcode_previews", f"{L}/Developer/Xcode/UserData/Previews", "SwiftUI previews"),
                ("xcode_caches", f"{C}/com.apple.dt.Xcode", "Xcode caches"),
                ("coresimulator_caches", f"{L}/Developer/CoreSimulator/Caches", "Simulator caches"),
                ("cocoapods_cache", f"{C}/CocoaPods", "CocoaPods cache"),
                ("carthage_cache", f"{C}/org.carthage.CarthageKit", "Carthage cache"),
                ("device_install_deltas", f"{L}/Containers/com.apple.CoreDevice.CoreDeviceService/Data/Library/Caches/AppInstallationBinaryDeltas", "Device install deltas"),
                ("xcodebuildmcp_workspaces", f"{L}/Developer/XcodeBuildMCP/workspaces", "XcodeBuildMCP workspaces"),
            )),
            ("apple", MODERATE, (
                ("swiftpm_cache", f"{C}/org.swift.swiftpm", "SPM download cache"),
                ("xcode_archives", f"{L}/Developer/Xcode/Archives", "Shipped archives + dSYMs"),
            )),
            ("node", SAFE, (("npm_cache", "~/.npm/_cacache", "npm cache"), ("yarn_cache", f"{C}/Yarn", "Yarn cache"))),
            ("node", MODERATE, (("pnpm_store", f"{L}/pnpm/store", "pnpm store"),)),
            ("python", SAFE, (("pip_cache", f"{C}/pip", "pip cache"), ("uv_cache", "~/.cache/uv", "uv cache"))),
            ("rust", SAFE, (("cargo_registry_cache", "~/.cargo/registry/cache", "Cargo cache"),)),
            ("go", SAFE, (("go_build_cache", f"{C}/go-build", "Go build cache"),)),
            ("go", MODERATE, (("go_mod_cache", "~/go/pkg/mod", "Go mod cache"),)),
            ("jvm", MODERATE, (("gradle_caches", "~/.gradle/caches", "Gradle caches"), ("maven_repository", "~/.m2/repository", "Maven repo"))),
            ("brew", SAFE, (("homebrew_cache", f"{C}/Homebrew", "Homebrew cache"),)),
            ("ai", SAFE, (
                ("claude_cli_cache", f"{C}/claude-cli-nodejs", "Claude CLI cache"),
                ("codex_tmp", "~/.codex/.tmp", "Codex temp"),
                ("codex_cache", "~/.codex/cache", "Codex catalog cache"),
                ("codex_plugin_cache", "~/.codex/plugins/cache", "Codex plugin cache"),
                ("codex_backups", "~/.codex/backups", "Codex backups"),
                ("codex_install_leftovers", "~/.cache/codex-runtimes/codex-runtime-install-*", "Codex install leftover"),
                ("omp_cache", "~/.omp/cache", "Oh My Pi cache"),
                ("omp_logs", "~/.omp/logs", "Oh My Pi logs"),
                ("magpie_bun_cache", "~/.cache/magpie/bun", "Magpie Bun cache"),
                ("magpie_calls_cache", "~/.cache/magpie/calls-*", "Magpie call cache"),
                ("github_copilot_cache", "~/.cache/github-copilot", "Copilot cache"),
                ("gemini_cli_cache", "~/.gemini/antigravity/cache", "Antigravity cache"),
                ("gemini_cli_logs", "~/.gemini/antigravity-cli/log", "Antigravity logs"),
            )),
            ("ai-heavy", MODERATE, (
                ("codex_primary_runtime", "~/.cache/codex-runtimes/codex-primary-runtime", "Codex primary runtime"),
                ("huggingface_cache", "~/.cache/huggingface", "HuggingFace model/dataset cache"),
            )),
            ("ai-heavy", REVIEW, (
                ("codex_generated_images", "~/.codex/generated_images", "Codex generated images"),
                ("codex_chatgpt_projects", "~/.codex/.chatgpt-projects", "Codex project assets"),
                ("omp_puppeteer", "~/.omp/puppeteer", "Oh My Pi Chrome"),
                ("omp_blobs", "~/.omp/agent/blobs", "Oh My Pi blobs"),
                ("ollama_models", "~/.ollama/models", "Ollama local model weights"),
                ("lmstudio_models", "~/.lmstudio/models", "LM Studio local model weights"),
            )),
        )
        for k, p, d in items
    ]
    out += [
        {"group": "apps", "key": k, "path": f"{AS}/*/{sub}", "risk": SAFE, "desc": f"Electron {sub}; login kept", "app_owned": True}
        for k, sub in (
            ("electron_cache", "Cache"),
            ("electron_code_cache", "Code Cache"),
            ("electron_gpu_cache", "GPUCache"),
            ("electron_sw_cache", "Service Worker/CacheStorage"),
            ("electron_dict_cache", "Shared Dictionary"),
            ("electron_dawn_cache", "GraphiteDawnCache"),
            ("electron_dawn_gpu_cache", "DawnGraphiteCache"),
            ("electron_webgpu_cache", "DawnWebGPUCache"),
        )
    ]
    out += [
        {"group": "ai", "key": f"{app.lower()}_{k}", "path": f"{AS}/{app}/{sub}", "risk": SAFE, "desc": f"{app} {sub}", **kw}
        for app in ("Cursor", "Windsurf")
        for k, sub, kw in (
            ("cached_data", "CachedData", {"app_owned": True}),
            ("cached_vsix", "CachedExtensionVSIXs", {"app_owned": True}),
            ("logs", "logs", {"handler": "rotated_logs"}),
        )
    ]
    out += [
        {"group": g, "key": k, "path": p, "risk": r, "desc": d, **kw}
        for g, k, p, r, d, kw in (
            ("apple", "xcode_device_support", f"{L}/Developer/Xcode/*DeviceSupport/*", SAFE, "Device symbols", {"recent_days": DEVICE_SUPPORT_RECENT_DAYS}),
            ("apple", "xctest_devices", f"{L}/Developer/XCTestDevices", SAFE, "Throwaway xcodebuild simulators", {"handler": "simctl", "threshold_bytes": 20 * _GB, "threshold_devices": 20}),
            ("apps", "sparkle_downloads", f"{C}/*/org.sparkle-project.Sparkle", SAFE, "Sparkle downloads", {"check_open": True, "updater_guard": True}),
            ("apps", "google_updater_crx", f"{AS}/Google/GoogleUpdater/crx_cache", SAFE, "GoogleUpdater cache", {"check_open": True, "updater_guard": True}),
            ("apps", "app_updater_caches", f"{C}/*-updater", SAFE, "App updater leftovers", {"check_open": True, "updater_guard": True}),
            ("apps", "app_update_downloads", f"{C}/*/Updates", SAFE, "App update cache", {"check_open": True, "updater_guard": True}),
            ("apps", "app_large_logs", f"{L}/Logs/*", REVIEW, "Large app logs (rotated only)", {"min_bytes": 50 * _MB, "handler": "rotated_logs"}),
            ("apps", "app_support_logs", f"{AS}/*/Log", REVIEW, "Large app support logs (rotated only)", {"min_bytes": 50 * _MB, "handler": "rotated_logs"}),
            ("apps", "user_caches", f"{C}/*", REVIEW, "Large app cache - quit app & verify no downloads", {"min_bytes": 500 * _MB, "dedupe_exact": True}),
            ("ai", "claude_old_versions", "~/.local/share/claude/versions/*", SAFE, "Old Claude CLI binary (active kept)", {"version_keep": "claude"}),
            ("ai", "omp_old_natives", "~/.omp/natives/*", SAFE, "Old Oh My Pi native binary (newest kept)", {"version_keep": "newest_sibling"}),
            ("ai", "codex_logs_db", "~/.codex/logs_*.sqlite*", SAFE, "Codex CLI log DB", {"check_open": True}),
            ("ai", "codex_sqlite_logs_db", "~/.codex/sqlite/logs_*.sqlite*", SAFE, "Codex sqlite log DB", {"check_open": True}),
            ("ai", "t3_rotated_logs", "~/.t3/userdata/logs", SAFE, "T3 Code rotated logs (active kept)", {"handler": "rotated_logs"}),
            ("ai", "t3_acp_logs", "~/.t3/userdata/providers/*/*/antigravity-acp/log", SAFE, "T3 ACP rotated logs", {"handler": "rotated_logs"}),
            ("ai-heavy", "claude_cowork_vm", f"{AS}/Claude/vm_bundles", MODERATE, "Claude Cowork VM image", {"app_owned": True}),
            ("ai-heavy", "claude_session_transcripts", "~/.claude/projects/*", REVIEW, "Claude session transcripts (memory/ protected)", {"handler": "session_transcripts", "activity_days": AI_ACTIVE_DAYS}),
            ("ai-heavy", "codex_thread_history", "~/.codex/thread_history_*.sqlite*", REVIEW, "Codex thread history DB", {"check_open": True, "activity_days": AI_ACTIVE_DAYS}),
            ("ai-heavy", "codex_sessions", "~/.codex/sessions", REVIEW, "Codex sessions", {"activity_days": AI_ACTIVE_DAYS}),
            ("ai-heavy", "omp_sessions", "~/.omp/agent/sessions", REVIEW, "Oh My Pi sessions (memories/ protected)", {"activity_days": AI_ACTIVE_DAYS}),
            ("ai-heavy", "user_dotcache_large", "~/.cache/*", REVIEW, "Large ~/.cache entry - verify tool before deleting", {"min_bytes": 200 * _MB, "dedupe_exact": True}),
        )
    ]
    return out


CACHE_TARGETS = _build_targets()
CACHE_GROUPS = sorted({t["group"] for t in CACHE_TARGETS})
_SANC_CACHE = (None, None)


def _matches_parts(parts: tuple, pat: tuple, allow_desc: bool = True) -> bool:
    if (len(parts) < len(pat)) if allow_desc else (len(parts) != len(pat)):
        return False
    for a, b in zip(parts, pat):
        if a != b and not (("*" in b or "?" in b or "[" in b) and fnmatch(a, b)):
            return False
    return True


def _sanctioned(resolved: Path) -> bool:
    global _SANC_CACHE
    key = (id(CACHE_TARGETS), len(CACHE_TARGETS))
    if _SANC_CACHE[0] != key:
        base = [(TMP_ROOT / "*").parts, (Path("/tmp") / "*").parts, (_resolve(tempfile.gettempdir()) / "*").parts]
        # Never sanction container directories whose handler only removes specific child files (e.g. session_transcripts).
        targets = [_pat_parts(t["path"]) for t in CACHE_TARGETS if t.get("handler") != "session_transcripts"]
        targets.append(_pat_parts("~/.claude/projects/*/*.jsonl"))
        _SANC_CACHE = (key, base + targets)
    parts = resolved.parts
    return any(_matches_parts(parts, pat, True) for pat in _SANC_CACHE[1])


def bundle_id_of(name: str):
    key = name[:-11] if name.endswith(".savedState") else name
    parts = key.split(".")
    if len(parts) >= 3 and len(parts[0]) == 10 and parts[0].isalnum() and parts[0].isupper():
        parts = parts[1:]
    if parts and parts[0] in ("group", "groups", "systemgroup"):
        parts = parts[1:]
    if len(parts) < 3 or not all(parts) or " " in key:
        return None
    bid = ".".join(parts)
    return None if bid.lower().startswith("com.apple.") else bid


def orphan_shaped(resolved: Path) -> bool:
    roots = {_resolve(r) for r in ORPHAN_ROOTS} | set(ORPHAN_ROOTS)
    return resolved.parent in roots and bundle_id_of(resolved.name) is not None


def is_protected(path: Path, resolved: Path = None) -> bool:
    resolved = _resolve(path) if resolved is None else resolved
    cas = _resolve(SHARED_CAS)
    if Path(path) in PROTECTED_EXACT or resolved in PROTECTED_EXACT or resolved == cas or cas in resolved.parents:
        return True
    parts = resolved.parts
    if ".git" in parts or any(_matches_parts(parts, pat, True) for pat in AI_PROTECTED_PATTERNS):
        return True
    sanc = _sanctioned(resolved)
    if not sanc and (resolved.name in PROTECTED_NAMES or any(p in PROTECTED_SUBTREE_NAMES for p in parts[:-1])):
        return True
    return any(parent in PROTECTED_TREES for parent in resolved.parents) and not (sanc or orphan_shaped(resolved))


def _contains_hard_protected(path: Path) -> bool:
    rp, cas = _resolve(path), _resolve(SHARED_CAS)
    if rp == cas or cas.is_relative_to(rp):
        return True
    return any(
        len(rp.parts) <= len(pat) and all(a == b or fnmatch(a, b) or fnmatch(b, a) for a, b in zip(rp.parts, pat))
        for pat in AI_PROTECTED_PATTERNS
    )


# --- Native macOS C Engine: work-stealing getattrlistbulk sizer/scanner + parallel libproc --
_C_HELPER = r"""#include <fcntl.h>
#include <libproc.h>
#include <pthread.h>
#include <pthread/qos.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/attr.h>
#include <sys/stat.h>
#include <sys/vnode.h>
#include <unistd.h>
typedef struct { uint64_t *k; size_t cap, n; pthread_mutex_t mu; } Set;
static int set_add(Set *s, uint64_t id) {
    if (!id) return 1;
    if (s->n * 2 >= s->cap) { size_t nc = s->cap ? s->cap * 2 : 256; uint64_t *nk = calloc(nc, 8); if (!nk) return 1; for (size_t i = 0; i < s->cap; i++) if (s->k[i]) { size_t j = (s->k[i] * 11400714819323198485ULL) & (nc - 1); while (nk[j]) j = (j + 1) & (nc - 1); nk[j] = s->k[i]; } free(s->k); s->k = nk; s->cap = nc; }
    size_t j = (id * 11400714819323198485ULL) & (s->cap - 1); while (s->k[j]) { if (s->k[j] == id) return 0; j = (j + 1) & (s->cap - 1); } s->k[j] = id; s->n++; return 1; }
static int opt_nt(int req) { long c = sysconf(_SC_NPROCESSORS_ONLN); int cap = (c > 0 && c < 6) ? (int)c : 6; return (req > 0 && req < cap) ? req : cap; }
static void run_qos(int nt, void *(*fn)(void *), void *arg) {
    pthread_t th[16]; pthread_attr_t a; pthread_attr_init(&a); pthread_attr_set_qos_class_np(&a, QOS_CLASS_USER_INTERACTIVE, 0);
    for (int i = 0; i < nt; i++) pthread_create(&th[i], &a, fn, arg); pthread_attr_destroy(&a); for (int i = 0; i < nt; i++) pthread_join(th[i], NULL); }
typedef struct { int ridx; dev_t rdev; char *path, *name; } Job;
typedef struct { uint64_t fid; int64_t alloc; } HL;
typedef struct { Job *q; size_t qcap, qh, qt; int active, waiting, nt, done; pthread_mutex_t mu, omu; pthread_cond_t cv; int64_t *totals; Set *sets; char *out; size_t olen, ocap; } Pool;
static void q_push(Pool *p, Job t) {
    if (p->qt == p->qcap) { size_t rem = p->qt - p->qh; if (p->qh > 0 && rem * 2 < p->qcap) { memmove(p->q, p->q + p->qh, rem * sizeof(Job)); p->qh = 0; p->qt = rem; } else { size_t nc = p->qcap ? p->qcap * 2 : 512; Job *nq = malloc(nc * sizeof(Job)); if (!nq) { free(t.path); return; } if (rem) memcpy(nq, p->q + p->qh, rem * sizeof(Job)); free(p->q); p->q = nq; p->qh = 0; p->qt = rem; p->qcap = nc; } }
    p->q[p->qt++] = t; }
static int q_pop(Pool *p, Job *out) {
    pthread_mutex_lock(&p->mu); p->waiting++;
    while (p->qh == p->qt && !p->done) { if (p->active == 0) { p->done = 1; pthread_cond_broadcast(&p->cv); break; } pthread_cond_wait(&p->cv, &p->mu); }
    p->waiting--; if (p->qh == p->qt) { pthread_mutex_unlock(&p->mu); return 0; } *out = p->q[p->qh++]; p->active++; pthread_mutex_unlock(&p->mu); return 1; }
static void q_offload(Pool *p, Job *lstk, size_t *ln) {
    if (*ln > 1 && (__atomic_load_n(&p->waiting, __ATOMIC_RELAXED) > 0 || __atomic_load_n(&p->qt, __ATOMIC_RELAXED) - __atomic_load_n(&p->qh, __ATOMIC_RELAXED) < (size_t)(p->nt * 2))) {
        pthread_mutex_lock(&p->mu); size_t sh = *ln / 2; for (size_t i = 0; i < sh; i++) q_push(p, lstk[--(*ln)]); if (p->waiting > 0) pthread_cond_broadcast(&p->cv); pthread_mutex_unlock(&p->mu); } }
static void q_done_one(Pool *p) { pthread_mutex_lock(&p->mu); p->active--; if (p->qh == p->qt && p->active == 0) { p->done = 1; pthread_cond_broadcast(&p->cv); } pthread_mutex_unlock(&p->mu); }
static char *join_p(const char *d, size_t dl, const char *nm, size_t nl) { char *ch = malloc(dl + nl + 2); if (!ch) return NULL; if (dl) memcpy(ch, d, dl); ch[dl] = '/'; memcpy(ch + dl + 1, nm, nl + 1); return ch; }

static void *size_worker(void *arg) {
    Pool *pool = (Pool *)arg; const size_t BSZ = 256 * 1024; char *buf = malloc(BSZ); size_t lcap = 64, ln = 0, hcap = 64; Job *lstk = malloc(lcap * sizeof(Job)); HL *hls = malloc(hcap * sizeof(HL));
    struct attrlist al = {ATTR_BIT_MAP_COUNT, 0, ATTR_CMN_RETURNED_ATTRS|ATTR_CMN_NAME|ATTR_CMN_OBJTYPE|ATTR_CMN_FILEID, 0, 0, ATTR_FILE_LINKCOUNT|ATTR_FILE_ALLOCSIZE, 0};
    if (!buf || !lstk || !hls) { free(buf); free(lstk); free(hls); return NULL; }
    Job cur;
    while (ln > 0 ? (cur = lstk[--ln], 1) : q_pop(pool, &cur)) {
        for (;;) {
            int fd = open(cur.path, O_RDONLY|O_DIRECTORY|O_NOFOLLOW); struct stat dst; int64_t lsum = 0; size_t hn = 0;
            if (fd >= 0 && fstat(fd, &dst) == 0 && dst.st_dev == cur.rdev) {
                int cnt; size_t dl = strlen(cur.path); if (dl == 1 && cur.path[0] == '/') dl = 0;
                while ((cnt = getattrlistbulk(fd, &al, buf, BSZ, FSOPT_NOFOLLOW)) > 0) for (char *p = buf; cnt--; p += *(uint32_t *)p) {
                    attribute_set_t ret = *(attribute_set_t *)(p + 4); char *q = p + 4 + sizeof(attribute_set_t); const char *nm = NULL;
                    if (ret.commonattr & ATTR_CMN_NAME) { nm = q + ((attrreference_t *)q)->attr_dataoffset; q += sizeof(attrreference_t); }
                    uint32_t ot = (ret.commonattr & ATTR_CMN_OBJTYPE) ? *(uint32_t *)q : 0; if (ret.commonattr & ATTR_CMN_OBJTYPE) q += 4;
                    uint64_t fid = (ret.commonattr & ATTR_CMN_FILEID) ? *(uint64_t *)q : 0; if (ret.commonattr & ATTR_CMN_FILEID) q += 8;
                    if (ot == VREG) { uint32_t nl = (ret.fileattr & ATTR_FILE_LINKCOUNT) ? *(uint32_t *)q : 1; if (ret.fileattr & ATTR_FILE_LINKCOUNT) q += 4; if (ret.fileattr & ATTR_FILE_ALLOCSIZE) { int64_t a = *(int64_t *)q; if (nl <= 1) lsum += a; else { if (hn == hcap) { HL *nh = realloc(hls, hcap * 2 * sizeof(HL)); if (!nh) continue; hls = nh; hcap *= 2; } hls[hn++] = (HL){fid, a}; } } }
                    else if (ot == VDIR && nm && nm[0]) { char *ch = join_p(cur.path, dl, nm, strlen(nm)); if (ch) { if (ln == lcap) { Job *nt = realloc(lstk, lcap * 2 * sizeof(Job)); if (!nt) { free(ch); continue; } lstk = nt; lcap *= 2; } lstk[ln++] = (Job){cur.ridx, cur.rdev, ch, NULL}; } }
                }
            }
            if (fd >= 0) close(fd); free(cur.path);
            if (hn > 0) { Set *s = &pool->sets[cur.ridx]; pthread_mutex_lock(&s->mu); for (size_t i = 0; i < hn; i++) if (set_add(s, hls[i].fid)) lsum += hls[i].alloc; pthread_mutex_unlock(&s->mu); }
            if (lsum) __atomic_fetch_add(&pool->totals[cur.ridx], lsum, __ATOMIC_RELAXED);
            q_offload(pool, lstk, &ln); if (ln > 0) cur = lstk[--ln]; else { q_done_one(pool); break; }
        }
    }
    free(buf); free(lstk); free(hls); return NULL; }
void size_batch(const char **roots, int nroots, int64_t *out, int max_threads) {
    if (nroots <= 0) return; memset(out, 0, (size_t)nroots * 8);
    Pool pool = {0}; pool.totals = out; pool.sets = calloc((size_t)nroots, sizeof(Set));
    for (int i = 0; i < nroots; i++) pthread_mutex_init(&pool.sets[i].mu, NULL);
    pthread_mutex_init(&pool.mu, NULL); pthread_cond_init(&pool.cv, NULL);
    for (int i = 0; i < nroots; i++) { struct stat st; if (lstat(roots[i], &st) != 0 || S_ISLNK(st.st_mode)) continue; if (!S_ISDIR(st.st_mode)) { out[i] = (int64_t)st.st_blocks * 512; continue; } char *cp = strdup(roots[i]); if (cp) q_push(&pool, (Job){i, st.st_dev, cp, NULL}); }
    if (pool.qt > 0) { pool.nt = opt_nt(max_threads); run_qos(pool.nt, size_worker, &pool); }
    for (int i = 0; i < nroots; i++) { free(pool.sets[i].k); pthread_mutex_destroy(&pool.sets[i].mu); }
    free(pool.sets); free(pool.q); pthread_mutex_destroy(&pool.mu); pthread_cond_destroy(&pool.cv); }

typedef struct {
    const char **prune, **prot, **exact, **suf, **sub, **pairs, **wt;
    int n_prune, n_prot, n_exact, n_suf, n_sub, n_pairs, n_wt;
} ScanCfg;
static int ew(const char *s, size_t sl, const char *f, size_t fl) { return sl >= fl && !memcmp(s + sl - fl, f, fl); }
static int is_prune(const ScanCfg *c, const char *s, size_t l) { for (int i = 0; i < c->n_prune; i++) if (ew(s, l, c->prune[i], strlen(c->prune[i]))) return 1; return 0; }
static int is_prot(const ScanCfg *c, const char *s) { for (int i = 0; i < c->n_prot; i++) if (!strcmp(s, c->prot[i])) return 1; return 0; }
static int is_wt_dir(const ScanCfg *c, const char *s) { for (int i = 0; i < c->n_wt; i++) if (!strcmp(s, c->wt[i])) return 1; return 0; }
static int match_dir(const ScanCfg *c, const char *s, size_t l, const char *par) {
    for (int i = 0; i < c->n_exact; i++) if (!strcmp(s, c->exact[i])) return 1;
    for (int i = 0; i < c->n_suf; i++) if (ew(s, l, c->suf[i], strlen(c->suf[i]))) return 1;
    for (int i = 0; i < c->n_sub; i++) if (strstr(s, c->sub[i])) return 1;
    size_t pl = strlen(par);
    for (int i = 0; i < c->n_pairs; i++) { const char *pr = c->pairs[i]; if (!strncmp(pr, par, pl) && pr[pl] == '/' && !strcmp(pr + pl + 1, s)) return 1; }
    return 0; }
static int is_dir_at(int dfd, const char *r) { struct stat st; return fstatat(dfd, r, &st, 0) == 0 && S_ISDIR(st.st_mode); }
static int ex_at(int dfd, const char *r) { struct stat st; return fstatat(dfd, r, &st, 0) == 0; }
static int looks_dd(int dfd) { return (is_dir_at(dfd, "Build/Products") || is_dir_at(dfd, "Build/Intermediates.noindex")) && (ex_at(dfd, "info.plist") || ex_at(dfd, "Logs") || ex_at(dfd, "ModuleCache.noindex") || ex_at(dfd, "SourcePackages")); }
static void emit_hit(Pool *p, char tag, const char *path) {
    size_t pl = strlen(path), need = pl + 3; pthread_mutex_lock(&p->omu);
    if (p->olen + need > p->ocap) { size_t nc = p->ocap ? p->ocap * 2 : 4096; while (nc < p->olen + need) nc *= 2; char *no = realloc(p->out, nc); if (!no) { pthread_mutex_unlock(&p->omu); return; } p->out = no; p->ocap = nc; }
    p->out[p->olen++] = tag; p->out[p->olen++] = '\t'; memcpy(p->out + p->olen, path, pl); p->olen += pl; p->out[p->olen++] = '\n'; pthread_mutex_unlock(&p->omu); }
typedef struct { Pool *pool; const ScanCfg *cfg; } ScanArg;
static void *scan_worker(void *arg) {
    ScanArg *sa = (ScanArg *)arg; Pool *pool = sa->pool; const ScanCfg *cfg = sa->cfg;
    const size_t BSZ = 256 * 1024; char *buf = malloc(BSZ); size_t lcap = 64, ln = 0; Job *lstk = malloc(lcap * sizeof(Job));
    struct attrlist al = {ATTR_BIT_MAP_COUNT, 0, ATTR_CMN_RETURNED_ATTRS|ATTR_CMN_NAME|ATTR_CMN_OBJTYPE, 0, 0, 0, 0};
    if (!buf || !lstk) { free(buf); free(lstk); return NULL; }
    Job cur;
    while (ln > 0 ? (cur = lstk[--ln], 1) : q_pop(pool, &cur)) {
        for (;;) {
            int fd = open(cur.path, O_RDONLY|O_DIRECTORY|O_NOFOLLOW);
            if (fd >= 0) {
                int cnt, is_dd = 0, is_wt = is_wt_dir(cfg, cur.name);
                size_t dl = strlen(cur.path), sub0 = ln, en = 0, ecap = 0; if (dl == 1 && cur.path[0] == '/') dl = 0; char *et = NULL, **ep = NULL;
                while (!is_dd && (cnt = getattrlistbulk(fd, &al, buf, BSZ, FSOPT_NOFOLLOW)) > 0) for (char *p = buf; cnt--; p += *(uint32_t *)p) {
                    attribute_set_t ret = *(attribute_set_t *)(p + 4); char *q = p + 4 + sizeof(attribute_set_t); const char *nm = NULL;
                    if (ret.commonattr & ATTR_CMN_NAME) { nm = q + ((attrreference_t *)q)->attr_dataoffset; q += sizeof(attrreference_t); }
                    uint32_t ot = (ret.commonattr & ATTR_CMN_OBJTYPE) ? *(uint32_t *)q : 0; if (!nm || !nm[0] || !strcmp(nm, ".git")) continue; size_t nl = strlen(nm);
                    if (ot == VDIR) {
                        if (!strcmp(nm, "Build") && looks_dd(fd)) { is_dd = 1; break; }
                        if (is_prune(cfg, nm, nl) || is_prot(cfg, nm)) continue;
                        char *ch = join_p(cur.path, dl, nm, nl); if (!ch) continue;
                        char tag = (is_wt && !strcmp(nm, "DerivedData")) ? 'S' : (match_dir(cfg, nm, nl, cur.name) ? 'C' : 0);
                        if (tag) { if (en == ecap) { size_t nc = ecap ? ecap * 2 : 8; char *nt = realloc(et, nc), **np = realloc(ep, nc * sizeof(char *)); if (!nt || !np) { free(ch); continue; } et = nt; ep = np; ecap = nc; } et[en] = tag; ep[en++] = ch; }
                        else { if (ln == lcap) { Job *ns = realloc(lstk, lcap * 2 * sizeof(Job)); if (!ns) { free(ch); continue; } lstk = ns; lcap *= 2; } lstk[ln++] = (Job){0, 0, ch, ch + dl + 1}; }
                    } else if (ot == VREG && ew(nm, nl, ".ipa", 4)) {
                        char *ch = join_p(cur.path, dl, nm, nl); if (!ch) continue;
                        if (en == ecap) { size_t nc = ecap ? ecap * 2 : 8; char *nt = realloc(et, nc), **np = realloc(ep, nc * sizeof(char *)); if (!nt || !np) { free(ch); continue; } et = nt; ep = np; ecap = nc; } et[en] = 'F'; ep[en++] = ch;
                    }
                }
                close(fd);
                if (is_dd) { emit_hit(pool, 'D', cur.path); for (size_t i = sub0; i < ln; i++) free(lstk[i].path); ln = sub0; for (size_t i = 0; i < en; i++) free(ep[i]); }
                else { for (size_t i = 0; i < en; i++) { emit_hit(pool, et[i], ep[i]); free(ep[i]); } }
                free(et); free(ep);
            }
            free(cur.path); q_offload(pool, lstk, &ln); if (ln > 0) cur = lstk[--ln]; else { q_done_one(pool); break; }
        }
    }
    free(buf); free(lstk); return NULL; }
char *scan_tree(const char **roots, int nroots, int max_threads,
                const char **prune, int n_prune, const char **prot, int n_prot,
                const char **exact, int n_exact, const char **suf, int n_suf,
                const char **sub, int n_sub, const char **pairs, int n_pairs,
                const char **wt, int n_wt) {
    Pool pool = {0}; pthread_mutex_init(&pool.mu, NULL); pthread_mutex_init(&pool.omu, NULL); pthread_cond_init(&pool.cv, NULL);
    ScanCfg cfg = {prune, prot, exact, suf, sub, pairs, wt, n_prune, n_prot, n_exact, n_suf, n_sub, n_pairs, n_wt};
    ScanArg sa = {&pool, &cfg};
    for (int i = 0; i < nroots; i++) { char *cp = strdup(roots[i]); if (cp) { char *sl = strrchr(cp, '/'); q_push(&pool, (Job){0, 0, cp, sl ? sl + 1 : cp}); } }
    if (pool.qt > 0) { pool.nt = opt_nt(max_threads); run_qos(pool.nt, scan_worker, &sa); }
    if (!pool.out) pool.out = strdup(""); else { if (pool.olen == pool.ocap) pool.out = realloc(pool.out, pool.ocap + 1); if (pool.out) pool.out[pool.olen] = '\0'; }
    free(pool.q); pthread_mutex_destroy(&pool.mu); pthread_mutex_destroy(&pool.omu); pthread_cond_destroy(&pool.cv); return pool.out; }
void free_buf(void *p) { free(p); }

static pid_t *all_pids(int *on) { int n = proc_listallpids(NULL, 0); if (n <= 0) return NULL; pid_t *p = malloc(sizeof(pid_t) * (size_t)(n + 64)); if (p) *on = proc_listallpids(p, (int)(sizeof(pid_t) * (size_t)(n + 64))); return p; }
int list_proc_paths(char *out, int sz) { int n = 0, pos = 0; pid_t me = getpid(), *pids = all_pids(&n); if (!pids) return 0; char pb[PROC_PIDPATHINFO_MAXSIZE]; for (int i = 0; i < n; i++) if (pids[i] > 0 && pids[i] != me) { int l = proc_pidpath(pids[i], pb, sizeof(pb)); if (l > 0 && pos + l + 2 < sz) { memcpy(out + pos, pb, (size_t)l); out[pos + l] = '\n'; pos += l + 1; } } free(pids); return pos; }
typedef struct { pid_t *pids; int s, e; pid_t me; const char **pres; size_t *plens; int count; uint8_t *flags; int *rem; } OpenJob;
static void chk_vp(const char *vp, const char **pres, size_t *plens, int count, uint8_t *flags, int *rem) {
    for (int k = 0; k < count; k++) if (!__atomic_load_n(&flags[k], __ATOMIC_RELAXED)) { size_t pl = plens[k]; if (!strncmp(vp, pres[k], pl) && (!vp[pl] || vp[pl] == '/')) if (!__atomic_exchange_n(&flags[k], 1, __ATOMIC_RELAXED)) __atomic_sub_fetch(rem, 1, __ATOMIC_RELAXED); } }
static void *open_worker(void *arg) {
    OpenJob *j = (OpenJob *)arg;
    for (int i = j->s; i < j->e && __atomic_load_n(j->rem, __ATOMIC_RELAXED) > 0; i++) {
        pid_t pid = j->pids[i]; if (pid <= 0 || pid == j->me) continue;
        struct proc_vnodepathinfo vpi; if (proc_pidinfo(pid, PROC_PIDVNODEPATHINFO, 0, &vpi, sizeof(vpi)) == (int)sizeof(vpi)) chk_vp(vpi.pvi_cdir.vip_path, j->pres, j->plens, j->count, j->flags, j->rem);
        int sz = proc_pidinfo(pid, PROC_PIDLISTFDS, 0, NULL, 0); if (sz <= 0) continue; struct proc_fdinfo *fds = malloc((size_t)sz); if (!fds) continue;
        int nf = proc_pidinfo(pid, PROC_PIDLISTFDS, 0, fds, sz) / (int)sizeof(struct proc_fdinfo);
        for (int f = 0; f < nf && __atomic_load_n(j->rem, __ATOMIC_RELAXED) > 0; f++) if (fds[f].proc_fdtype == PROX_FDTYPE_VNODE) { struct vnode_fdinfowithpath vi; if (proc_pidfdinfo(pid, fds[f].proc_fd, PROC_PIDFDVNODEPATHINFO, &vi, sizeof(vi)) > 0) chk_vp(vi.pvip.vip_path, j->pres, j->plens, j->count, j->flags, j->rem); }
        free(fds); }
    return NULL; }
void paths_open_mask(const char **pres, int count, uint8_t *flags) {
    if (count <= 0) return; memset(flags, 0, (size_t)count); int n = 0; pid_t *pids = all_pids(&n); if (!pids || n <= 0) { free(pids); return; }
    size_t *plens = malloc(sizeof(size_t) * (size_t)count); if (!plens) { free(pids); return; } for (int k = 0; k < count; k++) plens[k] = strlen(pres[k]);
    int rem = count, nt = n < 8 ? n : 8, chunk = (n + nt - 1) / nt; pid_t me = getpid(); pthread_t th[8]; OpenJob jobs[8];
    for (int i = 0; i < nt; i++) { int s = i * chunk, e = s + chunk > n ? n : s + chunk; jobs[i] = (OpenJob){pids, s, e, me, pres, plens, count, flags, &rem}; pthread_create(&th[i], NULL, open_worker, &jobs[i]); }
    for (int i = 0; i < nt; i++) pthread_join(th[i], NULL); free(plens); free(pids); }"""

_NATIVE = False
_TTL_CACHES = {}
_LOCKS = {k: threading.Lock() for k in ("nat", "proc", "args", "lsof", "apps")}


def _load_native():
    global _NATIVE
    if _NATIVE is not False:
        return _NATIVE
    with _LOCKS["nat"]:
        if _NATIVE is not False:
            return _NATIVE
        _NATIVE = None
        if sys.platform != "darwin":
            return None
        try:
            tag = hashlib.sha256(_C_HELPER.encode()).hexdigest()[:10]
            so = STATE_DIR / f"native-{tag}.dylib"
            if not so.exists() and not _READ_ONLY:
                STATE_DIR.mkdir(parents=True, exist_ok=True)
                src = STATE_DIR / f"native-{tag}.c"
                tmp = STATE_DIR / f"native-{tag}.{os.getpid()}.dylib"
                src.write_text(_C_HELPER)
                if subprocess.run(["cc", "-O3", "-shared", "-fPIC", "-pthread", str(src), "-o", str(tmp)], capture_output=True).returncode == 0:
                    os.replace(tmp, so)
                src.unlink(missing_ok=True)
                tmp.unlink(missing_ok=True)
            if not _READ_ONLY and STATE_DIR.is_dir():
                for old in STATE_DIR.iterdir():
                    if old != so and old.suffix == ".dylib" and old.name.startswith(("native-", "sizer-")):
                        old.unlink(missing_ok=True)
            if so.exists():
                lib = ctypes.CDLL(str(so))
                cp = ctypes.POINTER(ctypes.c_char_p)
                sigs = (
                    (lib.size_batch, [cp, ctypes.c_int, ctypes.POINTER(ctypes.c_int64), ctypes.c_int], None),
                    (lib.scan_tree, [cp, ctypes.c_int, ctypes.c_int, cp, ctypes.c_int, cp, ctypes.c_int, cp, ctypes.c_int, cp, ctypes.c_int, cp, ctypes.c_int, cp, ctypes.c_int, cp, ctypes.c_int], ctypes.c_void_p),
                    (lib.free_buf, [ctypes.c_void_p], None),
                    (lib.list_proc_paths, [ctypes.c_char_p, ctypes.c_int], ctypes.c_int),
                    (lib.paths_open_mask, [cp, ctypes.c_int, ctypes.POINTER(ctypes.c_uint8)], None),
                )
                for fn, a, r in sigs:
                    fn.argtypes, fn.restype = a, r
                _NATIVE = lib
        except Exception:
            _NATIVE = None
        return _NATIVE


def _size_priority(p: Path) -> int:
    s = str(p)
    if "CompilationCache" in s or "Claude/Cache" in s:
        return 0
    if "DerivedData" in s or "DeviceSupport" in s or "SourcePackages" in s or "/Cache" in s:
        return 1
    return 2


def get_dir_size(path: Path) -> int:
    if (lib := _load_native()) is not None:
        arr = (ctypes.c_char_p * 1)(os.fsencode(path))
        out = (ctypes.c_int64 * 1)()
        lib.size_batch(arr, 1, out, 6)
        return int(out[0])
    try:
        st = os.lstat(path)
        if os.path.islink(path):
            return 0
        if os.path.isdir(path):
            out = subprocess.run(["du", "-skx", str(path)], capture_output=True, text=True).stdout.split()
            return int(out[0]) * 1024 if out else 0
        return st.st_blocks * 512
    except OSError:
        return 0


def _size_many(paths: list) -> dict:
    uniq = sorted(dict.fromkeys(paths), key=_size_priority)
    if not uniq:
        return {}
    if (lib := _load_native()) is not None:
        n = len(uniq)
        arr = (ctypes.c_char_p * n)(*[os.fsencode(p) for p in uniq])
        out = (ctypes.c_int64 * n)()
        lib.size_batch(arr, n, out, 6)
        return {p: int(out[i]) for i, p in enumerate(uniq)}
    if len(uniq) == 1:
        return {uniq[0]: get_dir_size(uniq[0])}
    with ThreadPoolExecutor(max_workers=min(6, len(uniq))) as ex:
        return dict(zip(uniq, ex.map(get_dir_size, uniq)))


def format_size(size_bytes: int) -> str:
    size = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0:
            return f"{size:.2f} {unit}"
        size /= 1024.0
    return f"{size:.2f} PB"


# --- Process, open-file, matching & slot helpers --------------------------------------------
_NON_ALNUM = re.compile(r"[^a-z0-9]")


def _ttl_get(key: str, fn, ttl: float = 10.0):
    now, cur = time.monotonic(), _TTL_CACHES.get(key)
    if cur and now - cur[0] < ttl:
        return cur[1]
    with _LOCKS[key]:
        if (cur := _TTL_CACHES.get(key)) and now - cur[0] < ttl:
            return cur[1]
        val = fn()
        _TTL_CACHES[key] = (now, val)
        return val


def _proc_paths() -> list:
    def _fetch():
        if (lib := _load_native()) is not None:
            buf = ctypes.create_string_buffer(262144)
            n = lib.list_proc_paths(buf, 262144)
            rows = [(os.path.basename(l), l) for l in buf.raw[:n].decode("utf-8", "replace").splitlines() if l]
        else:
            out = subprocess.run(["ps", "-axo", "pid=,comm=,args="], capture_output=True).stdout.decode("utf-8", "replace")
            rows = [
                (os.path.basename(p[1]), p[2] if len(p) == 3 else p[1])
                for l in out.splitlines()
                if len(p := l.strip().split(None, 2)) >= 2 and p[0] != str(os.getpid())
            ]
        return [(c, p, _NON_ALNUM.sub("", c.lower())) for c, p in rows]
    return _ttl_get("proc", _fetch)


def _ps_args() -> list:
    def _fetch():
        out = subprocess.run(["ps", "-axo", "pid=,args="], capture_output=True).stdout.decode("utf-8", "replace")
        return [p[1] for l in out.splitlines() if len(p := l.strip().split(None, 1)) == 2 and p[0] != str(os.getpid())]
    return _ttl_get("args", _fetch)


def _open_files() -> set:
    def _fetch():
        out = subprocess.run(["lsof", "-nP", "-Fn", "-d", "cwd,txt,0-999"], capture_output=True).stdout.decode("utf-8", "replace")
        return {l[1:] for l in out.splitlines() if l.startswith("n/")}
    return _ttl_get("lsof", _fetch)


def _paths_in_use(paths: list) -> dict:
    uniq = list(dict.fromkeys(paths))
    if not uniq:
        return {}
    if path_in_use is not _default_path_in_use:
        return {p: path_in_use(p) for p in uniq}
    if (lib := _load_native()) is not None:
        n = len(uniq)
        arr = (ctypes.c_char_p * n)(*[os.fsencode(_resolve(p)) for p in uniq])
        flags = (ctypes.c_uint8 * n)()
        lib.paths_open_mask(arr, n, flags)
        return {p: bool(flags[i]) for i, p in enumerate(uniq)}
    opens = _open_files()
    return {p: any(op == (rp := str(_resolve(p))) or op.startswith(rp + "/") for op in opens) for p in uniq}


def _default_path_in_use(path: Path) -> bool:
    return _paths_in_use([path])[path]


path_in_use = _default_path_in_use


def builds_running() -> list:
    comms = {c for c, _, _ in _proc_paths()}
    return [n for n in BLOCKING_PROCESSES if n in comms]


def apple_state_writers_running() -> list:
    comms = {c for c, _, _ in _proc_paths()}
    return [n for n in APPLE_STATE_WRITERS if n in comms]


def _c_str_arr(items):
    enc = [s.encode("utf-8") for s in items]
    return (ctypes.c_char_p * len(enc))(*enc), len(enc)


def _scan_rule_args() -> tuple:
    exact, suf, sub, pairs = [], [], [], []
    for r in RULES:
        if r["key"] == "build_packages":
            continue
        for pat in r["patterns"]:
            if "/" in pat:
                pairs.append(pat)
            elif pat.startswith("*") and pat.endswith("*") and len(pat) > 2:
                sub.append(pat[1:-1])
            elif pat.startswith("*") and "*" not in pat[1:]:
                suf.append(pat[1:])
            elif not any(ch in pat for ch in "*?["):
                exact.append(pat)
    return (
        *_c_str_arr(PRUNE_EXTS),
        *_c_str_arr(PROTECTED_NAMES),
        *_c_str_arr(exact),
        *_c_str_arr(suf),
        *_c_str_arr(sub),
        *_c_str_arr(pairs),
        *_c_str_arr(WORKTREE_DIRS),
    )


def updater_active(path: Path) -> bool:
    last = _latest_mtime(path)
    if last and time.time() - last < UPDATER_RECENT_SECS:
        return True
    s_low = str(path).lower()
    hint = _NON_ALNUM.sub("", path.parent.name.lower() if path.name in ("org.sparkle-project.Sparkle", "Updates", "crx_cache") else _HELPER_SUFFIX_RE.sub("", path.name.lower()))
    if "googleupdater" in s_low:
        hint = "google"
    for comm, proc_path, _ in _proc_paths():
        if comm not in UPDATER_PROCESSES:
            continue
        if comm == "GoogleUpdater":
            if "google" in s_low:
                return True
            continue
        # Scoped match: skip updaters clearly belonging to an unrelated .app bundle.
        m = re.search(r"/([^/]+)\.app/", proc_path)
        if m and hint and len(hint) >= 4:
            app_norm = _NON_ALNUM.sub("", m.group(1).lower())
            if app_norm and app_norm not in hint and hint not in app_norm:
                continue
        return True
    return False


def touches_apple_state(path: Path) -> bool:
    try:
        return str(_resolve(path).relative_to(_resolve(HOME))).startswith(APPLE_STATE_PREFIXES)
    except ValueError:
        return False


def app_name_for(path: Path) -> str:
    try:
        return path.relative_to(HOME / "Library/Application Support").parts[0]
    except ValueError:
        return path.name


def app_running(name: str) -> bool:
    needle = f"/{name}.app/"
    key = re.sub(r"[-_ ]?v\d+$", "", _NON_ALNUM.sub("", name.lower()))
    return any(
        needle in p or (len(key) >= 4 and (f"/{name}" in p or key in nc))
        for _, p, nc in _proc_paths()
    )


def slot_busy(slot: Path) -> bool:
    s = str(slot)
    return any(s in a for a in _ps_args())


def match_rule(name: str, is_dir: bool = True, parent: str = ""):
    if not is_dir:
        return _RULE_BY_KEY["build_packages"] if name.endswith(".ipa") else None
    if (exact := _EXACT_DIR_RULES.get(name)) is not None:
        return exact
    if parent == ".asc" and name in ("artifacts", "runs", "release"):
        return _RULE_BY_KEY["agent_asc_artifacts"]
    if "DerivedData" in name or name.endswith(("-derived", "-Derived")):
        return _RULE_BY_KEY["build_compiler_output"]
    if name.endswith(".xcresult"):
        return _RULE_BY_KEY["xcode_test_results"]
    if name.endswith(".xcarchive"):
        return _RULE_BY_KEY["build_archives"]
    return None


def looks_like_derived_data(path: Path) -> bool:
    p = str(path)
    b = p + "/Build"
    return (
        os.path.isdir(b)
        and (os.path.isdir(b + "/Products") or os.path.isdir(b + "/Intermediates.noindex"))
        and any(os.path.exists(p + "/" + m) for m in ("info.plist", "Logs", "ModuleCache.noindex", "SourcePackages"))
    )


def git_ignored(path: Path):
    rc = subprocess.run(["git", "-C", str(path.parent), "check-ignore", "-q", str(path)], capture_output=True).returncode
    return True if rc == 0 else (False if rc == 1 else None)


def classify(path: Path, rule: dict):
    if path.name not in AMBIGUOUS_NAMES:
        return rule["risk"], rule["desc"]
    ign = git_ignored(path)
    if ign is True:
        return rule["risk"], f"{rule['desc']} (git-ignored)"
    return REVIEW, f"Generic name `{path.name}` - {'not git-ignored' if ign is False else 'not in git'}"


def make_item(path: Path, key: str, risk: str, desc: str, size: int = None) -> dict:
    size = get_dir_size(path) if size is None else size
    return {
        "id": "",
        "path": str(path),
        "category": key,
        "risk": risk,
        "description": desc,
        "size_bytes": size,
        "size_human": format_size(size),
    }


def is_slot_root(path: Path) -> bool:
    return path.name == "DerivedData" and path.parent.name in WORKTREE_DIRS


def classify_slot(slot: Path, now: float = None, days: int = SLOT_STALE_DAYS):
    now = time.time() if now is None else now
    name = slot.name
    last = max((p.stat().st_mtime for p in (slot, slot / "info.plist", slot / "Logs/Build", slot / "Logs/Test") if p.exists()), default=0)
    stamp = time.strftime("%Y-%m-%d", time.localtime(last)) if last else "unknown"
    idle = bool(last and now - last > days * 86400)
    if slot_busy(slot):
        return REVIEW, f"Slot `{name}` in use"
    if name == "CompilationCache.noindex":
        return SAFE, "Private CAS"
    if name in REUSABLE_SLOTS:
        return REVIEW, f"Reusable `{name}` slot, last used {stamp}"
    if name.startswith("wt-"):
        if (slot.parent.parent / name[3:]).is_dir():
            return REVIEW, f"Live worktree slot `{name[3:]}`, used {stamp}"
        return SAFE, f"Orphaned worktree slot `{name[3:]}`"
    return (SAFE, f"Idle slot `{name}` since {stamp}") if idle else (REVIEW, f"Recent slot `{name}` used {stamp}")


def scan_slots(slot_root: Path, days: int = SLOT_STALE_DAYS) -> list:
    entries = [e for e in sorted(slot_root.iterdir()) if e.is_dir() and not e.is_symlink() and not is_protected(e)]
    sizes = _size_many(entries)
    return [make_item(e, "derived_data_slot", *classify_slot(e, days=days), sizes[e]) for e in entries]


def _format_cas_note(sz: int) -> str:
    if sz > CAS_LIMIT_BYTES:
        return f"> NOTE: shared CAS {SHARED_CAS} is {format_size(sz)} (limit {format_size(CAS_LIMIT_BYTES)}).\n"
    return ""


def shared_cas_note() -> str:
    return _format_cas_note(get_dir_size(SHARED_CAS) if SHARED_CAS.is_dir() else 0)


_ROTATED_RE = re.compile(r"(\.(ndjson|log)\.\d+|\.(gz|zip|old|hot))$", re.I)


def _rotated_log_files(root: Path, check_open: bool = False) -> list:
    if not root.is_dir():
        return []
    open_set = _open_files() if check_open else set()
    cutoff = time.time() - 3600
    found = []
    for cur, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != "cache"]
        for f in files:
            if f.endswith(".lock"):
                continue
            fp = Path(cur) / f
            try:
                st = fp.lstat()
                if (
                    not os.path.islink(fp)
                    and (_ROTATED_RE.search(f) or st.st_mtime < cutoff)
                    and (not check_open or str(_resolve(fp)) not in open_set)
                ):
                    found.append((fp, st.st_blocks * 512))
            except OSError:
                pass
    return found


def _session_transcript_files(proj_dir: Path, check_open: bool = False) -> tuple:
    """Return ([(path, size_bytes), ...], max_mtime) for .jsonl transcripts inside a Claude project dir, never touching memory/."""
    if not proj_dir.is_dir():
        return [], 0.0
    found, newest = [], 0.0
    try:
        with os.scandir(proj_dir) as it:
            for e in it:
                if e.name == "memory" or not e.name.endswith(".jsonl") or e.is_symlink():
                    continue
                if e.is_file(follow_symlinks=False):
                    st = e.stat(follow_symlinks=False)
                    fp = Path(e.path)
                    if not is_protected(fp):
                        found.append((fp, st.st_blocks * 512))
                        if st.st_mtime > newest:
                            newest = st.st_mtime
    except OSError:
        return [], 0.0
    if check_open and found:
        open_map = _paths_in_use([fp for fp, _ in found])
        found = [(fp, sz) for fp, sz in found if not open_map.get(fp)]
    return found, newest


def _latest_mtime(path: Path) -> float:
    best = 0.0
    if (st := _try_stat(path)) is not None:
        best = st.st_mtime
    if path.is_dir() and not path.is_symlink():
        try:
            with os.scandir(path) as it:
                for e in it:
                    try:
                        m = e.stat(follow_symlinks=False).st_mtime
                        if m > best:
                            best = m
                    except OSError:
                        pass
        except OSError:
            pass
    return best


def _activity_note(mtime: float, active_days: int) -> str:
    if not mtime:
        return ""
    age_days = max(0.0, (time.time() - mtime) / 86400.0)
    stamp = time.strftime("%Y-%m-%d", time.localtime(mtime))
    if age_days <= active_days:
        return f" - active ({stamp}, keep while working)"
    return f" - idle {int(age_days)}d (last {stamp})"


_SEMVER_RE = re.compile(r"^v?\d+(?:\.\d+)+")


def _version_keep_exempt(path: Path, mode: str) -> bool:
    if path.name.startswith("."):
        return True
    if mode == "claude":
        active = _resolve(HOME / ".local/bin/claude")
        if _resolve(path) == active:
            return True
        if not active.exists():
            sibs = [p for p in path.parent.iterdir() if not p.name.startswith(".")]
            return bool(sibs) and path == max(sibs, key=lambda p: p.stat().st_mtime)
        return False
    if mode == "newest_sibling":
        if not _SEMVER_RE.match(path.name):
            return True
        sibs = [p for p in path.parent.iterdir() if p.is_dir() and _SEMVER_RE.match(p.name)]
        return bool(sibs) and path == max(sibs, key=lambda p: tuple(int(x) for x in re.findall(r"\d+", p.name)) or (0,))
    return False


def _expand_glob(pattern: str, dir_cache: dict) -> list:
    parts = Path(os.path.expanduser(pattern)).parts
    cur = [Path(parts[0])]
    for part in parts[1:]:
        nxt = []
        if any(ch in part for ch in "*?["):
            for base in cur:
                bs = str(base)
                if (ents := dir_cache.get(bs)) is None:
                    try:
                        ents = sorted(os.listdir(bs))
                    except OSError:
                        ents = []
                    dir_cache[bs] = ents
                nxt.extend(base / nm for nm in ents if fnmatch(nm, part))
        else:
            nxt.extend(p for base in cur if (p := base / part).exists())
        cur = nxt
        if not cur:
            break
    return cur


# --- Scanners, Protected AI Inventory & Orphan Discovery ------------------------------------
class Scanner:
    def __init__(self, root_path: Path):
        self.root_path = root_path.resolve()

    def _step(self, cur_str: str, cur_name: str, check_prot: bool) -> tuple:
        cands, slots, subdirs = [], [], []
        try:
            with os.scandir(cur_str) as it:
                for e in it:
                    name = e.name
                    if name == ".git":
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if name == "Build" and looks_like_derived_data(Path(cur_str)):
                            return [(Path(cur_str), DERIVED_RULE, True)], [], []
                        if name.endswith(PRUNE_EXTS) or name in PROTECTED_NAMES or ((check_prot or e.is_symlink()) and is_protected(Path(e.path))):
                            continue
                        if name == "DerivedData" and cur_name in WORKTREE_DIRS:
                            slots.append(Path(e.path))
                            continue
                        rule = match_rule(name, True, cur_name)
                        if rule:
                            cands.append((Path(e.path), rule, True))
                        else:
                            subdirs.append((e.path, name))
                    elif name.endswith(".ipa") and not e.is_symlink() and not (check_prot and is_protected(Path(e.path))):
                        cands.append((Path(e.path), _RULE_BY_KEY["build_packages"], False))
        except OSError:
            pass
        return cands, slots, subdirs

    def _discover(self) -> tuple:
        rp = self.root_path
        if is_slot_root(rp) and not is_protected(rp):
            entries = [e for e in sorted(rp.iterdir()) if e.is_dir() and not e.is_symlink() and not is_protected(e)]
            return [], entries, False
        rr = match_rule(rp.name) or (DERIVED_RULE if looks_like_derived_data(rp) else None)
        if rr and not is_protected(rp) and rp.is_dir():
            return [(rp, rr, True)], [], True
        if is_protected(rp) and rp not in PROTECTED_EXACT:
            return [], [], False
        cands, slot_roots, lvl1 = self._step(str(rp), rp.name, True)
        if lvl1:
            if (lib := _load_native()) is not None and not _contains_hard_protected(rp):
                arr = (ctypes.c_char_p * len(lvl1))(*[os.fsencode(ds) for ds, _ in lvl1])
                if (ptr := lib.scan_tree(arr, len(lvl1), 6, *_scan_rule_args())):
                    raw = ctypes.string_at(ptr).decode("utf-8", "replace")
                    lib.free_buf(ptr)
                    for line in raw.splitlines():
                        tag, ps = line.split("\t", 1)
                        p = Path(ps)
                        if is_protected(p):
                            continue
                        if tag == "S":
                            slot_roots.append(p)
                        elif tag == "D":
                            cands.append((p, DERIVED_RULE, True))
                        elif tag == "F":
                            cands.append((p, _RULE_BY_KEY["build_packages"], False))
                        elif (r := match_rule(p.name, True, p.parent.name)):
                            cands.append((p, r, True))
            else:
                in_prot = rp in PROTECTED_TREES or any(p in PROTECTED_TREES for p in rp.parents)
                stk = list(lvl1)
                while stk:
                    c, s, sub = self._step(*stk.pop(), in_prot)
                    cands.extend(c)
                    slot_roots.extend(s)
                    stk.extend(sub)
        slot_entries = [
            e for sr in slot_roots for e in sorted(sr.iterdir())
            if e.is_dir() and not e.is_symlink() and not is_protected(e)
        ]
        return cands, slot_entries, False

    def _assemble(self, cands: list, slot_entries: list, single: bool, sizes: dict, cls_list: list = None) -> list:
        if cls_list is None:
            cls_list = [classify(p, r) if is_d else (r["risk"], r["desc"]) for p, r, is_d in cands]
        items = [make_item(p, r["key"], rk, ds, sizes[p]) for (p, r, _), (rk, ds) in zip(cands, cls_list)]
        items.extend(make_item(e, "derived_data_slot", *classify_slot(e), sizes[e]) for e in slot_entries)
        return items if single else self._numbered(items)

    def scan(self):
        cands, slot_entries, single = self._discover()
        if not cands and not slot_entries:
            return []
        with ThreadPoolExecutor(max_workers=6) as ex:
            f_sz = ex.submit(_size_many, [p for p, _, _ in cands] + slot_entries)
            f_ps = ex.submit(_ps_args) if slot_entries else None
            cls = list(ex.map(lambda x: classify(x[0], x[1]) if x[2] else (x[1]["risk"], x[1]["desc"]), cands))
            sizes = f_sz.result()
            if f_ps:
                f_ps.result()
        return self._assemble(cands, slot_entries, single, sizes, cls)

    @staticmethod
    def _numbered(items):
        return [{**it, "id": f"ITEM-{n:03d}"} for n, it in enumerate(items, 1)]


def _try_stat(p: Path):
    try:
        return p.lstat()
    except OSError:
        return None


def _sub_run(cmd: list, text: bool = False):
    return subprocess.run(cmd, capture_output=True, text=text)


def _discover_tmp(days: int = TMP_STALE_DAYS, root: Path = TMP_ROOT) -> tuple:
    if not root.is_dir():
        return [], [], [], []
    art_items, stale_cands, agent_cands = [], [], []
    cutoff, uid = time.time() - days * 86400, os.getuid()
    for entry in sorted(root.iterdir()):
        if any(fnmatch(entry.name, k) for k in TMP_KEEP):
            continue
        st = _try_stat(entry)
        if not st or st.st_uid != uid:
            continue
        if any(fnmatch(entry.name, pat) for pat in TMP_AGENT_PREFIXES):
            sub = entry / "s"
            targets = sorted(sub.iterdir()) if sub.is_dir() and not sub.is_symlink() else [entry]
            agent_cands.extend(t for t in targets if (ts := _try_stat(t)) and ts.st_mtime <= cutoff)
        elif entry.is_dir() and not entry.is_symlink() and (arts := Scanner(entry).scan()):
            art_items.extend({**a, "category": "tmp_build_artifact", "description": f"{a['description']} (in /private/tmp)"} for a in arts)
        elif st.st_mtime <= cutoff:
            stale_cands.append((entry, st))
    return art_items, agent_cands, stale_cands, list(agent_cands) + [e for e, _ in stale_cands if e.is_dir()]


def _assemble_tmp(art_items, agent_cands, stale_cands, sizes, open_map, days: int) -> list:
    items = list(art_items)
    items.extend(
        make_item(t, "tmp_agent_session", REVIEW, f"Agent session scratch idle >{days}d - verify gone", sizes[t])
        for t in agent_cands if not open_map.get(t)
    )
    items.extend(
        make_item(e, "tmp_stale", REVIEW, f"Unrecognised /private/tmp entry, idle >{days}d", sizes[e] if e.is_dir() else st.st_blocks * 512)
        for e, st in stale_cands
    )
    return items


def scan_tmp(days: int = TMP_STALE_DAYS, root: Path = TMP_ROOT) -> list:
    art, ac, sc, _ = _discover_tmp(days, root)
    open_map = _paths_in_use(ac) if ac else {}
    live_sp = [t for t in ac if not open_map.get(t)] + [e for e, _ in sc if e.is_dir()]
    return _assemble_tmp(art, ac, sc, _size_many(live_sp), open_map, days)


def scan_global_derived() -> list:
    if not GLOBAL_DERIVED.is_dir():
        return []
    kids = [c for c in sorted(GLOBAL_DERIVED.iterdir()) if c != SHARED_CAS and c.is_dir() and not c.is_symlink() and not is_protected(c)]
    sizes = _size_many(kids)
    return [make_item(c, "xcode_derived_data", SAFE, "Global Xcode DerivedData", sizes[c]) for c in kids if sizes[c] > 0]


def _discover_caches(groups: list) -> tuple:
    cands, special_cands, seen_exact, dcache = [], [], set(), {}
    for t in (t for t in CACHE_TARGETS if t["group"] in groups):
        handler = t.get("handler")
        for m in _expand_glob(t["path"], dcache):
            rp = _resolve(m)
            if handler != "session_transcripts" and is_protected(m, rp):
                continue
            if not m.exists() or m.name == ".DS_Store" or m == SHARED_CAS or rp == _resolve(STATE_DIR):
                continue
            if t.get("dedupe_exact") and rp in seen_exact:
                continue
            if t.get("version_keep") and _version_keep_exempt(m, t["version_keep"]):
                continue
            if bundle_id_of(m.name) and m.parent.name == "Caches" and not installed_owner(m.name):
                continue
            seen_exact.add(rp)
            if handler in ("rotated_logs", "session_transcripts"):
                special_cands.append((t, m))
            else:
                cands.append((t, m))
    return cands, special_cands


def _eval_special_caches(special_cands: list) -> list:
    if not special_cands:
        return []
    def _one(pair):
        t, m = pair
        h = t.get("handler")
        if h == "rotated_logs":
            rot = _rotated_log_files(m, False)
            sz = sum(s for _, s in rot)
            if sz > 0 and sz >= t.get("min_bytes", 0):
                return {**make_item(m, t["key"], t["risk"], f"[{t['group']}] {t['desc']} ({len(rot)} rotated)", sz), "handler": h}
        elif h == "session_transcripts":
            files, newest = _session_transcript_files(m, False)
            sz = sum(s for _, s in files)
            if sz > 0 and sz >= t.get("min_bytes", 0):
                note = _activity_note(newest, t["activity_days"]) if t.get("activity_days") else ""
                return {**make_item(m, t["key"], t["risk"], f"[{t['group']}] {t['desc']} ({len(files)} file(s)){note}", sz), "handler": h}
        return None
    with ThreadPoolExecutor(max_workers=min(4, len(special_cands))) as ex:
        return [it for it in ex.map(_one, special_cands) if it is not None]


def _assemble_caches(cands: list, special_items: list, sizes: dict, open_map: dict) -> list:
    items = list(special_items)
    for t, m in cands:
        sz = sizes[m]
        if sz <= 0 or sz < t.get("min_bytes", 0):
            continue
        desc = f"[{t['group']}] {t['desc']}"
        if t.get("activity_days"):
            desc += _activity_note(_latest_mtime(m), t["activity_days"])
        it = {**make_item(m, t["key"], t["risk"], desc, sz), **({"handler": t["handler"]} if t.get("handler") else {})}
        if t.get("recent_days"):
            last = _latest_mtime(m)
            if last and (time.time() - last) <= t["recent_days"] * 86400:
                stamp = time.strftime("%Y-%m-%d", time.localtime(last))
                it["risk"] = REVIEW
                it["description"] += f" - recently used ({stamp}, keep active device)"
        if t.get("app_owned") and app_running(app_name_for(m)):
            it["risk"], it["description"] = REVIEW, it["description"] + f" - {app_name_for(m)} is running"
        elif open_map.get(m):
            it["risk"], it["description"] = REVIEW, it["description"] + " - open by a running process"
        elif t.get("updater_guard") and updater_active(m):
            it["risk"], it["description"] = REVIEW, it["description"] + " - updater active or recently modified"
        if t.get("threshold_bytes"):
            devs = len(list(m.glob("*/device.plist")))
            it["description"] += f" - {devs} device(s); APFS clones share blocks"
            if sz < t["threshold_bytes"] and devs <= t.get("threshold_devices", 0):
                it["risk"] = REVIEW
        items.append(it)
    return items


def scan_caches(groups: list) -> list:
    if not groups:
        return []
    cands, special_cands = _discover_caches(groups)
    open_cands = [m for t, m in cands if t.get("check_open")]
    with ThreadPoolExecutor(max_workers=3) as ex:
        f_sz = ex.submit(_size_many, [m for _, m in cands])
        f_op = ex.submit(_paths_in_use, open_cands) if open_cands else None
        f_sp = ex.submit(_eval_special_caches, special_cands) if special_cands else None
        sizes = f_sz.result()
        open_map = f_op.result() if f_op else {}
        special_items = f_sp.result() if f_sp else []
    return _assemble_caches(cands, special_items, sizes, open_map)


def _discover_protected_ai(project_roots: list = None) -> list:
    """Discover existing hard-protected AI memory & config paths for read-only reporting (never queued)."""
    dcache, seen, found = {}, set(), []
    for pat, label in AI_PROTECTED_SPECS:
        for m in _expand_glob(pat, dcache):
            rp = _resolve(m)
            if rp not in seen and m.exists():
                seen.add(rp)
                found.append((m, label))
    for root in (project_roots or []):
        if not root.is_dir():
            continue
        for pat, label in (
            ("*/.claude", "Project Claude config"),
            ("*/.codex", "Project Codex config"),
            ("*/*/.claude", "Project Claude config"),
            ("*/*/.codex", "Project Codex config"),
        ):
            for m in _expand_glob(str(root / pat), dcache):
                rp = _resolve(m)
                if rp not in seen and m.exists():
                    seen.add(rp)
                    found.append((m, label))
    return found


def scan_protected_ai(project_roots: list = None, sizes: dict = None) -> list:
    entries = _discover_protected_ai(project_roots)
    if not entries:
        return []
    sz_map = _size_many([p for p, _ in entries]) if sizes is None else sizes
    rows = [
        {"path": str(p), "reason": reason, "size_bytes": sz_map.get(p, 0), "size_human": format_size(sz_map.get(p, 0))}
        for p, reason in entries
    ]
    return sorted(rows, key=lambda r: r["size_bytes"], reverse=True)


_INSTALLED = _LAUNCH_JOBS = None
_OWNER_CACHE = (None, None, None, None, frozenset(), frozenset())


def electron_names(app: Path) -> set:
    try:
        with open(app / "Contents/Resources/app.asar", "rb") as f:
            h = f.read(16)
            hs, jl = struct.unpack("<I", h[4:8])[0], struct.unpack("<I", h[12:16])[0]
            ent = json.loads(f.read(jl))["files"]["package.json"]
            f.seek(8 + hs + int(ent["offset"]))
            pkg = json.loads(f.read(ent["size"]))
        return {n.lower() for n in (pkg.get("name"), pkg.get("productName"), (pkg.get("build") or {}).get("appId")) if isinstance(n, str) and n}
    except Exception:
        return set()


def app_owner_ids(app: Path) -> set:
    sub_exts = (
        ("MacOS", ".app"), ("SharedSupport", ".app"), ("Helpers", ".app"), ("Frameworks", ".app"),
        ("Library/LoginItems", ".app"), ("Library/Helpers", ".app"), ("XPCServices", ".xpc"), ("PlugIns", ".appex"),
    )
    bundles = [app] + [
        Path(e.path)
        for sub, ext in sub_exts
        if (d := app / "Contents" / sub).is_dir()
        for e in os.scandir(d) if e.name.endswith(ext)
    ]
    ids = set()
    for b in bundles:
        try:
            with open(b / "Contents/Info.plist", "rb") as f:
                if bid := plistlib.load(f).get("CFBundleIdentifier"):
                    ids.add(bid.lower())
        except Exception:
            pass
    return ids | electron_names(app)


def installed_bundle_ids() -> set:
    global _INSTALLED
    if _INSTALLED is not None:
        return _INSTALLED
    with _LOCKS["apps"]:
        if _INSTALLED is not None:
            return _INSTALLED
        cf = STATE_DIR / "app-owners.json"
        app_dirs = [r for r in (Path("/Applications"), HOME / "Applications") if r.is_dir()]
        dir_sig = ":".join(str(r.stat().st_mtime_ns) for r in app_dirs)
        try:
            prev = json.loads(cf.read_text()) if cf.exists() else {}
        except Exception:
            prev = {}
        if prev.get("sig") == dir_sig and time.time() - prev.get("ts", 0) < 300 and prev.get("ids"):
            _INSTALLED = set(prev["ids"])
            return _INSTALLED
        apps = {
            Path(l)
            for l in subprocess.run(["mdfind", "kMDItemContentType == 'com.apple.application-bundle'"], capture_output=True, text=True).stdout.splitlines()
            if l.endswith(".app")
        }
        stk = [(r, 0) for r in app_dirs]
        while stk:
            r, d = stk.pop()
            if d <= 2:
                try:
                    for e in os.scandir(r):
                        if e.is_dir(follow_symlinks=False) and not e.name.startswith("."):
                            if e.name.endswith(".app"):
                                apps.add(Path(e.path))
                            else:
                                stk.append((Path(e.path), d + 1))
                except OSError:
                    pass
        with ThreadPoolExecutor(max_workers=8) as ex:
            ids = set().union(*ex.map(app_owner_ids, apps)) if apps else set()
        if not _READ_ONLY:
            try:
                STATE_DIR.mkdir(parents=True, exist_ok=True)
                cf.write_text(json.dumps({"sig": dir_sig, "ts": time.time(), "ids": sorted(ids)}))
            except OSError:
                pass
        _INSTALLED = ids
        return ids


def launch_job_ids() -> set:
    global _LAUNCH_JOBS
    if _LAUNCH_JOBS is None:
        dirs = (HOME / "Library/LaunchAgents", Path("/Library/LaunchAgents"), Path("/Library/LaunchDaemons"))
        _LAUNCH_JOBS = {p.stem.lower() for d in dirs if d.is_dir() for p in d.glob("*.plist")}
    return _LAUNCH_JOBS


def _owner_sets() -> tuple:
    global _OWNER_CACHE
    ib, lj = installed_bundle_ids(), launch_job_ids()
    cache_key = (id(CACHE_TARGETS), len(CACHE_TARGETS))
    if not (_OWNER_CACHE[0] is ib and _OWNER_CACHE[1] is lj and _OWNER_CACHE[2] == (len(ib), len(lj)) and _OWNER_CACHE[3] == cache_key):
        owners = frozenset(ib | lj | TOOL_OWNED_IDS | {os.path.expanduser(t["path"]).rsplit("/", 1)[-1].lower() for t in CACHE_TARGETS})
        prefixes = frozenset(".".join(ps[:i]) for o in owners for ps in (o.split("."),) for i in range(2, len(ps)))
        _OWNER_CACHE = (ib, lj, (len(ib), len(lj)), cache_key, owners, prefixes)
    return _OWNER_CACHE[4], _OWNER_CACHE[5]


_HELPER_SUFFIX_RE = re.compile(r"-(?:updater|helper|shipit)$")


def installed_owner(name: str) -> bool:
    if (bid := bundle_id_of(name)) is None:
        return True
    bid = bid.lower()
    owners, prefixes = _owner_sets()
    for cand in (bid, _HELPER_SUFFIX_RE.sub("", bid)):
        parts = cand.split(".")
        if cand in prefixes or any(".".join(parts[:i]) in owners for i in range(len(parts), 1, -1)):
            return True
    return False


def _discover_orphans() -> list:
    cands = []
    for root in ORPHAN_ROOTS:
        try:
            cands.extend(
                Path(e.path) for e in sorted(os.scandir(root), key=lambda x: x.name)
                if e.is_dir(follow_symlinks=False) and not installed_owner(e.name)
            )
        except OSError:
            continue
    return cands


def _assemble_orphans(cands: list, sizes: dict, min_bytes: int = ORPHAN_MIN_BYTES) -> list:
    items, now = [], time.time()
    for e in cands:
        if sizes[e] < min_bytes:
            continue
        w = _latest_mtime(e)
        reason = f"No installed app owns `{bundle_id_of(e.name)}` - uninstalled app leftover?"
        if now - w < ORPHAN_RECENT_DAYS * 86400:
            reason += f". Written to {time.strftime('%Y-%m-%d %H:%M', time.localtime(w))}: something may still use it"
        items.append(make_item(e, "orphan_app_data", REVIEW, reason, sizes[e]))
    return items


def scan_orphans(min_bytes: int = ORPHAN_MIN_BYTES) -> list:
    cands = _discover_orphans()
    return _assemble_orphans(cands, _size_many(cands), min_bytes)


# --- Disk, Trash, BatchManager, dedupe & CLI ------------------------------------------------
def disk_report() -> str:
    st = shutil.disk_usage("/System/Volumes/Data" if Path("/System/Volumes/Data").exists() else "/")
    lines = [f"Free: {st.free / 1e9:.1f} GB of {st.total / 1e9:.0f} GB (GB = 10^9; `du -h` uses GiB)"]
    try:
        lines.append(f"Trash: {format_size(get_dir_size(HOME / '.Trash'))} - space returns after emptying")
    except Exception:
        lines.append("Trash: size unreadable")
    for label, vm in (
        ("Docker VM disk", HOME / "Library/Containers/com.docker.docker/Data/vms/0/data/Docker.raw"),
        ("OrbStack VM disk", HOME / ".orbstack/data/data.img"),
    ):
        if (vst := _try_stat(vm)) is not None and vst.st_blocks > 0:
            lines.append(f"{label}: {format_size(vst.st_blocks * 512)} - reclaim via `docker system prune`")
    snaps = [l.strip() for l in _sub_run(["tmutil", "listlocalsnapshots", "/"], True).stdout.splitlines() if "com.apple.TimeMachine" in l]
    if snaps:
        lines.append(f"Time Machine local snapshots: {len(snaps)} - keep deleted files allocated:")
        lines.extend(f"  {n}" for n in snaps)
    else:
        lines.append("Time Machine local snapshots: none")
    return "\n".join(lines)


def _default_move_to_trash(path: Path) -> bool:
    if not path.exists():
        return False
    if is_protected(path):
        raise PermissionError(f"Path {path} is protected.")
    cmd = [
        "osascript", "-e", "on run argv",
        "-e", 'tell application "Finder" to delete (POSIX file (item 1 of argv) as alias)',
        "-e", "end run", str(path.resolve()),
    ]
    return _sub_run(cmd, True).returncode == 0


move_to_trash = _default_move_to_trash


def move_to_trash_many(paths: list) -> bool:
    live = [p for p in paths if p.exists()]
    if not live:
        return True
    for p in live:
        if is_protected(p):
            raise PermissionError(f"Path {p} is protected.")
    if len(live) == 1 or move_to_trash is not _default_move_to_trash:
        return all(move_to_trash(p) for p in live)
    cmd = [
        "osascript",
        "-e", "on run argv",
        "-e", "repeat with p in argv",
        "-e", 'tell application "Finder" to delete (POSIX file (contents of p) as alias)',
        "-e", "end repeat",
        "-e", "end run",
        *(str(p.resolve()) for p in live),
    ]
    return _sub_run(cmd, True).returncode == 0


def delete_xctest_devices(path: Path, dry_run: bool = False) -> bool:
    return True if dry_run else _sub_run(["xcrun", "simctl", "--set", str(path), "delete", "all"], True).returncode == 0


class BatchManager:
    def __init__(self, work_dir: Path = None):
        self.runs_dir = (Path(work_dir) / ".cleaner_runs") if work_dir else STATE_DIR
        self.runs_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def digest(items: list, created_at: float) -> str:
        canonical = [[i["path"], i["risk"], i.get("category", ""), i.get("handler", "")] for i in sorted(items, key=lambda x: x["path"])]
        return hashlib.sha256(f"{json.dumps(canonical, sort_keys=True, ensure_ascii=False)}|{created_at!r}".encode()).hexdigest()

    def create_batch(self, items: list) -> dict:
        ts = time.time()
        full = self.digest(items, ts)
        bid = "BATCH-" + full[:8].upper()
        total = sum(i["size_bytes"] for i in items)
        data = {"batch_id": bid, "created_at": ts, "digest": full, "items": items, "total_bytes": total, "total_human": format_size(total)}
        (self.runs_dir / f"{bid}.json").write_text(json.dumps(data, indent=2))
        if self.runs_dir == STATE_DIR:
            cutoff = ts - BATCH_RETENTION_DAYS * 86400
            for old in self.runs_dir.glob("BATCH-*.json"):
                if old.name != f"{bid}.json" and (st := _try_stat(old)) and st.st_mtime < cutoff:
                    old.unlink(missing_ok=True)
        return data

    @staticmethod
    def valid_confirmation(batch_id: str, confirmation: str) -> bool:
        return confirmation.strip() in {f"确认 {batch_id}", f"confirm {batch_id}", f"CONFIRM {batch_id}"}

    def _revalidate(self, item: dict) -> str:
        path, cat, handler = Path(item["path"]), item.get("category", ""), item.get("handler", "")
        if not path.exists():
            return "vanished"
        s = str(path)
        np = Path(("/private" + s) if s.startswith(("/var/", "/tmp/", "/etc/")) else s)
        if np.is_symlink() or any(anc.is_symlink() for anc in np.parents):
            return "symlink"
        rp, cas = _resolve(path), _resolve(SHARED_CAS)
        if rp == cas or cas.is_relative_to(rp) or cas in rp.parents:
            return "shared_cas"
        if cat == "claude_session_transcripts" and handler == "session_transcripts":
            target = next((t for t in CACHE_TARGETS if t["key"] == cat), None)
            if not target or not _matches_parts(rp.parts, _pat_parts(target["path"]), False) or not path.is_dir():
                return "no_longer_matches_rule"
            return ""
        if is_protected(path, rp) or _contains_hard_protected(path):
            return "protected"
        if cat == "xcode_derived_data":
            return "" if path.parent == GLOBAL_DERIVED else "no_longer_matches_rule"
        if cat == "derived_data_slot":
            return "no_longer_matches_rule" if not is_slot_root(path.parent) else ("in_use" if slot_busy(path) else "")
        if cat == "orphan_app_data":
            return "no_longer_matches_rule" if not orphan_shaped(rp) else ("now_owned" if installed_owner(path.name) else "")
        if cat in ("tmp_stale", "tmp_agent_session"):
            if not rp.is_relative_to(_resolve(TMP_ROOT)):
                return "no_longer_matches_rule"
            return "in_use" if (cat == "tmp_agent_session" and path_in_use(path)) else ""
        if target := next((t for t in CACHE_TARGETS if t["key"] == cat), None):
            if not _matches_parts(rp.parts, _pat_parts(target["path"]), False):
                return "no_longer_matches_rule"
            if target.get("version_keep") and _version_keep_exempt(path, target["version_keep"]):
                return "active_version"
            if target.get("app_owned") and app_running(app_name_for(path)):
                return "app_running"
            if target.get("check_open") and path_in_use(path):
                return "in_use"
            return "updater_active" if (target.get("updater_guard") and updater_active(path)) else ""
        if not match_rule(path.name, path.is_dir(), path.parent.name) and not (path.is_dir() and looks_like_derived_data(path)):
            return "no_longer_matches_rule"
        if item.get("risk") == SAFE and path.name in AMBIGUOUS_NAMES and git_ignored(path) is not True:
            return "no_longer_matches_rule"
        return ""

    def _apply(self, p: Path, item: dict, dry_run: bool, permanent: bool) -> str:
        h = item.get("handler")
        if dry_run:
            return "dry_run_success"
        if h == "simctl":
            return "reset" if delete_xctest_devices(p) else "failed"
        if permanent and item.get("risk") != SAFE:
            return "skipped_not_safe"
        if h in ("rotated_logs", "session_transcripts"):
            files = [fp for fp, _ in (_rotated_log_files(p, True) if h == "rotated_logs" else _session_transcript_files(p, True)[0])]
            if any(fp.is_symlink() or is_protected(fp) for fp in files):
                return "failed"
            if permanent:
                def _unlink_one(fp: Path) -> bool:
                    try:
                        fp.unlink()
                        return True
                    except OSError:
                        return False
                return "deleted" if all(_unlink_one(fp) for fp in files) else "failed"
            return "trashed" if move_to_trash_many(files) else "failed"
        if permanent:
            try:
                if p.is_dir() and not p.is_symlink():
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    p.unlink()
            except OSError:
                pass
            return "deleted" if not p.exists() else "failed"
        return "trashed" if move_to_trash(p) else "failed"

    def execute_batch(self, batch_id: str, confirmation: str, dry_run: bool = False, permanent: bool = False) -> dict:
        if not self.valid_confirmation(batch_id, confirmation):
            raise ValueError(f"Invalid confirmation token for {batch_id}")
        bf = self.runs_dir / f"{batch_id}.json"
        if not bf.exists():
            raise FileNotFoundError(f"Batch file {batch_id} not found.")
        if (busy := builds_running()) and not dry_run:
            raise RuntimeError(f"Refusing to clean while {', '.join(busy)} is running.")
        gui = apple_state_writers_running() if not dry_run else []
        data = json.loads(bf.read_text())
        exp = self.digest(data["items"], data.get("created_at"))
        if exp != data.get("digest") or not batch_id.endswith(exp[:8].upper()):
            raise ValueError(f"Batch {batch_id} was modified after preparation.")
        executed, freed = [], 0
        for item in data["items"]:
            p = Path(item["path"])
            reason = self._revalidate(item) or (f"{'_'.join(gui)}_running" if gui and touches_apple_state(p) else "")
            status = f"skipped_{reason}" if reason else self._apply(p, item, dry_run, permanent)
            if status in ("trashed", "deleted", "reset"):
                freed += item["size_bytes"]
            executed.append({"id": item["id"], "path": str(p), "status": status})
        failures = [i for i in executed if i["status"] == "failed"]
        if not dry_run and not failures:
            bf.unlink(missing_ok=True)
        return {"batch_id": batch_id, "success": not failures, "executed_items": executed, "freed_bytes": freed, "freed_human": format_size(freed)}


def dedupe_nested(items: list) -> list:
    seen, unique = set(), []
    for it in items:
        c = str(_resolve(it["path"]))
        if c not in seen:
            seen.add(c)
            unique.append((c, dict(it)))
    orig = {c: it["size_bytes"] for c, it in unique}
    by_c = {c: it for c, it in unique}
    for c, it in unique:
        for parent in Path(c).parents:
            if (outer := by_c.get(str(parent))) is not None:
                outer["size_bytes"] = max(0, outer["size_bytes"] - orig[c])
                outer["size_human"] = format_size(outer["size_bytes"])
                outer.setdefault("excludes", []).append(it["path"])
                break
    return [
        {**it, "description": it["description"] + f" (size excludes {len(it['excludes'])} item(s) listed separately)"} if it.get("excludes") else it
        for _, it in unique
        if not it.get("excludes") or it["size_bytes"] >= _MB
    ]


def main():
    global _READ_ONLY
    p = argparse.ArgumentParser(description="Dev Cache Cleaner CLI")
    sub = p.add_subparsers(dest="subcommand", required=True)
    sp = sub.add_parser("scan")
    sp.add_argument("--path", nargs="+", default=["."])
    sp.add_argument("--preset", choices=["all"])
    sp.add_argument("--caches", help=",".join(CACHE_GROUPS))
    sp.add_argument("--list-caches", action="store_true")
    sp.add_argument("--orphans", action="store_true")
    sp.add_argument("--report-protected", action="store_true", help="Also list protected AI memory & project configs (kept)")
    sp.add_argument("--read-only", action="store_true", help="Strict zero-write mode: skip writing scan-data.json and caches")
    sp.add_argument("--min-mb", type=float, default=0.0, help="Only include items >= N MB")
    sp.add_argument("--top", type=int, default=0, help="Limit printed table rows to top N (full list still saved to JSON)")
    sp.add_argument("--tmp-days", type=int, default=TMP_STALE_DAYS)
    sp.add_argument("--output", default=str(STATE_DIR / "scan-data.json"))
    pp = sub.add_parser("prepare")
    pp.add_argument("--scan-data", default=str(STATE_DIR / "scan-data.json"))
    pp.add_argument("--ids", nargs="+", default=[])
    pp.add_argument("--category", nargs="+", default=[], help="Select items matching these categories")
    pp.add_argument("--exclude-category", nargs="+", default=[], help="Exclude items matching these categories")
    ep = sub.add_parser("execute")
    ep.add_argument("--batch", required=True)
    ep.add_argument("--confirm", required=True)
    ep.add_argument("--dry-run", action="store_true")
    ep.add_argument("--permanent", action="store_true")
    sub.add_parser("disk")
    args = p.parse_args()

    if args.subcommand == "disk":
        print(disk_report())
        return 0

    if args.subcommand == "scan":
        if args.read_only:
            _READ_ONLY = True
        if args.list_caches:
            print("| Group | Key | Path | Risk |\n|---|---|---|---|")
            for t in CACHE_TARGETS:
                print(f"| {t['group']} | `{t['key']}` | `{t['path']}` | {t['risk']} |")
            return 0
        roots = [Path(x).expanduser().resolve() for x in args.path]
        inc_tmp = inc_global = False
        if GLOBAL_DERIVED in roots:
            inc_global = True
            roots = [r for r in roots if r != GLOBAL_DERIVED]
        if args.preset == "all":
            roots, inc_tmp, inc_global = [DEV_ROOT], True, True
        if TMP_ROOT in roots:
            inc_tmp = True
            roots = [r for r in roots if r != TMP_ROOT]
        groups = CACHE_GROUPS if args.caches == "all" else ([g.strip() for g in args.caches.split(",")] if args.caches else [])
        if bad := [g for g in groups if g not in CACHE_GROUPS]:
            p.error(f"unknown cache group(s): {', '.join(bad)}. Known: {', '.join(CACHE_GROUPS)}")
        if inc_global and "apple" in groups:
            inc_global = False
        _load_native()
        check_cas = (inc_global or "apple" in groups) and SHARED_CAS.is_dir()
        show_prot = args.report_protected or bool({"ai", "ai-heavy"} & set(groups))

        scanners = [Scanner(r) for r in roots if r.exists()]
        with ThreadPoolExecutor(max_workers=6) as ex:
            f_busy = ex.submit(builds_running)
            f_roots = [(sc, ex.submit(sc._discover)) for sc in scanners]
            f_tmp = ex.submit(_discover_tmp, args.tmp_days) if inc_tmp else None
            f_caches = ex.submit(_discover_caches, groups) if groups else None
            f_orph = ex.submit(_discover_orphans) if args.orphans else None
            f_prot = ex.submit(_discover_protected_ai, roots) if show_prot else None
            busy = f_busy.result()
            root_disc = [(sc, f.result()) for sc, f in f_roots]
            tmp_disc = f_tmp.result() if f_tmp else None
            cache_disc = f_caches.result() if f_caches else None
            orph_cands = f_orph.result() if f_orph else []
            prot_entries = f_prot.result() if f_prot else []
            glob_kids = (
                [c for c in sorted(GLOBAL_DERIVED.iterdir()) if c != SHARED_CAS and c.is_dir() and not c.is_symlink() and not is_protected(c)]
                if (inc_global and GLOBAL_DERIVED.is_dir()) else []
            )

        all_size_paths = ([SHARED_CAS] if check_cas else []) + glob_kids + orph_cands + [pt for pt, _ in prot_entries]
        all_root_cands, has_slots, open_cands = [], False, []
        for _, (cands, slots, _) in root_disc:
            all_size_paths.extend(pt for pt, _, _ in cands)
            all_size_paths.extend(slots)
            all_root_cands.extend(cands)
            has_slots = has_slots or bool(slots)
        if tmp_disc:
            all_size_paths.extend(tmp_disc[3])
            open_cands.extend(tmp_disc[1])
        if cache_disc:
            all_size_paths.extend(m for _, m in cache_disc[0])
            open_cands.extend(m for t, m in cache_disc[0] if t.get("check_open"))

        with ThreadPoolExecutor(max_workers=5) as ex:
            f_sz = ex.submit(_size_many, all_size_paths)
            f_op = ex.submit(_paths_in_use, open_cands) if open_cands else None
            f_ps = ex.submit(_ps_args) if has_slots else None
            f_sp = ex.submit(_eval_special_caches, cache_disc[1]) if (cache_disc and cache_disc[1]) else None
            cls_map = {pt: (classify(pt, r) if is_d else (r["risk"], r["desc"])) for pt, r, is_d in all_root_cands}
            sizes = f_sz.result()
            open_map = f_op.result() if f_op else {}
            special_items = f_sp.result() if f_sp else []
            if f_ps:
                f_ps.result()

        items = [it for sc, (cands, slots, single) in root_disc for it in sc._assemble(cands, slots, single, sizes, [cls_map[pt] for pt, _, _ in cands])]
        if tmp_disc:
            items.extend(_assemble_tmp(tmp_disc[0], tmp_disc[1], tmp_disc[2], sizes, open_map, args.tmp_days))
        if glob_kids:
            items.extend(make_item(c, "xcode_derived_data", SAFE, "Global Xcode DerivedData", sizes[c]) for c in glob_kids if sizes[c] > 0)
        if cache_disc:
            items.extend(_assemble_caches(cache_disc[0], special_items, sizes, open_map))
        if orph_cands:
            items.extend(_assemble_orphans(orph_cands, sizes))

        note = _format_cas_note(sizes[SHARED_CAS]) if check_cas else ""
        if busy:
            print(f"> WARNING: {', '.join(busy)} running - do not clean build outputs until it finishes.\n")
        if note:
            print(note)
        deduped = sorted(dedupe_nested(items), key=lambda i: i["size_bytes"], reverse=True)
        if args.min_mb > 0:
            min_bytes = int(args.min_mb * _MB)
            deduped = [i for i in deduped if i["size_bytes"] >= min_bytes]
        unique = [{**it, "id": f"ITEM-{n:03d}"} for n, it in enumerate(deduped, 1)]
        scanned = [str(r) for r in roots] + (["/private/tmp"] if inc_tmp else []) + [f"caches:{g}" for g in groups] + (["orphans"] if args.orphans else [])
        if not args.read_only and args.output != "-":
            Path(args.output).parent.mkdir(parents=True, exist_ok=True)
            Path(args.output).write_text(json.dumps(unique, indent=2))
        shown = unique[:args.top] if args.top > 0 else unique
        print(f"## Scan Report for {', '.join(scanned)}\n")
        print(f"**Total Reclaimable Space**: {format_size(sum(i['size_bytes'] for i in unique))} ({len(unique)} items)\n")
        print("| ID | Path | Risk | Category | Size | Notes |\n|---|---|---|---|---|---|")
        for i in shown:
            print(f"| {i['id']} | `{i['path']}` | **{i['risk']}** | `{i['category']}` | {i['size_human']} | {i['description']} |")
        if args.top > 0 and len(unique) > len(shown):
            print(f"\n*(Showing top {len(shown)} of {len(unique)} items)*")
        if show_prot and prot_entries:
            prot_rows = sorted(
                [{"path": str(pt), "reason": rsn, "size_bytes": sizes.get(pt, 0), "size_human": format_size(sizes.get(pt, 0))} for pt, rsn in prot_entries],
                key=lambda r: r["size_bytes"], reverse=True,
            )
            print(f"\n## Protected AI Memory & Configs (Kept — Never Queued)\n")
            print(f"**Total Protected Space**: {format_size(sum(r['size_bytes'] for r in prot_rows))}\n")
            print("| Path | Size | Reason |\n|---|---|---|")
            for r in prot_rows:
                print(f"| `{r['path']}` | {r['size_human']} | {r['reason']} |")
        if args.read_only or args.output == "-":
            print("\nRead-only mode: no scan data written.")
        else:
            print(f"\nScan data written to {args.output}")
        return 0

    if args.subcommand == "prepare":
        if not args.ids and not args.category:
            p.error("prepare requires --ids and/or --category")
        all_items = json.loads(Path(args.scan_data).read_text())
        if args.ids == ["safe"]:
            sel = [i for i in all_items if i["risk"] == SAFE]
        elif args.ids:
            sel = [i for i in all_items if i["id"] in args.ids]
        else:
            sel = list(all_items)
        if args.category:
            cats = set(args.category)
            sel = [i for i in sel if i.get("category") in cats]
        if args.exclude_category:
            exc = set(args.exclude_category)
            sel = [i for i in sel if i.get("category") not in exc]
        if miss := set(args.ids) - {i["id"] for i in all_items} - {"safe"}:
            print(f"WARNING: not found in scan data: {', '.join(sorted(miss))}")
        if not sel:
            print("Nothing selected.")
            return 1
        b = BatchManager().create_batch(sel)
        print(f"Batch prepared: {b['batch_id']}  ({len(sel)} items, {b['total_human']})")
        for i in sel:
            print(f"  {i['id']}  {i['size_human']:>10}  [{i['risk']}] {i['path']}")
        print(f'\nTo execute:\n  {sys.argv[0]} execute --batch {b["batch_id"]} --confirm "确认 {b["batch_id"]}"')
        return 0

    try:
        res = BatchManager().execute_batch(args.batch, args.confirm, dry_run=args.dry_run, permanent=args.permanent)
    except (ValueError, RuntimeError, FileNotFoundError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    for i in res["executed_items"]:
        print(f"  {i['status']:<24} {i['path']}")
    print(f"\nBatch {res['batch_id']}: {len(res['executed_items'])} items, freed {res['freed_human']}")
    if not args.dry_run and not args.permanent and res["freed_bytes"]:
        print("Items are in the Trash: space returns after emptying Trash and clearing local snapshots (`cleaner.py disk`).")
    return 0 if res["success"] else 1


if __name__ == "__main__":
    sys.exit(main())

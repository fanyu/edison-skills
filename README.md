# edison-skills

Public, practical skills for AI coding agents.

## Skills

| Skill | What it does | Highlights |
| --- | --- | --- |
| [dev-cache-cleaner](./dev-cache-cleaner/) | Fast, zero-dependency macOS cleaner for developer build artifacts, toolchain/app caches, and AI coding tool leftovers. | **~1.4s full-Mac cold scan** (~100 GB / ~64k dirs via auto-compiled `getattrlistbulk` + `libproc` C engine); **hard-protects & reports AI memory/configs** (Claude, Codex, T3, Oh My Pi); **scan → prepare → confirm → execute** with content-signed batch tokens, Trash by default, `--read-only` zero-write mode, and **65 unit + property/invariant tests**. |

## Use a skill

Copy the skill directory into your agent's skills directory, then follow its
[`SKILL.md`](./dev-cache-cleaner/SKILL.md):

```bash
git clone https://github.com/fanyu/edison-skills.git
cp -R edison-skills/dev-cache-cleaner ~/.agents/skills/
# or for Claude Code:
cp -R edison-skills/dev-cache-cleaner ~/.claude/skills/
```

Each skill is self-contained, dependency-free, and documents its own requirements, usage, safety model, and license.

## License

Individual skills declare their own licenses. `dev-cache-cleaner` is released under the MIT License.

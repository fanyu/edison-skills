# edison-skills

Public, practical skills for AI coding agents.

## Skills

| Skill | What it does |
| --- | --- |
| [dev-cache-cleaner](./dev-cache-cleaner/) | Audits and safely cleans macOS build artifacts and AI-agent cache output. |

## Use a skill

Copy the skill directory into your agent's skills directory, then follow its
[`SKILL.md`](./dev-cache-cleaner/SKILL.md). For example:

```bash
git clone https://github.com/fanyu/edison-skills.git
cp -R edison-skills/dev-cache-cleaner ~/.agents/skills/
```

Each skill is self-contained and documents its own requirements, usage, and
license.

## License

Individual skills declare their own licenses. `dev-cache-cleaner` is released
under the MIT License.

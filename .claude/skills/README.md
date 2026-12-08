# Agent skills

Third-party agent skills vendored into the repo, so every Claude Code session opened in
this repository has them without installing anything. Each skill folder keeps its upstream
MIT license in `LICENSE`.

| Skill | Use | Source | Commit |
| --- | --- | --- | --- |
| `deslop` | Clean AI slop out of the branch's code | [cursor/plugins](https://github.com/cursor/plugins) `cursor-team-kit/skills/deslop` | `faa9c56` |
| `thermo-nuclear-code-quality-review` | Strict maintainability review of a branch | [cursor/plugins](https://github.com/cursor/plugins) `cursor-team-kit/skills/thermo-nuclear-code-quality-review` | `faa9c56` |
| `unslop` | Remove AI patterns from prose (README, docs) | [cursor/plugins](https://github.com/cursor/plugins) `harness/pstack/claude-code/skills/unslop` | `faa9c56` |
| `improve-codebase-architecture` | Find deepening opportunities, HTML report | [mattpocock/skills](https://github.com/mattpocock/skills) `skills/engineering/improve-codebase-architecture` | `9169c92` |
| `codebase-design` | Design vocabulary used by the architecture skill | [mattpocock/skills](https://github.com/mattpocock/skills) `skills/engineering/codebase-design` | `9169c92` |
| `domain-modeling` | Glossary and ADRs, used by the architecture skill | [mattpocock/skills](https://github.com/mattpocock/skills) `skills/engineering/domain-modeling` | `9169c92` |
| `grilling` | Question rounds, used by the architecture skill | [mattpocock/skills](https://github.com/mattpocock/skills) `skills/productivity/grilling` | `9169c92` |

To update a skill, copy the new upstream files over its folder, read the diff before
committing, and update the commit in this table.

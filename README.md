# Spec-driven

A standalone skill and Google Antigravity plugin for writing, reviewing, and maintaining feature specifications grounded in actual code and user intent.

Each feature uses five proportionate documents in `docs/specs/<feature-id>/`: requirements in `spec.md`, architectural rationale in `decisions.md`, an implementation blueprint in `design.md`, traceable work in `tasks.md`, and planned checks plus actual run evidence in `verification.md`. A shared `docs/specs/INDEX.md` catalog tracks status and repository-wide `REQ-NNN` / `ADR-NNN` allocations.

The workflow validates normative requirements and decisions (**Gate 1**) before deriving implementation plans, then verifies acceptance-criterion traceability (**Gate 2**) before execution. New or changed behavior is planned test-first, with the observed failure and the passing run both recorded. It separates implementation bugs (**Case 1**), architecture/design failures (**Case 2**), and requirement changes (**Case 3**), using `First entered In-Testing` to protect tested requirement history via linked deltas. Passing automated checks leads to `In-Testing`; real usage and explicit human confirmation are required for `Verified`.

## Use

Example requests:

- "Use $spec-driven to specify retry jitter for `src/worker/retry.py`."
- "Use $spec-driven to review `docs/specs/2026-11-10-payment-webhook/` against the live code."
- "Investigate this bug and update the affected spec-driven package."

Implementation follows explicit human authorization; requesting a specification or review does not authorize code changes.

## Validate

Run from the root of a repository that contains `docs/specs/`, replacing `<skill-dir>` with the installed skill path:

```bash
python3 <skill-dir>/scripts/validate_specs.py docs/specs/<feature-id> --stage gate1  # spec.md and decisions.md only
python3 <skill-dir>/scripts/validate_specs.py --check-paths docs/specs/<feature-id>  # full package, plus cited paths on disk
python3 <skill-dir>/scripts/validate_specs.py --all docs/specs                       # every package
```

| Scope | Checks |
| --- | --- |
| Every run | `INDEX.md` sync, ID collisions, links and heading anchors, Gate 1/2 evidence, `AC` coverage, overlapping parallel `Files:` |
| Single package only | Dated lifecycle entries, task dependencies and cycles, a command and exit code for each passing run, every design `INV-k` cited by a task and a planned check, `REQ`/`AC` text unchanged since approval and since testing began, and task `Files:` unchanged since their passing run |

- The frozen-text check compares against the commit that first recorded `First entered In-Testing`, so it needs git history and that field. Commit a package when it enters `In-Testing`.
- Before testing, the same text is compared with the commit that recorded the current `-> In-Progress` approval. Changing it needs a new dated approval entry.
- A run's `Files:` are compared with the commit that first recorded the run, so commit the two together. Edits made before that commit cannot be seen.
- `ERROR:` lines exit `1`. `NOTE:` lines do not fail the run: they report a check that could not run, files that changed after a passing run, or an already-committed run with no recorded command or exit code. Do not backfill those records; rerun the check.
- When a non-zero exit is the passing result, record it as ``(exit code: `2`, expected)``.
- `--json` returns `valid`, `errors`, `notes`, and `packages`.

A pass proves structure and records, not that a requirement is right, an approval is genuine, or evidence is meaningful.

## Layout

- [SKILL.md](skills/spec-driven/SKILL.md): entrypoint covering grounding, authoring, Gates 1 & 2, and read-only package reviews.
- [templates.md](skills/spec-driven/references/templates.md): `INDEX.md` and five-document templates, `[PROVISIONAL]` stubs, delta patterns, and run-evidence format.
- [lifecycle.md](skills/spec-driven/references/lifecycle.md): six-state transitions, `First entered In-Testing` routing, delta chains, three defect cases, `[PROVISIONAL]` descoping, and out-of-band drift.
- [example.md](skills/spec-driven/references/example.md): complete, right-sized 1-requirement calibration example ("one-sitting rule").
- [antigravity.md](skills/spec-driven/references/antigravity.md): Google Antigravity 2.0 multi-agent orchestration (pragmatic Primary Agent execution vs. `invoke_subagent` / `run_workflow` / `swarm` `Workspace="share"` isolation, tiered subagent models, Gate 2 / `In-Testing` phase-split handoffs, and zero-duplication Brain Artifact pointers).
- [validate_specs.py](skills/spec-driven/scripts/validate_specs.py): optional, read-only Python 3 validator with no third-party dependencies (see [Validate](#validate)).
- [openai.yaml](skills/spec-driven/agents/openai.yaml): OpenAI Codex UI metadata.
- [c4-spec-driven.md](c4-spec-driven.md): self-contained single-file edition for Gemini Web / Gems (omit the top 4-line YAML frontmatter if pasting directly into a Gem's Instructions box).
- [spec-driven.md](rules/spec-driven.md) & [plugin.json](plugin.json): Google Antigravity plugin rule and manifest.
- [tests/test_validate_specs.py](tests/test_validate_specs.py): repository test suite (not copied into standalone skill installations).

## Install in Google Antigravity

- **Full plugin (on-demand `model_decision` governance rule + `spec-driven` skill):**
  Clone or symlink this repository into `~/.gemini/config/plugins/spec-driven-plugin`.
- **Standalone on-demand skill only:**
  Copy or symlink `skills/spec-driven` into `~/.gemini/config/skills/spec-driven`.

## Install in Codex

Copy or symlink `skills/spec-driven` into `$CODEX_HOME/skills/spec-driven` (`~/.codex/skills/spec-driven` when `CODEX_HOME` is unset). Review any existing installation before replacing it.

From macOS/Linux (`bash` / `zsh`):

```bash
skill_home="${CODEX_HOME:-$HOME/.codex}"
skill_dest="$skill_home/skills/spec-driven"
[ ! -e "$skill_dest" ] || { echo "Review the existing installation at $skill_dest before replacing it." >&2; exit 1; }
mkdir -p "$(dirname "$skill_dest")"
cp -R ./skills/spec-driven "$skill_dest"
```

From Windows (`PowerShell`):

```powershell
$skillHome = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE '.codex' }
$skillDestination = Join-Path $skillHome 'skills/spec-driven'
if (Test-Path -LiteralPath $skillDestination) { throw 'Review the existing installation before replacing it.' }
New-Item -ItemType Directory -Path (Split-Path -Parent $skillDestination) -Force | Out-Null
Copy-Item -LiteralPath './skills/spec-driven' -Destination $skillDestination -Recurse
```

Standalone skill installation adds no global rules and registers zero lifecycle hooks.

## Use in Gemini Web (`c4-*` Single-File Suite)

Single-file self-contained editions for Gemini Web / Gems (share the repo or raw URLs directly with Gemini Web, or paste into a Gem's Instructions box omitting the top 4-line YAML frontmatter):

- **[c4-spec-driven.md](c4-spec-driven.md)** ([raw](https://raw.githubusercontent.com/vinhthang/spec-driven-plugin/main/c4-spec-driven.md)): Author, update, triage, and maintain five-document `docs/specs/<feature-id>/` packages.
- **[c4-spec-review.md](https://github.com/vinhthang/ai-review-plugin/blob/main/c4-spec-review.md)** ([raw](https://raw.githubusercontent.com/vinhthang/ai-review-plugin/main/c4-spec-review.md)): Companion normative specification & Gate 1 peer reviewer (`ai-review-plugin`).
- **[c4-design-review.md](https://github.com/vinhthang/ai-review-plugin/blob/main/c4-design-review.md)** ([raw](https://raw.githubusercontent.com/vinhthang/ai-review-plugin/main/c4-design-review.md)): Companion derived design, parallel task DAG, & Gate 2 peer reviewer (`ai-review-plugin`).

## Develop

The test suite needs `pytest` and `git`:

```bash
python3 -m pytest -q tests
```

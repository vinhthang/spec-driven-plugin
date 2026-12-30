# Antigravity 2.0 multi-agent orchestration

Use this reference when running `spec-driven` inside Google Antigravity 2.0 alongside `attention-guard`. Standalone Codex installations can ignore this file.

## Pragmatic execution and Gemini 4 Carbon model split

Execute focused specification work, 1–2 file implementations, config updates, git operations, and `rtk`-filtered test checks directly in the Primary Agent. When `gemini-4-carbon` is active (`thinking_level="medium"` default, `"high"` for concurrency, stateful `State × Event` projections, or security boundaries), keep Carbon as the **architect, RED-test author, and final verifier**. Offload broad pre-Gate-1 repository inventory to read-only `research` on `Model="flash"`, offload `>=4`-file or `>150k`-context diff reviews to `diff-auditor` on `Model="Gemini Hydrogen (High)"`, and route well-typed parallel leaf slices with locked RED tests to fast worker tiers (`Gemini Hydrogen (High)` or `flash`), reserving `inherit` for subtle stateful, concurrency, or security slices.

| Lifecycle step | Execution surface | Model tier | Workspace mode |
| --- | --- | --- | --- |
| Scope disambiguation (`/grill-me`) | Primary Agent (`ask_question`, `(Recommended)` first) | `gemini-4-carbon` / active model | `inherit` |
| Broad brownfield discovery (pre-Gate 1) | `invoke_subagent(TypeName="research", Model="flash")` | `flash` (default) or `flash_lite` | `inherit` (read-only) |
| Authoring 5 spec docs + `validate_specs.py` | Primary Agent (`write_file`, `edit_file`, `run_command`) | `gemini-4-carbon` / active model | `inherit` |
| Gate 1 normative audit (optional `ai-review-plugin`) | `spec-review` on `spec.md` + `decisions.md` | Active / configured engine | `inherit` (sandboxed) |
| Gate 2 design & DAG audit (optional `ai-review-plugin`) | `design-review` on `design.md` + `tasks.md` + `verification.md` | Active / configured engine | `inherit` (sandboxed) |
| Pre-fan-out RED contract test locking | Primary Agent (writes & commits failing `AC`/`INV` tests) | `gemini-4-carbon` / active model | `inherit` |
| 1–2 coupled or sequential tasks (`tasks.md`) | Primary Agent directly (or `invoke_subagent(TypeName="self")` if noisy) | Active model / `inherit` | `inherit` |
| 2 parallel disjoint tasks (`tasks.md`) | Concurrent `invoke_subagent(TypeName="self")` calls in one turn | `Gemini Hydrogen (High)` / `flash` on locked tests (`inherit` for stateful/security) | `share` |
| 3+ disjoint tasks or staged fan-out/fan-in | `run_workflow` (`phase`, `parallel`, `pipeline`, `agent`) | `flash` on locked tests (`inherit` for stateful/security); `agent(model=...)` takes only tier aliases | `share` (authors), `inherit` (readers) |
| Explicit `/swarm` peer session (user-invoked only) | Native `swarm` (`swarm_pane` + `swarm`, `post_message`, `read_board`, `swarm_wait`) | Omit `model` (inherits coordinator) | `share` (authors), `inherit` (`@verifier`) |
| Post-`In-Testing` diff audit (`>=4` files or `>150k` ctx) | `invoke_subagent(TypeName="diff-auditor", Model="Gemini Hydrogen (High)")` or Phase C thread | `Gemini Hydrogen (High)` | `inherit` (read-only) |
| Integration verify & friction reflection (`Run 2+`) | Primary Agent (diff-audits locked tests, runs suite, distills gotchas) | `gemini-4-carbon` / active model | `inherit` |

## Partitioning `tasks.md` and locking RED tests for parallel workers

Give every `## Task N` in `tasks.md` an explicit `- Files:` write-set alongside `- Dependencies:` and `- Covers:`:

- **Safe for parallel `Workspace="share"` / `"branch"`:** `Dependencies: None` (or already completed) **and** strictly disjoint `Files:` sets (including shared test files, `__init__.py`, and lockfiles).
- **Must serialize:** Tasks with overlapping `Files:` or sequential `Dependencies:`.
- **Carbon RED-test lock (anti-reward-hacking):** Before spawning parallel workers on 2+ implementation slices, have the Primary Agent author concrete typed signatures in `design.md` and commit failing `AC-NNN-M` (and stateful `INV-1..N`) contract tests on the base branch—confirming they fail for the expected missing behavior rather than syntax/import errors. Keep those locked contract test files **off-limits (read-only)** to implementation workers: workers may add task-owned unit tests in disjoint files if scoped, but must never delete, weaken, `@skip`, or self-mock locked assertions (reporting a blocker to Carbon if a locked test contradicts `spec.md` or `design.md`).
- **Auditing and landing isolated workspaces:** Workers running in `Workspace="share"` or `"branch"` commit on their isolated branch and report concise status (modified files, commit SHA, and test counts—never raw ANSI logs or full tracebacks). Before merging or cherry-picking each worker commit into the primary working copy, verify `git diff <base>..<worker> -- <locked-test-paths>` is empty, land the verified commits, and run the full integrated test suite before updating `verification.md` or calling `swarm{action:"kill"}` (`kill` deletes the worker's workspace).

### `run_workflow` pattern for 3+ disjoint tasks on locked RED tests

Use `run_workflow` when orchestration is code (fan-out over disjoint `tasks.md` slices against Carbon-authored RED tests with structured JSON `finish` schemas, followed by locked-test diff checks and serial integration verification). Omit `model` to inherit the active model on subtle slices, or pass a fast worker tier (such as `model="flash"`) once typed `design.md` signatures and locked RED tests fix the contract; rely on Antigravity's reactive wakeup notification when a backgrounded workflow completes (no polling timers needed):

```python
locked_tests = "tests/test_auth_contract.py"
task_slices = [
    {"id": "Task 1", "files": "src/auth/token.py", "acs": "AC-010-1, AC-010-2"},
    {"id": "Task 2", "files": "src/auth/jwks.py", "acs": "AC-011-1, AC-011-2"},
    {"id": "Task 3", "files": "src/auth/middleware.py", "acs": "AC-012-1, AC-012-2"},
]

phase("Implement disjoint slices against locked RED tests")
results = await parallel(
    task_slices,
    lambda t: agent(
        f"Execute {t['id']} in docs/specs/2026-11-18-auth/tasks.md. "
        f"Own ONLY {t['files']} covering {t['acs']}. Treat {locked_tests} as READ-ONLY "
        f"(do not edit, skip, or mock its assertions; report a blocker if contradictory). "
        f"Run rtk test pytest {locked_tests} -k '{t['id'].replace(' ', '_')}' and commit on your share branch.",
        schema={
            "type": "object",
            "required": ["task_id", "passed", "commit_sha", "test_cmd"],
            "properties": {
                "task_id": {"type": "string"},
                "passed": {"type": "boolean"},
                "commit_sha": {"type": "string"},
                "test_cmd": {"type": "string"},
            },
        },
        role=f"Implement {t['id']}",
        workspace="share",
        model="flash",  # Tier alias, not a display name; omit on subtle stateful slices to inherit the active model.
    ),
)
for r in results:
    log(r)
```

### Native `swarm` pattern (`/swarm` — explicit user invocation only)

Never start `swarm` autonomously (use `run_workflow` unless the user invoked `/swarm`; `/teamwork` is a separate command). When coordinating an active `/swarm` session on a multi-component spec:

1. Commit locked RED contract tests on the base branch first (when feasible), load the built-in `swarm_pane` skill before briefing workers so the `/swarm board` Overview renders, then spawn one named author per disjoint `Files:` slice with `workspace:"share"` (leaving `model` unset per the `swarm` contract) and one `@verifier` on `workspace:"inherit"` per 2–4 authors.
2. State exact owned `Files:`, off-limits paths (explicitly listing locked RED test files as read-only), target `AC-NNN-M` / `INV-k` criteria, and required test output in each worker's public `brief`.
3. Reference prior board reports by sequence number (`@verifier check #4 against AC-010-1, AC-010-2, and zero diff on locked tests`)—never copy-paste worker outputs across messages.
4. Park the coordinator with `swarm_wait{since: LAST}` (zero-cost board sleep; do **not** arm `schedule` timers to poll the board). Land verified `share` branches into the primary working copy before calling `swarm{action:"kill"}`.

## Three-phase thread handoff (Gate 2 & `In-Testing` boundaries)

Chaining `Ground -> Gate 1 -> Gate 2 -> Execute -> Review` inside one long thread pushes execution past Antigravity's `200k`-token pricing cliff. Split multi-task work across three clean threads anchored on `docs/specs/<feature-id>/`:

- **When to split vs. stay inline:** Split at Gate 2 `PASS` whenever scope spans `>=3` tasks or `>=3` touched files, completed `spec-review`/`design-review` loops, or pushed active context past `~120k` tokens. **Exemptions:**
  1. **Case 1 in-place bugfixes** and 1-requirement `<=2`-file packages (`<120k` context) execute inline in one sitting.
  2. **`/goal` autonomous execution** never pauses for mid-run human thread handoffs—instead, keep the `/goal` coordinator lean through `In-Testing` by delegating pre-Gate-1 discovery (`invoke_subagent(TypeName="research", Model="flash")`), `3+`-task coding slices (`Workspace="share"` subagents or `run_workflow`), and `>=4`-file diff audits (`invoke_subagent(TypeName="diff-auditor", Model="Gemini Hydrogen (High)")`).
- **Gate 2 handoff gate (`ask_question`):** When `exit_plan_mode` Plan Mode is active, complete `exit_plan_mode` with `"(Recommended) Proceed"` first. Otherwise, once Gate 2 passes on a multi-task package, present four choices:
  1. `(Recommended) Approve & print 6-line Phase B starter prompt (fresh Antigravity tab / Codex / Claude)` — record approval under `## Approvals and lifecycle history` and update `Status: Planning -> In-Progress` in both `spec.md` and `docs/specs/INDEX.md`, emit the Phase B starter prompt below, and end Phase A.
  2. `Approve & auto-spawn Phase B thread in Antigravity (ConversationService, model="pro")` — record approval and `Status: In-Progress` in `spec.md` + `docs/specs/INDEX.md` first, then follow the built-in `conversations` skill to POST `http://$ANTIGRAVITY_LS_ADDRESS/product.v1.ConversationService/CreateConversation` with the Connect and CSRF headers it specifies, passing the Phase B starter below as `"prompt": [{"text": "..."}]` (without it the new thread starts empty and idle), `"projectId": "$ANTIGRAVITY_PROJECT_ID"` (when non-empty) and `"model": "pro"` (never omit `model`, which defaults to `"flash"`). If `$ANTIGRAVITY_LS_ADDRESS` is unavailable or localhost HTTP is sandbox-blocked, fall back immediately without retrying to printing the 6-line starter prompt; otherwise print `` `[Phase B: <feature-id>](conversation://<id>)` `` and end Phase A.
  3. `Approve & execute inline in this thread (small <=2-file / <120k-token scope only)`
  4. `Keep in Planning (do not authorize implementation yet)` — leave `Status: Planning` untouched and end Phase A.
- **Phase B cold-start & 1-package cap:** Cap each Phase B thread to **1 spec package**. Read `docs/specs/<feature-id>/{spec,design,tasks,verification}.md` and `docs/specs/INDEX.md` (plus `decisions.md` only when a Gate 2 row links an `ADR-NNN`; skip `templates.md`, `example.md`, and `reviews/*.json`). Run `1–2` coupled tasks inline; for `3+` tasks, commit failing `AC`/`INV` RED contract tests first and delegate slices to `Workspace="share"` subagents or `run_workflow` so edit/test churn stays in disposable worker contexts.
- **`In-Testing` -> Phase C review handoff:** Upon transitioning `spec.md` + `docs/specs/INDEX.md` to `In-Testing` on `>=3`-file diffs, emit the 5-line Phase C read-only review prompt below (or auto-spawn via `CreateConversation` with `"model": "pro"`).

```text
# Phase B Starter (Execute 1 Approved Package — Status: In-Progress)
Execute authorized spec package docs/specs/<feature-id>/ (1 package cap for this thread).
Read ONLY docs/specs/<feature-id>/{spec,design,tasks,verification}.md and docs/specs/INDEX.md (plus decisions.md only if Gate 2 cites an ADR-NNN; skip templates.md, example.md, reviews/).
Lock failing AC/INV RED contract tests first; run 1-2 coupled tasks inline or delegate 3+ slices via Workspace="share" / run_workflow (model="flash" on locked tests).
Append real Run N output in verification.md, run validate_specs.py --check-paths, transition spec.md + INDEX.md to In-Testing, and stop for Phase C review.

# Phase C Starter (Fresh Read-Only Review — Status: In-Testing)
Run a read-only post-implementation review for docs/specs/<feature-id>/ against git diff <base-ref>...HEAD.
Read docs/specs/<feature-id>/{spec,decisions,design,tasks,verification}.md (Gate 1 is in decisions.md, Gate 2 in tasks.md) and docs/specs/INDEX.md, and run validate_specs.py --check-paths docs/specs/<feature-id>.
Audit code and tests against every REQ/AC (using code-review / diff-auditor when available) and report P0/P1/P2 findings without self-promoting to Verified.
```

## Zero-duplication Brain Artifact bridge

When Antigravity planning artifacts are active alongside `docs/specs/<feature-id>/`, `docs/specs/` remains the single source of truth:

- **`implementation_plan.md` (`RequestFeedback: true`):** Never copy-paste the five spec documents into `<artifact-dir>/implementation_plan.md`. After Gate 1 and Gate 2 pass (`Execution: Not run.`), write a concise ~20–30 line approval brief linking to `docs/specs/<feature-id>/{spec,decisions,design,tasks,verification}.md`, summarizing Gate 1/2 readiness, any `[PROVISIONAL]` / `BLOCKED` scope, locked RED test / stateful `INV-1..N` assertions when applicable, and the selected execution topology (direct Primary Agent, `invoke_subagent`, `run_workflow`, or `swarm`). When `exit_plan_mode` Plan Mode is active (which blocks `write_file` regardless of the selected model), skip Plan-Mode `write_file`, present that concise approval brief inline in chat, confirm via tool-only `ask_question` (`"(Recommended) Proceed"`), and have the Executor write `implementation_plan.md` upon `exit_plan_mode(plan=...)` (`write_file` directly during planning only when `exit_plan_mode` is absent).
- **`/goal` autonomous execution:** When the user authorizes end-to-end execution via `/goal`, advance settled scope through Gate 1 -> Gate 2 -> RED test lock -> implementation -> `In-Testing` (appending real `### Run N` command evidence in `verification.md`), then stop at `In-Testing`. Never self-promote to `Verified` without real-world usage observations and explicit human confirmation.
- **`walkthrough.md`:** When creating a completion summary in `<artifact-dir>/walkthrough.md`, link directly to `docs/specs/<feature-id>/verification.md#run-1--<yyyy-mm-dd>` (matching the `### Run 1 — <YYYY-MM-DD>` heading slug) rather than duplicating run logs.

## Post-run trajectory reflection (friction-gated)

- **Skip on clean 1-pass runs:** When `Run 1` passes with zero stalls, stop at `In-Testing` without extra ceremony.
- **Distill durable lessons after `Run 2+` or workflow stalls:** Whenever reaching `In-Testing` required multiple verification runs (`### Run 2+`), hit undocumented codebase traps (custom test flags, environment prerequisites, lint/type quirks, concurrency gotchas), or exposed a Case 2 / Case 3 gap, have Carbon review the session trajectory before handoff and propose 1–3 concise, reusable rules for `AGENTS.md` (or project rules/skills) so future sessions take the direct path on attempt 1. Ask the user for confirmation before modifying `AGENTS.md` or skill files outside the authorized task `- Files:` scope.

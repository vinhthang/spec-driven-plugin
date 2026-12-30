"""Non-mocked test suite for spec-driven validate_specs.py."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "spec-driven" / "scripts"
EXAMPLE_MD = PLUGIN_ROOT / "skills" / "spec-driven" / "references" / "example.md"
_PKG = "docs/specs/2026-11-18-sample-feature"
_AI_REVIEW_SCRIPTS = Path(os.environ.get("AI_REVIEW_PLUGIN_DIR", str(Path.home() / ".gemini/config/plugins/ai-review-plugin"))) / "scripts"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
if _AI_REVIEW_SCRIPTS.is_dir() and str(_AI_REVIEW_SCRIPTS) not in sys.path:
    sys.path.append(str(_AI_REVIEW_SCRIPTS))

from validate_specs import (
    AC_DECL_RE,
    DECLARED_ADR_RE,
    DECLARED_REQ_RE,
    LINK_RE,
    PROVISIONAL_AC_RE,
    PROVISIONAL_REQ_RE,
    VALID_STATUSES,
    VERIF_AC_HEADING_RE,
    _expand_ac_refs,
    _expand_id_cell,
    _parse_file_token,
    _parse_result_line,
    _split_file_tokens,
    extract_heading_slugs,
    heading_slug,
    main,
    strip_fenced_code_blocks,
    strip_inline_code,
    validate_workspace,
)


def _extract_example_files(example_path: Path) -> dict[str, str]:
    """Parse `## `path`` + fenced markdown blocks from references/example.md."""
    text = example_path.read_text(encoding="utf-8")
    pattern = re.compile(
        r"^## `(?P<relpath>[^`]+)`\s*\n\s*\n(?P<fence>`{3,4})markdown\n(?P<body>.*?)\n(?P=fence)(?:\n|$)",
        re.MULTILINE | re.DOTALL,
    )
    return {m.group("relpath"): m.group("body") + "\n" for m in pattern.finditer(text)}


def _write_tree(base: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        target = base / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _patch(files: dict[str, str], rel: str, old: str, new: str, count: int = 1) -> dict[str, str]:
    updated = dict(files)
    assert old in updated[rel], f"Missing patch target in {rel}: {old!r}"
    updated[rel] = updated[rel].replace(old, new, count)
    return updated


def _append(files: dict[str, str], rel: str, extra: str) -> dict[str, str]:
    updated = dict(files)
    updated[rel] = updated[rel] + extra
    return updated


def _check_pkg(
    tmp_path: Path,
    name: str,
    files: dict[str, str],
    *,
    target_rel: str = "",
    stage: str = "full",
    force_all: bool = False,
    check_paths: bool = False,
) -> dict[str, Any]:
    ws = tmp_path / name
    _write_tree(ws, files)
    target = ws / target_rel if target_rel else ws
    return validate_workspace(target, stage=stage, force_all=force_all, check_paths=check_paths)


def _assert_fails(res: dict[str, Any], *substrings: str) -> None:
    assert res["valid"] is False, f"Expected failure, got valid=True: {res}"
    for sub in substrings:
        assert any(sub.lower() in err.lower() for err in res["errors"]), (
            f"Expected {sub!r} in errors: {res['errors']}"
        )


def _make_tasks_md(
    tasks_body: str,
    *,
    t1_anchor: str = "#task-1-first",
    t2_anchor: str = "#task-2-second",
    status: str = "PASS",
    extra_status: str = "PASS",
) -> str:
    return (
        "# Tasks: Sample feature\n\n"
        "Sources: [spec.md](./spec.md), [design.md](./design.md)\n\n"
        f"{tasks_body}\n\n"
        "## Gate 2: traceability and readiness\n\n"
        "| Requirement | AC | ADR or rationale | Design | Task | Planned verification | Status / reason |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n"
        f"| REQ-001 | AC-001-1 | [Rationale](./decisions.md#architectural-rationale) | [Interfaces](./design.md#interfaces-and-flow) | [Task 1]({t1_anchor}) | [AC-001-1](./verification.md#ac-001-1-req-001) | {status} |\n"
        f"| REQ-001 | AC-001-2 | [Rationale](./decisions.md#architectural-rationale) | [Boundaries](./design.md#boundaries-and-recovery) | [Task 2]({t2_anchor}) | [AC-001-2](./verification.md#ac-001-2-req-001) | {status} |\n\n"
        f"- Backward scope check: {extra_status}\n"
        f"- Reference and catalog consistency: {extra_status}\n"
    )


def _make_package_files(
    feature_id: str = "2026-11-18-sample-feature",
    *,
    status: str = "In-Testing",
    first_entered: str = "2026-11-18",
    req_id: str = "REQ-001",
    ac_num: str = "001",
    adr_block: str = "",
    adr_index: str = "None",
    gate1_status: str = "PASS",
    gate2_status: str = "PASS — verified mapping",
    gate2_extra_status: str = "PASS",
    task_checked: bool = True,
    execution_ref: str = "[Run 1](#run-1--2026-11-18)",
    execution_evidence: str | None = None,
    real_world_obs: str = "No real-world confirmation has been recorded.",
    provisional: bool = False,
    include_derived: bool = True,
) -> dict[str, str]:
    """Build a valid or mutated 5-document package under docs/specs/."""
    pkg = f"docs/specs/{feature_id}"
    req_suffix = " [PROVISIONAL]" if provisional else ""
    req_extra = (
        "- Open question: Exact timeout ceiling?\n"
        "- Owner deferral: Deferred by Sam on 2026-11-18.\n"
        f"- Blocked scope: AC-{ac_num}-2 and dependent tasks.\n"
        if provisional
        else ""
    )
    ac2_label = "Deferred [PROVISIONAL]" if provisional else "Boundary/failure"
    spec_md = (
        f"# Sample feature\n\n"
        f"- Feature ID: {feature_id}\n"
        f"- Type: enhancement\n"
        f"- Status: {status}\n"
        f"- First entered In-Testing: {first_entered}\n"
        f"- Related specifications: None\n\n"
        f"## Problem and source intent\n\n"
        f'User request: "Add deterministic validation for sample feature."\n\n'
        f"## Repository grounding\n\n"
        f"Checked `src/app.py::run` and `tests/test_app.py`.\n\n"
        f"## Non-goals\n\n- Changing unrelated CLI flags.\n\n"
        f"## Requirements\n\n"
        f"### {req_id}: Validate sample input{req_suffix}\n\n"
        f"- Source intent: User request.\n"
        f"{req_extra}"
        f"- Statement: WHEN `run` receives input, THE validator SHALL check invariants.\n"
        f"- AC-{ac_num}-1 — Success: Returns valid outcome for well-formed input.\n"
        f"- AC-{ac_num}-2 — {ac2_label}: Raises ValueError on negative count.\n\n"
        f"## Assumptions and owner-deferred questions\n\nNone.\n\n"
        f"## Approvals and lifecycle history\n\n"
        f"- 2026-11-18 (`Planning -> {status}`): Approved for test.\n"
    )
    decisions_md = (
        f"# Decisions: Sample feature\n\n"
        f"Governing specification: [spec.md](./spec.md)\n\n"
        f"## Architectural rationale\n\n- Governs: {req_id}\n\nConstrained to Python stdlib.\n\n"
        f"{adr_block}"
        f"## Gate 1: normative review\n\n"
        f"| Check | Status | Evidence / required correction |\n"
        f"| --- | --- | --- |\n"
        f"| Codebase grounding | {gate1_status} | Inspected `src/app.py`. |\n"
        f"| Attributable intent and explicit scope | {gate1_status} | Scoped to `{req_id}`. |\n"
        f"| Observable requirements and meaningful acceptance criteria | {gate1_status} | Criteria AC-{ac_num}-1/2 observable. |\n"
        f"| Assumptions and owner-deferred questions are explicit | {gate1_status} | Explicit assumptions recorded. |\n"
        f"| Architectural rationale respects requirements | {gate1_status} | Constrained rationale covers `{req_id}`. |\n"
        f"| IDs, references, and revision route are consistent | {gate1_status} | Registered in `INDEX.md`. |\n"
    )
    index_md = (
        f"# Feature specifications\n\n"
        f"| Feature ID | Title | Status | REQ IDs | ADR IDs | Specification |\n"
        f"| --- | --- | --- | --- | --- | --- |\n"
        f"| {feature_id} | Sample feature | {status} | {req_id} | {adr_index} | [spec](./{feature_id}/spec.md) |\n"
    )
    files: dict[str, str] = {
        "docs/specs/INDEX.md": index_md,
        f"{pkg}/spec.md": spec_md,
        f"{pkg}/decisions.md": decisions_md,
    }
    if not include_derived:
        return files

    adr_link = "[ADR-001](./decisions.md#adr-001-choice)" if adr_block else "[Rationale](./decisions.md#architectural-rationale)"
    checkbox = "[x]" if task_checked else "[ ]"
    if execution_evidence is None:
        execution_evidence = (
            "### Run 1 — 2026-11-18\n\n"
            f"- Checked: {req_id} / AC-{ac_num}-1, AC-{ac_num}-2 (`local`)\n"
            "- Command: `pytest -q tests/test_app.py` (exit code: `0`)\n"
            "- Output excerpt:\n  ```text\n  2 passed in 0.02s\n  ```\n"
            f"- Result: AC-{ac_num}-1 `PASS`, AC-{ac_num}-2 `PASS` — verified.\n"
        )
    files[f"{pkg}/design.md"] = (
        "# Design: Sample feature\n\n"
        "Sources: [spec.md](./spec.md), [decisions.md](./decisions.md)\n\n"
        "## Components\n\n"
        "| Requirement / AC | Path and symbol | Responsibility / change |\n"
        "| --- | --- | --- |\n"
        f"| {req_id} / AC-{ac_num}-1, AC-{ac_num}-2 | `src/app.py::run` | Validate input. |\n\n"
        "## Interfaces and flow\n\n- `run(count: int) -> bool`\n\n"
        "## Boundaries and recovery\n\n- Raise `ValueError` when `count < 0`.\n\n"
        "## Dependencies and unresolved design work\n\nNone.\n"
    )
    files[f"{pkg}/tasks.md"] = (
        "# Tasks: Sample feature\n\n"
        "Sources: [spec.md](./spec.md), [design.md](./design.md)\n\n"
        "## Task 1: Implement validation\n\n"
        f"- {checkbox} Complete the work and its applicable checks.\n"
        f"- Covers: {req_id} / AC-{ac_num}-1, AC-{ac_num}-2\n"
        "- Dependencies: None\n- Blocked by: None\n"
        "- Work: Update `src/app.py::run`.\n- Completion evidence: Verified.\n\n"
        "## Gate 2: traceability and readiness\n\n"
        "| Requirement | AC | ADR or rationale | Design | Task | Planned verification | Status / reason |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n"
        f"| {req_id} | AC-{ac_num}-1 | {adr_link} | [Interfaces](./design.md#interfaces-and-flow) | [Task 1](#task-1-implement-validation) | [AC-{ac_num}-1](./verification.md#ac-{ac_num}-1-req-{ac_num}) | {gate2_status} |\n"
        f"| {req_id} | AC-{ac_num}-2 | {adr_link} | [Boundaries](./design.md#boundaries-and-recovery) | [Task 1](#task-1-implement-validation) | [AC-{ac_num}-2](./verification.md#ac-{ac_num}-2-req-{ac_num}) | {gate2_status} |\n\n"
        f"- Backward scope check: {gate2_extra_status}\n"
        f"- Reference and catalog consistency: {gate2_extra_status}\n"
    )
    files[f"{pkg}/verification.md"] = (
        "# Verification: Sample feature\n\n"
        "Governing specification: [spec.md](./spec.md)\n\n"
        "## Planned checks\n\n"
        f"### AC-{ac_num}-1 ({req_id})\n\n"
        "- Method: Unit test in `tests/test_app.py`.\n"
        "- Expected outcome: Valid input returns True.\n"
        f"- Execution: {execution_ref}\n\n"
        f"### AC-{ac_num}-2 ({req_id})\n\n"
        "- Method: Unit test with `count=-1`.\n"
        "- Expected outcome: Raises `ValueError`.\n"
        f"- Execution: {execution_ref}\n\n"
        "## Execution evidence\n\n"
        f"{execution_evidence}\n"
        "## Real-world observations\n\n"
        f"{real_world_obs}\n"
    )
    return files


def test_golden_example_end_to_end(tmp_path: Path) -> None:
    extracted = _extract_example_files(EXAMPLE_MD)
    assert len(extracted) == 6
    res = _check_pkg(tmp_path, "golden", extracted)
    assert res["valid"] is True and res["errors"] == []


def test_golden_example_ai_review_spec_checker_compat(tmp_path: Path) -> None:
    spec_checker = pytest.importorskip("spec_checker", reason="ai-review-plugin not installed")
    _write_tree(tmp_path, _extract_example_files(EXAMPLE_MD))
    pkg_dir = tmp_path / "docs" / "specs" / "2026-11-18-queue-retry-jitter"
    assert spec_checker.validate_spec_package(pkg_dir, verify_evidence=True) == (True, "")

    in_prog = tmp_path / "active_ws"
    _write_tree(
        in_prog,
        _make_package_files(
            status="In-Progress",
            first_entered="Never",
            task_checked=False,
            execution_ref="Not run.",
            execution_evidence="No checks have been executed.",
        ),
    )
    active_res = spec_checker.verify_active_specification(in_prog, verify_evidence=True)
    assert active_res["valid"] is True
    assert active_res["active_features"] == ["2026-11-18-sample-feature"]


def test_heading_slug_and_fence_stripping() -> None:
    assert heading_slug("Run 1 — 2026-11-18") == "run-1--2026-11-18"
    assert heading_slug("AC-001-1 (REQ-001)") == "ac-001-1-req-001"
    assert heading_slug("Task 1: Add seeded full-jitter sampling to `compute_backoff_ms`") == (
        "task-1-add-seeded-full-jitter-sampling-to-compute_backoff_ms"
    )
    assert heading_slug("[Link Text](./other.md) & `code`") == "link-text--code"
    assert heading_slug("Title <span>tag</span>\there") == "title-tag-here"

    md = "Before <keep>\n  ```text\n  <ignored-placeholder> TODO FIXME\n  ```\n````markdown\n## Not a heading\n````\nAfter\n"
    stripped = strip_fenced_code_blocks(md)
    assert "<ignored-placeholder>" not in stripped and "## Not a heading" not in stripped
    assert "Before <keep>" in stripped and "After" in stripped


def test_stage_gate1_planning_valid_and_invalid(tmp_path: Path) -> None:
    ok_files = _make_package_files(status="Planning", first_entered="Never", gate1_status="PASS", include_derived=False)
    assert _check_pkg(tmp_path, "ok", ok_files, target_rel=_PKG, stage="gate1")["valid"] is True
    for bad in ("UNCHECKED", "FAIL"):
        bad_files = _make_package_files(status="Planning", first_entered="Never", gate1_status=bad, include_derived=False)
        _assert_fails(_check_pkg(tmp_path, f"bad_{bad}", bad_files, target_rel=_PKG, stage="gate1"), "Gate 1")


def test_planning_full_package_valid(tmp_path: Path) -> None:
    files = _make_package_files(
        status="Planning",
        first_entered="Never",
        gate1_status="PASS",
        gate2_status="PASS — ready for approval",
        task_checked=False,
        execution_ref="Not run.",
        execution_evidence="No checks have been executed.",
    )
    assert _check_pkg(tmp_path, "plan_full", files, target_rel=_PKG)["valid"] is True


def test_in_progress_with_provisional_and_blocked(tmp_path: Path) -> None:
    pkg = "docs/specs/2026-11-18-provisional"
    files = _make_package_files(
        feature_id="2026-11-18-provisional",
        status="In-Progress",
        first_entered="Never",
        req_id="REQ-002",
        ac_num="002",
        provisional=True,
        task_checked=False,
    )
    files = _patch(files, f"{pkg}/tasks.md", "| REQ-002 | AC-002-2 | [Rationale](./decisions.md#architectural-rationale) | [Boundaries](./design.md#boundaries-and-recovery) | [Task 1](#task-1-implement-validation) | [AC-002-2](./verification.md#ac-002-2-req-002) | PASS — verified mapping |",
                   "| REQ-002 | AC-002-2 | [Rationale](./decisions.md#architectural-rationale) | [Boundaries](./design.md#boundaries-and-recovery) | [Task 1](#task-1-implement-validation) | [AC-002-2](./verification.md#ac-002-2-req-002) | BLOCKED — awaiting owner answer |")
    files = _patch(files, f"{pkg}/verification.md",
                   "### AC-002-2 (REQ-002)\n\n- Method: Unit test with `count=-1`.\n- Expected outcome: Raises `ValueError`.\n- Execution: [Run 1](#run-1--2026-11-18)",
                   "### AC-002-2 (REQ-002)\n\n- Method: Blocked pending REQ-002 [PROVISIONAL] resolution.\n- Expected outcome: Raises `ValueError`.\n- Execution: Blocked pending REQ-002 [PROVISIONAL] resolution.")
    assert _check_pkg(tmp_path, "prov_ok", files)["valid"] is True

    for bad in ("UNCHECKED", "FAIL"):
        _assert_fails(_check_pkg(tmp_path, f"g1_{bad}", _patch(files, f"{pkg}/decisions.md", "| PASS |", f"| {bad} |")), "Gate 1")
        _assert_fails(_check_pkg(tmp_path, f"g2_{bad}", _patch(files, f"{pkg}/tasks.md", "| PASS — verified mapping |", f"| {bad} |")), "Gate 2")


@pytest.mark.parametrize(
    "case_name,overrides,expected_substr",
    [
        ("first_entered_never", {"first_entered": "Never"}, "First entered In-Testing"),
        ("first_entered_unknown", {"first_entered": "Unknown"}, "First entered In-Testing"),
        ("provisional_remains", {"provisional": True}, "PROVISIONAL"),
        ("gate1_unchecked", {"gate1_status": "UNCHECKED"}, "Gate 1"),
        ("gate1_fail", {"gate1_status": "FAIL"}, "Gate 1"),
        ("gate2_unchecked", {"gate2_status": "UNCHECKED"}, "Gate 2"),
        ("gate2_fail", {"gate2_status": "FAIL"}, "Gate 2"),
        ("gate2_blocked", {"gate2_status": "BLOCKED — pending"}, "Gate 2"),
        ("unchecked_task", {"task_checked": False}, "unchecked task"),
        ("execution_not_run", {"execution_ref": "Not run."}, "Not run"),
        ("execution_not_run_no_dot", {"execution_ref": "Not run"}, "Not run"),
        ("no_run_evidence", {"execution_evidence": "No checks have been executed."}, "Execution evidence"),
    ],
)
def test_in_testing_failures(tmp_path: Path, case_name: str, overrides: dict, expected_substr: str) -> None:
    _assert_fails(_check_pkg(tmp_path, case_name, _make_package_files(status="In-Testing", **overrides)), expected_substr)


@pytest.mark.parametrize(
    "obs,hist_override,expect_valid,err_substr",
    [
        ("No real-world confirmation has been recorded.", None, False, "Real-world"),
        ("", None, False, "Real-world"),
        ("Confirmed in production on 2026-11-19 by Sam.", "No approval or lifecycle transition has been recorded yet.", False, "Approvals and lifecycle history"),
        ("Confirmed in production on 2026-11-19 by Sam.", None, True, ""),
    ],
)
def test_verified_requires_real_world_observations(tmp_path: Path, obs: str, hist_override: str | None, expect_valid: bool, err_substr: str) -> None:
    files = _make_package_files(status="Verified", real_world_obs=obs)
    if hist_override is not None:
        files = _patch(files, f"{_PKG}/spec.md", "- 2026-11-18 (`Planning -> Verified`): Approved for test.", hist_override)
    res = _check_pkg(tmp_path, "ver", files)
    if expect_valid:
        assert res["valid"] is True and res["errors"] == []
    else:
        _assert_fails(res, err_substr)


@pytest.mark.parametrize(
    "old,new,err_substr",
    [
        ("| In-Testing |", "| Planning |", "status"),
        ("| REQ-001 |", "| REQ-999 |", "REQ"),
        ("| None |", "| ADR-001 |", "ADR"),
    ],
)
def test_index_mismatches_and_duplicate_ids(tmp_path: Path, old: str, new: str, err_substr: str) -> None:
    _assert_fails(_check_pkg(tmp_path, "idx_mm", _patch(_make_package_files(), "docs/specs/INDEX.md", old, new)), err_substr)


def test_duplicate_ids_across_packages(tmp_path: Path) -> None:
    adr_blk = "## ADR-001: Choice\n\n- Governs: REQ-001\n- State: Accepted\n- Decision: Stdlib.\n\n"
    pkg1 = _make_package_files(feature_id="2026-11-18-pkg-one", adr_block=adr_blk, adr_index="ADR-001")
    pkg2 = _make_package_files(feature_id="2026-11-19-pkg-two", adr_block=adr_blk, adr_index="ADR-001")
    merged = {
        **pkg1,
        **pkg2,
        "docs/specs/INDEX.md": (
            "# Feature specifications\n\n"
            "| Feature ID | Title | Status | REQ IDs | ADR IDs | Specification |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
            "| 2026-11-18-pkg-one | One | In-Testing | REQ-001 | ADR-001 | [spec](./2026-11-18-pkg-one/spec.md) |\n"
            "| 2026-11-19-pkg-two | Two | In-Testing | REQ-001 | ADR-001 | [spec](./2026-11-19-pkg-two/spec.md) |\n"
        ),
    }
    _assert_fails(_check_pkg(tmp_path, "dup", merged), "REQ-001", "ADR-001")


@pytest.mark.parametrize(
    "case,rel,old,new,append_text,err_substr",
    [
        ("ok_code", "design.md", None, None, "\nNote: `<angle>` and `TODO` in backticks; `x < 5`.\n```text\n<fenced> TODO TBD FIXME\n```\n", None),
        ("ok_html", "design.md", None, None, '\n<!-- <note> TODO FIXME -->\n<div class="n"><span>ok</span><img src="x" /></div>\n', None),
        ("placeholder", "spec.md", None, None, "\nExtra <unfilled-field> here.\n", "placeholder"),
        ("todo", "design.md", None, None, "\nTODO: finish later.\n", "TODO"),
        ("tbd", "design.md", None, None, "\nTBD: finish later.\n", "TBD"),
        ("fixme", "design.md", None, None, "\nFIXME: finish later.\n", "FIXME"),
        ("miss_req_design", "design.md", "REQ-001", "REQ-999", None, "design.md"),
        ("miss_req_tasks", "tasks.md", "REQ-001", "REQ-999", None, "tasks.md"),
        ("miss_req_verif", "verification.md", "REQ-001", "REQ-999", None, "verification.md"),
        ("miss_req_dec", "decisions.md", "REQ-001", "REQ-999", None, "decisions.md"),
        ("miss_ac_verif", "verification.md", "### AC-001-2 (REQ-001)", "### Removed check", None, "AC-001-2"),
        ("broken_link", "design.md", None, None, "\nSee [missing](./missing.md).\n", "missing.md"),
        ("broken_anchor", "tasks.md", None, None, "\nSee [bad](./verification.md#wrong-anchor).\n", "wrong-anchor"),
        ("inline_label_link", "design.md", None, None, "\nSee [`spec.md`](./missing.md) and [``double``](./missing2.md).\n", ("missing.md", "missing2.md")),
    ],
)
def test_hygiene_traceability_and_links(
    tmp_path: Path, case: str, rel: str, old: str | None, new: str | None, append_text: str | None, err_substr: str | tuple[str, ...] | None
) -> None:
    files = _make_package_files()
    target = f"{_PKG}/{rel}"
    if old is not None and new is not None:
        files = _patch(files, target, old, new, count=-1 if old == "REQ-001" else 1)
    if append_text is not None:
        files = _append(files, target, append_text)
    res = _check_pkg(tmp_path, case, files)
    if err_substr is None:
        assert res["valid"] is True, res["errors"]
    elif isinstance(err_substr, tuple):
        _assert_fails(res, *err_substr)
    else:
        _assert_fails(res, err_substr)


def test_missing_gate2_row_and_three_hop_delta_chain(tmp_path: Path) -> None:
    files = _make_package_files()
    files[f"{_PKG}/tasks.md"] = "\n".join(l for l in files[f"{_PKG}/tasks.md"].splitlines() if "| AC-001-2 |" not in l) + "\n"
    _assert_fails(_check_pkg(tmp_path, "miss_g2_ac2", files), "AC-001-2", "Gate 2")

    spec_a = _make_package_files(feature_id="2026-11-01-spec-a", req_id="REQ-001", ac_num="001")
    delta_b = _make_package_files(feature_id="2026-11-02-delta-b", req_id="REQ-002", ac_num="002")
    delta_c = _make_package_files(feature_id="2026-11-03-delta-c", req_id="REQ-003", ac_num="003")
    spec_a = _patch(spec_a, "docs/specs/2026-11-01-spec-a/spec.md", "### REQ-001: Validate sample input\n\n",
                    "### REQ-001: Validate sample input\n\n- Current contract: Changed by [2026-11-03-delta-c/REQ-003](../2026-11-03-delta-c/spec.md#req-003-validate-sample-input)\n")
    delta_b = _patch(delta_b, "docs/specs/2026-11-02-delta-b/spec.md", "### REQ-002: Validate sample input\n\n",
                     "### REQ-002: Validate sample input\n\n- Current contract: Changed by [2026-11-03-delta-c/REQ-003](../2026-11-03-delta-c/spec.md#req-003-validate-sample-input)\n- Changes: [2026-11-01-spec-a/REQ-001](../2026-11-01-spec-a/spec.md#req-001-validate-sample-input)\n")
    delta_c = _patch(delta_c, "docs/specs/2026-11-03-delta-c/spec.md", "### REQ-003: Validate sample input\n\n",
                     "### REQ-003: Validate sample input\n\n- Changes: [2026-11-02-delta-b/REQ-002](../2026-11-02-delta-b/spec.md#req-002-validate-sample-input)\n")
    index_md = (
        "# Feature specifications\n\n| Feature ID | Title | Status | REQ IDs | ADR IDs | Specification |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| 2026-11-01-spec-a | Spec A | In-Testing | REQ-001 | None | [spec](./2026-11-01-spec-a/spec.md) |\n"
        "| 2026-11-02-delta-b | Delta B | In-Testing | REQ-002 | None | [spec](./2026-11-02-delta-b/spec.md) |\n"
        "| 2026-11-03-delta-c | Delta C | In-Testing | REQ-003 | None | [spec](./2026-11-03-delta-c/spec.md) |\n"
    )
    res = _check_pkg(tmp_path, "chain", {**spec_a, **delta_b, **delta_c, "docs/specs/INDEX.md": index_md})
    assert res["valid"] is True and res["errors"] == []


def test_cli_main_all_single_stage_and_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_tree(tmp_path, _make_package_files())
    monkeypatch.chdir(tmp_path)

    assert main(["--all", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["packages"] == ["2026-11-18-sample-feature"]
    assert main([_PKG, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True

    ws_g1 = tmp_path / "g1_cli"
    _write_tree(ws_g1, _make_package_files(status="Planning", first_entered="Never", include_derived=False))
    assert main([str(ws_g1 / _PKG), "--stage", "gate1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True

    bad_spec = tmp_path / _PKG / "spec.md"
    bad_spec.write_text(bad_spec.read_text(encoding="utf-8").replace("2026-11-18\n", "Never\n", 1), encoding="utf-8")
    assert main(["--all", "--json"]) == 1
    fail_payload = json.loads(capsys.readouterr().out)
    assert fail_payload["valid"] is False and fail_payload["errors"]


def test_unique_adr_and_table_shapes(tmp_path: Path) -> None:
    adr_blk = "## ADR-001: Choice\n\n- Governs: REQ-001\n- State: Accepted\n- Decision: Stdlib.\n\n"
    assert _check_pkg(tmp_path, "adr_ok", _make_package_files(adr_block=adr_blk, adr_index="ADR-001"))["valid"] is True

    specs_only = tmp_path / "empty_ws" / "docs" / "specs"
    specs_only.mkdir(parents=True)
    _assert_fails(validate_workspace(specs_only), "INDEX.md")

    files_ni = _make_package_files()
    del files_ni["docs/specs/INDEX.md"]
    _assert_fails(_check_pkg(tmp_path, "no_idx", files_ni, target_rel=_PKG), "Missing catalog file")

    dup_adr = "## ADR-001: First\n\n- Governs: REQ-001\n- State: Accepted\n\n## ADR-001: Duplicate\n\n- Governs: REQ-001\n- State: Accepted\n\n"
    _assert_fails(_check_pkg(tmp_path, "dup_adr", _make_package_files(adr_block=dup_adr, adr_index="ADR-001")), "duplicate ADR-NNN")

    # 2-col Gate 1, header-only Gate 1 bleed, 5-row Gate 1, GFM without trailing pipe
    files_2col = _make_package_files()
    files_2col[f"{_PKG}/decisions.md"] = "# Decisions\n\n## Architectural rationale\n\n- Governs: REQ-001\n\n## Gate 1\n\n| Check | Status |\n| --- | --- |\n| 1 | PASS |\n| 2 | PASS |\n| 3 | PASS |\n| 4 | PASS |\n| 5 | PASS |\n| 6 | PASS |\n"
    _assert_fails(_check_pkg(tmp_path, "g1_2col", files_2col), "Gate 1")

    files_ho = _make_package_files()
    files_ho[f"{_PKG}/decisions.md"] = "# Decisions\n\n## Architectural rationale\n\n- Governs: REQ-001\n\n## Gate 1\n\n| Check | Status | Evidence |\n| --- | --- | --- |\n\n| A | B |\n| --- | --- |\n| 1 | PASS |\n| 2 | PASS |\n| 3 | PASS |\n| 4 | PASS |\n| 5 | PASS |\n| 6 | PASS |\n"
    _assert_fails(_check_pkg(tmp_path, "g1_hdr", files_ho), "missing Gate 1 table rows")

    files_5 = _make_package_files()
    files_5[f"{_PKG}/decisions.md"] = "\n".join(files_5[f"{_PKG}/decisions.md"].splitlines()[:-1]) + "\n"
    _assert_fails(_check_pkg(tmp_path, "g1_5", files_5), "Gate 1", "6")

    files_pipe = _make_package_files()
    files_pipe[f"{_PKG}/decisions.md"] = (
        "# Decisions\n\nGoverning specification: [spec.md](./spec.md)\n\n## Architectural rationale\n\n- Governs: REQ-001\n\n"
        "## Gate 1: normative review\n\n| Check | Status | Evidence\n| --- | --- | ---\n"
        + "\n".join(f"| {i} | PASS | Evidence {i}" for i in range(1, 7)) + "\n"
    )
    assert _check_pkg(tmp_path, "no_trail_pipe", files_pipe)["valid"] is True

    # Gate 2 1-col, 2-col, missing summary bullets
    _assert_fails(_check_pkg(tmp_path, "g2_1col", _patch(_make_package_files(), f"{_PKG}/tasks.md", "\n\n- Backward scope check:", "\n| only-one-col |\n\n- Backward scope check:")), "'?' has invalid status")
    files_g2_2col = _make_package_files()
    files_g2_2col[f"{_PKG}/tasks.md"] = "# Tasks\n\n## Task 1: Implement\n\n- [x] Done\n- Covers: REQ-001\n\n## Gate 2\n\n| Req | AC |\n| --- | --- |\n| REQ-001 | AC-001-1 |\n| REQ-001 | AC-001-2 |\n"
    res_2col = _check_pkg(tmp_path, "g2_2col", files_g2_2col)
    assert res_2col["valid"] is False and not any("missing Gate 2 row" in e for e in res_2col["errors"])
    for bullet in ("Backward scope check", "Reference and catalog consistency"):
        fb = _make_package_files()
        fb[f"{_PKG}/tasks.md"] = "\n".join(l for l in fb[f"{_PKG}/tasks.md"].splitlines() if not l.startswith(f"- {bullet}:")) + "\n"
        _assert_fails(_check_pkg(tmp_path, f"miss_{bullet[:4]}", fb), f"missing Gate 2 '{bullet}' bullet")


def test_links_escaping_encoded_dirs_parens_and_utf8(tmp_path: Path) -> None:
    files_ok = _append(
        {
            **_make_package_files(),
            "src/my module.md": "# Café\n\nOk.\n",
            "src/app.py": "def run():\n    pass\n",
            f"{_PKG}/notes(1).md": "# Notes\n",
        },
        f"{_PKG}/design.md",
        "\nSee [app](../../../src/app.py), [mod](/src/my%20module.md#caf%C3%A9), [line](/src/app.py#L10), [dir](/src), [notes](./notes(1).md), and <!-- [broken](./none.md) -->.\n",
    )
    assert _check_pkg(tmp_path, "links_ok", files_ok)["valid"] is True

    _assert_fails(_check_pkg(tmp_path, "esc", _append(_make_package_files(), f"{_PKG}/design.md", "\n[esc](../../../../etc/hosts)\n")), "escapes workspace root")
    _assert_fails(_check_pkg(tmp_path, "paren_bad", _append(_make_package_files(), f"{_PKG}/design.md", "\n[m](./missing(1).md)\n")), "missing(1).md")
    _assert_fails(_check_pkg(tmp_path, "dir_anchor", _append({**_make_package_files(), "src/sub/f.txt": "x"}, f"{_PKG}/design.md", "\n[d](/src/sub#sec)\n")), "requires a file target")

    for label, target_bin in (("idx", "docs/specs/INDEX.md"), ("spec", f"{_PKG}/spec.md"), ("design_link", f"{_PKG}/bad.md")):
        ws = tmp_path / f"utf_{label}"
        files_u = _make_package_files()
        if label == "design_link":
            files_u = _append(files_u, f"{_PKG}/design.md", "\n[b](./bad.md#head)\n")
        _write_tree(ws, files_u)
        (ws / target_bin).write_bytes(b"\xff\xfe\x00\x00")
        _assert_fails(validate_workspace(ws), "unreadable UTF-8 file")

    ws_git = tmp_path / "monorepo"
    (ws_git / ".git").mkdir(parents=True)
    nested = {f"packages/api/{k}": v for k, v in _make_package_files().items()}
    nested["README.md"] = "# Monorepo\n"
    nested[f"packages/api/{_PKG}/design.md"] += "\nSee [root](/README.md).\n"
    _write_tree(ws_git, nested)
    assert validate_workspace(ws_git / "packages/api/docs/specs")["valid"] is True


def test_provisional_blocked_scoped_strictly_to_provisional_items(tmp_path: Path) -> None:
    pkg = "docs/specs/2026-11-18-mixed-prov"

    def _build_mixed(ac1_status: str, ac2_status: str = "BLOCKED — awaiting owner") -> dict[str, str]:
        f = _make_package_files(
            feature_id="2026-11-18-mixed-prov",
            status="In-Progress",
            first_entered="Never",
            provisional=True,
            gate2_status=ac1_status,
            task_checked=False,
            execution_ref="Not run.",
            execution_evidence="No checks have been executed.",
        )
        f = _patch(f, f"{pkg}/spec.md", "### REQ-001: Validate sample input [PROVISIONAL]", "### REQ-001: Validate sample input")
        f = _patch(f, f"{pkg}/spec.md", "- Open question: Exact timeout ceiling?\n- Owner deferral: Deferred by Sam on 2026-11-18.\n- Blocked scope: AC-001-2 and dependent tasks.\n", "")
        f = _patch(f, f"{pkg}/spec.md", "- AC-001-2 — Deferred [PROVISIONAL]:", "- AC-001-2 — Boundary/failure:")
        f = _patch(f, f"{pkg}/spec.md", "## Assumptions and owner-deferred questions",
                   "### REQ-002: Deferred [PROVISIONAL]\n\n- Source intent: User.\n- Open question: Timeout?\n- Owner deferral: Sam.\n- Blocked scope: AC-002-1.\n- Statement: WHEN timed out, THE system SHALL abort.\n- AC-002-1 — Deferred [PROVISIONAL]: Pending timeout.\n\n## Assumptions and owner-deferred questions")
        for doc in ("decisions.md", "design.md", "tasks.md", "verification.md"):
            f = _append(f, f"{pkg}/{doc}", "\nCovers: REQ-002.\n")
        f = _patch(f, f"{pkg}/tasks.md", "- Covers: REQ-001 / AC-001-1, AC-001-2", "- Covers: REQ-001 / AC-001-1, AC-001-2, REQ-002 / AC-002-1")
        f = _patch(f, f"{pkg}/tasks.md", "\n\n- Backward scope check:",
                   f"\n| REQ-002 | AC-002-1 | [Rationale](./decisions.md#architectural-rationale) | [Boundaries](./design.md#boundaries-and-recovery) | [Task 1](#task-1-implement-validation) | [AC-002-1](./verification.md#ac-002-1-req-002) | {ac2_status} |\n\n- Backward scope check:")
        f = _patch(f, f"{pkg}/verification.md", "## Execution evidence",
                   "### AC-002-1 (REQ-002)\n\n- Method: Blocked pending REQ-002 [PROVISIONAL] resolution.\n- Expected outcome: Pending.\n- Execution: Blocked pending REQ-002 [PROVISIONAL] resolution.\n\n## Execution evidence")
        return _patch(f, "docs/specs/INDEX.md", "| REQ-001 |", "| REQ-001, REQ-002 |")

    assert _check_pkg(tmp_path, "mixed_ok", _build_mixed("PASS — settled"))["valid"] is True
    _assert_fails(_check_pkg(tmp_path, "mixed_bad", _build_mixed("BLOCKED — invalid")), "AC-001-1", "BLOCKED")
    _assert_fails(_check_pkg(tmp_path, "prov_ac_pass", _build_mixed("PASS — settled", "PASS — invalid")), "AC-002-1", "PASS")

    # Settled AC PASS + deferred AC BLOCKED on single REQ-001 [PROVISIONAL], plus short - AC-001-2: [PROVISIONAL]
    files_split = _make_package_files(status="In-Progress", first_entered="Never", provisional=True, gate2_status="PASS — settled", task_checked=False, execution_ref="Not run.", execution_evidence="No checks have been executed.")
    files_split = _patch(files_split, f"{_PKG}/tasks.md", "AC-001-2](./verification.md#ac-001-2-req-001) | PASS — settled |", "AC-001-2](./verification.md#ac-001-2-req-001) | BLOCKED — deferred |")
    assert _check_pkg(tmp_path, "split_ok", files_split)["valid"] is True

    files_short = _make_package_files(status="In-Progress", first_entered="Never", task_checked=False)
    files_short = _patch(files_short, f"{_PKG}/spec.md", "- AC-001-2 — Boundary/failure: Raises ValueError on negative count.", "- AC-001-2: [PROVISIONAL] Deferred boundary.")
    files_short = _patch(files_short, f"{_PKG}/tasks.md", "AC-001-2](./verification.md#ac-001-2-req-001) | PASS — verified mapping |", "AC-001-2](./verification.md#ac-001-2-req-001) | BLOCKED — deferred |")
    assert _check_pkg(tmp_path, "short_prov", files_short)["valid"] is True

    # Prose [PROVISIONAL] on settled In-Testing package must NOT false-trigger
    files_prose = _patch(_make_package_files(status="In-Testing"), f"{_PKG}/spec.md", "None.\n", "Zero [PROVISIONAL] items remain.\n")
    assert _check_pkg(tmp_path, "prose_prov", files_prose)["valid"] is True


def test_requirements_section_ownership_and_duplicates(tmp_path: Path) -> None:
    _assert_fails(_check_pkg(tmp_path, "no_sec", _patch(_make_package_files(), f"{_PKG}/spec.md", "## Requirements\n\n", "")), "## Requirements")

    files_no_ac = _patch(_make_package_files(), "docs/specs/INDEX.md", "| REQ-001 |", "| REQ-001, REQ-002 |")
    files_no_ac = _patch(files_no_ac, f"{_PKG}/spec.md", "## Assumptions and owner-deferred questions", "### REQ-002: Missing\n\n- Source intent: User.\n- Statement: WHEN x, THE y SHALL z.\n\n## Assumptions and owner-deferred questions")
    for d in ("decisions.md", "design.md", "tasks.md", "verification.md"):
        files_no_ac = _append(files_no_ac, f"{_PKG}/{d}", "\nREQ-002.\n")
    _assert_fails(_check_pkg(tmp_path, "no_ac", files_no_ac), "REQ-002 has no declared AC-002-* acceptance criteria")

    dup_req = _patch(_make_package_files(), f"{_PKG}/spec.md", "## Assumptions and owner-deferred questions", "### REQ-001: Dup\n\n- AC-001-3 — Success: Dup.\n\n## Assumptions and owner-deferred questions")
    _assert_fails(_check_pkg(tmp_path, "dup_req", dup_req), "duplicate REQ-NNN")

    dup_idx = _make_package_files()
    lines = dup_idx["docs/specs/INDEX.md"].strip().splitlines()
    dup_idx["docs/specs/INDEX.md"] = "\n".join([*lines, lines[-1]]) + "\n"
    _assert_fails(_check_pkg(tmp_path, "dup_idx", dup_idx), "duplicate catalog entry")

    stray = {**_make_package_files(), "docs/specs/spec.md": "# Stray\n"}
    assert _check_pkg(tmp_path, "stray", stray, target_rel="docs/specs")["valid"] is True


def test_abandoned_and_workspace_planning_vs_single_target(tmp_path: Path) -> None:
    ab = _make_package_files(feature_id="2026-11-10-abandoned-idea", status="Abandoned", first_entered="Never", include_derived=False)
    del ab["docs/specs/2026-11-10-abandoned-idea/decisions.md"]
    plan = _make_package_files(feature_id="2026-11-18-in-draft", status="Planning", first_entered="Never", req_id="REQ-002", ac_num="002", gate1_status="UNCHECKED", include_derived=False)
    idx = (
        "# Feature specifications\n\n| Feature ID | Title | Status | REQ IDs | ADR IDs | Specification |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| 2026-11-10-abandoned-idea | Old | Abandoned | REQ-001 | None | [spec](./2026-11-10-abandoned-idea/spec.md) |\n"
        "| 2026-11-18-in-draft | Draft | Planning | REQ-002 | None | [spec](./2026-11-18-in-draft/spec.md) |\n"
    )
    ws = tmp_path / "lifecycle_ws"
    _write_tree(ws, {**ab, **plan, "docs/specs/INDEX.md": idx})
    assert validate_workspace(ws)["valid"] is True
    assert main([str(ws / "docs/specs/2026-11-18-in-draft"), "--all"]) == 0
    _assert_fails(validate_workspace(ws / "docs/specs/2026-11-18-in-draft", stage="gate1"), "Gate 1")
    assert validate_workspace(ws / "docs/specs/2026-11-10-abandoned-idea")["valid"] is True

    # Workspace-wide Planning allows UNCHECKED Gate 1/2/bullets, rejects FAIL
    plan_ok = _make_package_files(status="Planning", first_entered="Never", gate1_status="UNCHECKED", gate2_status="UNCHECKED", gate2_extra_status="UNCHECKED", task_checked=False, execution_ref="Not run.", execution_evidence="No checks have been executed.")
    assert _check_pkg(tmp_path, "ws_plan_ok", plan_ok)["valid"] is True
    for i, ov in enumerate(({"gate1_status": "FAIL"}, {"gate2_status": "FAIL"}, {"gate2_extra_status": "FAIL"})):
        bad_p = _make_package_files(status="Planning", first_entered="Never", task_checked=False, execution_ref="Not run.", execution_evidence="No checks have been executed.", **ov)
        _assert_fails(_check_pkg(tmp_path, f"ws_plan_fail_{i}", bad_p), "FAIL")


@pytest.mark.parametrize(
    "case,exec_ref,exec_ev,ac2_ref_override,expect_valid,err_substr",
    [
        ("fail_latest", "[Run 1](#run-1--2026-11-18)", "### Run 1 — 2026-11-18\n\n- Result: AC-001-1 `PASS`\n\n### Run 2 — 2026-11-18\n\n- Result: AC-001-2 `FAIL`\n", None, False, "FAIL"),
        ("fail_then_pass", "[Run 2](#run-2--2026-11-18)", "### Run 1 — 2026-11-18\n\n- Result: AC-001-2 `FAIL`\n\n### Run 2 — 2026-11-18\n\n- Result: AC-001-1 `PASS`, AC-001-2 `PASS`\n", None, True, None),
        ("bare_fail", "[Run 1](#run-1--2026-11-18)", "### Run 1 — 2026-11-18\n\n- Result: AC-001-1 FAIL\n", None, False, "Result"),
        ("bare_blocked", "[Run 1](#run-1--2026-11-18)", "### Run 1 — 2026-11-18\n\n- Result: AC-001-1 PASS, AC-001-2 BLOCKED\n", None, False, "Result"),
        ("missing_result", "[Run 1](#run-1--2026-11-18)", "### Run 1 — 2026-11-18\n\n- Command: `pytest`\n", None, False, "Result"),
        ("partial_run2", "[Run 2](#run-2--2026-11-18)", "### Run 1 — 2026-11-18\n\n- Result: AC-001-1 `PASS`, AC-001-2 `FAIL`\n\n### Run 2 — 2026-11-18\n\n- Result: AC-001-1 `PASS`\n", None, False, "FAIL"),
        ("split_runs_ok", "[Run 1](#run-1--2026-11-18)", "### Run 1 — 2026-11-18\n\n- Result: AC-001-1 `PASS`, AC-001-2 `FAIL`\n\n### Run 2 — 2026-11-18\n\n- Result: AC-001-2 `PASS`\n", "[Run 2](#run-2--2026-11-18)", True, None),
        ("stale_link", "[Run 1](#run-1--2026-11-18)", "### Run 1 — 2026-11-18\n\n- Result: AC-001-1 `PASS`, AC-001-2 `FAIL`\n\n### Run 2 — 2026-11-18\n\n- Result: AC-001-2 `PASS`\n", None, False, "run-1--2026-11-18"),
        ("qual_link", "[Run 1](./verification.md#run-1--2026-11-18)", "### Run 1 — 2026-11-18\n\n- Result: AC-001-1 `PASS`, AC-001-2 `FAIL`\n\n### Run 2 — 2026-11-18\n\n- Result: AC-001-2 `PASS`\n", None, False, "run-1--2026-11-18"),
        ("fb_ok", "[Run 1](#run-1--2026-11-18)", "### Run 1 — 2026-11-18\n\n- Result: All planned checks PASS.\n", None, True, None),
        ("fb_fail", "[Run 1](#run-1--2026-11-18)", "### Run 1 — 2026-11-18\n\n- Result: Suite FAIL.\n", None, False, "FAIL"),
        ("fb_recovered", "[Run 2](#run-2--2026-11-18)", "### Run 1 — 2026-11-18\n\n- Result: Suite FAIL.\n\n### Run 2 — 2026-11-18\n\n- Result: AC-001-1 `PASS`, AC-001-2 `PASS`\n", None, True, None),
        ("fb_regressed", "[Run 1](#run-1--2026-11-18)", "### Run 1 — 2026-11-18\n\n- Result: AC-001-1 `PASS`, AC-001-2 `PASS`\n\n### Run 2 — 2026-11-18\n\n- Result: Regression suite FAIL.\n", None, False, "FAIL"),
        ("dup_run_heading", "[Run 1](#run-1--2026-11-18)", "### Run 1 — 2026-11-18\n\n- Result: AC-001-1 `PASS`, AC-001-2 `PASS`\n\n### Run 1 — 2026-11-18\n\n- Result: AC-001-1 `PASS`, AC-001-2 `PASS`\n", None, False, "duplicate execution run heading slug"),
    ],
)
def test_verification_execution_runs(
    tmp_path: Path, case: str, exec_ref: str, exec_ev: str, ac2_ref_override: str | None, expect_valid: bool, err_substr: str | None
) -> None:
    files = _make_package_files(status="In-Testing", execution_ref=exec_ref, execution_evidence=exec_ev)
    if ac2_ref_override:
        files = _patch(files, f"{_PKG}/verification.md",
                       f"### AC-001-2 (REQ-001)\n\n- Method: Unit test with `count=-1`.\n- Expected outcome: Raises `ValueError`.\n- Execution: {exec_ref}",
                       f"### AC-001-2 (REQ-001)\n\n- Method: Unit test with `count=-1`.\n- Expected outcome: Raises `ValueError`.\n- Execution: {ac2_ref_override}")
    res = _check_pkg(tmp_path, case, files)
    if expect_valid:
        assert res["valid"] is True, res["errors"]
    else:
        _assert_fails(res, err_substr or "")


def test_planned_checks_gate2_phantom_and_dot_pkg(tmp_path: Path) -> None:
    files_npc = _make_package_files(status="Planning", first_entered="Never", task_checked=False, execution_ref="Not run.", execution_evidence="No checks have been executed.")
    files_npc[f"{_PKG}/verification.md"] = "# Verification\n\n### AC-001-1 (REQ-001)\n\n- Method: T.\n\n### AC-001-2 (REQ-001)\n\n- Method: T.\n\n## Execution evidence\n\nNo checks have been executed.\n"
    _assert_fails(_check_pkg(tmp_path, "no_pc", files_npc, target_rel=_PKG), "Planned checks")

    _assert_fails(_check_pkg(tmp_path, "stray_nr", _append(_make_package_files(), f"{_PKG}/verification.md", "\n- Execution: Not run\n")), "Not run")
    _assert_fails(_check_pkg(tmp_path, "g2_ph", _patch(_make_package_files(), f"{_PKG}/tasks.md", "\n\n- Backward scope check:", "\n| REQ-001 | AC-001-9 | [Rationale](./decisions.md#architectural-rationale) | [Boundaries](./design.md#boundaries-and-recovery) | [Task 1](#task-1-implement-validation) | [AC-001-2](./verification.md#ac-001-2-req-001) | PASS |\n\n- Backward scope check:")), "phantom AC 'AC-001-9'")
    _assert_fails(_check_pkg(tmp_path, "g2_mm", _patch(_make_package_files(), f"{_PKG}/tasks.md", "| REQ-001 | AC-001-2 |", "| REQ-002 | AC-001-2 |")), "REQ-002", "AC-001-2")

    dot_files = _make_package_files(feature_id=".draft", status="In-Testing", first_entered="Never")
    res_dot = _check_pkg(tmp_path, "dot", dot_files, target_rel="docs/specs/.draft")
    assert res_dot["packages"] == [".draft"]
    _assert_fails(res_dot, "First entered In-Testing")


def test_brownfield_index_spaced_hyphen_and_emdash_ranges(tmp_path: Path) -> None:
    assert _expand_id_cell("`REQ-033`..`REQ-037`", "REQ") == {"REQ-033", "REQ-034", "REQ-035", "REQ-036", "REQ-037"}
    assert _expand_id_cell("REQ-033–REQ-037", "REQ") == {"REQ-033", "REQ-034", "REQ-035", "REQ-036", "REQ-037"}
    assert _expand_id_cell("REQ-033—REQ-035", "REQ") == {"REQ-033", "REQ-034", "REQ-035"}
    assert _expand_id_cell("`REQ-033` - `REQ-037`", "REQ") == {"REQ-033", "REQ-037"}
    assert _expand_id_cell("`ADR-001`..`ADR-003`", "ADR") == {"ADR-001", "ADR-002", "ADR-003"}
    assert _expand_id_cell("`ADR-001` - `ADR-003`", "ADR") == {"ADR-001", "ADR-003"}
    assert _expand_id_cell("REQ-037..REQ-033", "REQ") == {"REQ-037", "REQ-033"}

    def _range_pkg(fid: str, start: int, end: int, idx_cell: str, *, status: str = "In-Testing") -> dict[str, str]:
        f = _make_package_files(feature_id=fid, status=status, req_id=f"REQ-{start:03d}", ac_num=f"{start:03d}")
        pkg = f"docs/specs/{fid}"
        extra = "".join(f"### REQ-{n:03d}: Extra {n}\n\n- Source intent: User.\n- Statement: WHEN x, THE y SHALL {n}.\n- AC-{n:03d}-1 — Success: Ok.\n\n" for n in range(start + 1, end + 1))
        f = _patch(f, f"{pkg}/spec.md", "## Assumptions and owner-deferred questions", extra + "## Assumptions and owner-deferred questions")
        for d in ("decisions.md", "design.md", "tasks.md", "verification.md"):
            f = _append(f, f"{pkg}/{d}", "\nCovers: " + ", ".join(f"REQ-{n:03d}" for n in range(start + 1, end + 1)) + ".\n")
        for n in range(start + 1, end + 1):
            f = _patch(f, f"{pkg}/tasks.md", "- Covers: ", f"- Covers: REQ-{n:03d} / AC-{n:03d}-1, ")
            f = _patch(f, f"{pkg}/tasks.md", "\n\n- Backward scope check:", f"\n| REQ-{n:03d} | AC-{n:03d}-1 | [Rationale](./decisions.md#architectural-rationale) | [Interfaces](./design.md#interfaces-and-flow) | [Task 1](#task-1-implement-validation) | [AC-{n:03d}-1](./verification.md#ac-{n:03d}-1-req-{n:03d}) | PASS — verified |\n\n- Backward scope check:")
            f = _patch(f, f"{pkg}/verification.md", "## Execution evidence", f"### AC-{n:03d}-1 (REQ-{n:03d})\n\n- Method: Unit.\n- Expected outcome: Ok.\n- Execution: [Run 1](#run-1--2026-11-18)\n\n## Execution evidence")
            f = _patch(f, f"{pkg}/verification.md", f"AC-{start:03d}-2 `PASS`", f"AC-{start:03d}-2 `PASS`, AC-{n:03d}-1 `PASS`")
        return _patch(f, "docs/specs/INDEX.md", f"| REQ-{start:03d} |", f"| {idx_cell} |")

    assert _check_pkg(tmp_path, "dotdot", _range_pkg("2026-11-18-range-dotdot", 33, 37, "`REQ-033`..`REQ-037`"))["valid"] is True
    assert _check_pkg(tmp_path, "emdash", _range_pkg("2026-11-18-range-emdash", 33, 35, "REQ-033—REQ-035"))["valid"] is True

    legacy = _range_pkg("2026-10-01-legacy-range", 33, 37, "`REQ-033` - `REQ-037`")
    clean = _make_package_files(feature_id="2026-11-18-new-clean", req_id="REQ-038", ac_num="038")
    idx_bf = (
        "# Feature specifications\n\n| Feature ID | Title | Status | REQ IDs | ADR IDs | Specification |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| 2026-10-01-legacy-range | Legacy | In-Testing | `REQ-033` - `REQ-037` | None | [spec](./2026-10-01-legacy-range/spec.md) |\n"
        "| 2026-11-18-new-clean | Clean | In-Testing | REQ-038 | None | [spec](./2026-11-18-new-clean/spec.md) |\n"
    )
    ws_bf = tmp_path / "ws_brownfield"
    _write_tree(ws_bf, {**legacy, **clean, "docs/specs/INDEX.md": idx_bf})
    assert validate_workspace(ws_bf / "docs/specs/2026-11-18-new-clean")["valid"] is True
    _assert_fails(validate_workspace(ws_bf, force_all=True), "ambiguous ' - ' separator in catalog row for '2026-10-01-legacy-range'")

    adr_amb = _make_package_files(
        feature_id="2026-11-18-adr-ambig",
        adr_block="## ADR-001: A\n\n- Governs: REQ-001\n- State: Accepted\n\n## ADR-002: B\n\n- Governs: REQ-001\n- State: Accepted\n\n",
        adr_index="`ADR-001` - `ADR-002`",
    )
    _assert_fails(_check_pkg(tmp_path, "adr_amb", adr_amb), "ambiguous ' - ' separator in catalog row for '2026-11-18-adr-ambig'")

    pre_v3 = _range_pkg("2025-05-01-pre-v3", 33, 34, "`REQ-033` - `REQ-034`", status="In-Progress")
    pre_v3 = _patch(pre_v3, "docs/specs/2025-05-01-pre-v3/spec.md", "- First entered In-Testing: 2026-11-18\n", "")
    assert _check_pkg(tmp_path, "pre_v3_all", pre_v3, force_all=True)["valid"] is True
    _assert_fails(_check_pkg(tmp_path, "pre_v3_single", pre_v3, target_rel="docs/specs/2025-05-01-pre-v3"), "ambiguous ' - ' separator")


def test_backticked_legacy_and_unrelated_adr_isolation(tmp_path: Path) -> None:
    assert DECLARED_REQ_RE.findall("### `REQ-033` — Legacy Title\n") == ["REQ-033"]
    assert DECLARED_ADR_RE.findall("## `ADR-001` — Legacy Decision\n") == ["ADR-001"]

    legacy_a = _make_package_files(feature_id="2026-10-01-legacy-a", req_id="REQ-001", ac_num="001",
                                   adr_block="## `ADR-001` — Legacy Decision\n\n- Governs: REQ-001\n- State: Accepted\n\n", adr_index="ADR-001")
    legacy_a = _patch(legacy_a, "docs/specs/2026-10-01-legacy-a/spec.md", "### REQ-001: Validate sample input", "### `REQ-001` — Legacy Title")
    legacy_b = _make_package_files(feature_id="2026-10-02-legacy-b", req_id="REQ-002", ac_num="002",
                                   adr_block="## ADR-001: Choice\n\n- Governs: REQ-002\n- State: Accepted\n\n", adr_index="ADR-001")
    new_ok = _make_package_files(feature_id="2026-11-18-new-feat", req_id="REQ-038", ac_num="038",
                                 adr_block="## ADR-006: Choice\n\n- Governs: REQ-038\n- State: Accepted\n\n", adr_index="ADR-006")
    new_ok = _patch(new_ok, "docs/specs/2026-11-18-new-feat/tasks.md", "[ADR-001](./decisions.md#adr-001-choice)", "[ADR-006](./decisions.md#adr-006-choice)", count=-1)
    idx_ok = (
        "# Feature specifications\n\n| Feature ID | Title | Status | REQ IDs | ADR IDs | Specification |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| 2026-10-01-legacy-a | A | In-Testing | REQ-001 | ADR-001 | [spec](./2026-10-01-legacy-a/spec.md) |\n"
        "| 2026-10-02-legacy-b | B | In-Testing | REQ-002 | ADR-001 | [spec](./2026-10-02-legacy-b/spec.md) |\n"
        "| 2026-11-18-new-feat | New | In-Testing | REQ-038 | ADR-006 | [spec](./2026-11-18-new-feat/spec.md) |\n"
    )
    ws_ok = tmp_path / "bf_adr_ok"
    _write_tree(ws_ok, {**legacy_a, **legacy_b, **new_ok, "docs/specs/INDEX.md": idx_ok})
    assert validate_workspace(ws_ok / "docs/specs/2026-11-18-new-feat")["valid"] is True
    _assert_fails(validate_workspace(ws_ok, force_all=True), "Duplicate declared ADR ADR-001")

    new_dup_req = _make_package_files(feature_id="2026-11-18-dup-req", req_id="REQ-001", ac_num="001")
    idx_req = idx_ok.replace("| 2026-11-18-new-feat | New | In-Testing | REQ-038 | ADR-006 | [spec](./2026-11-18-new-feat/spec.md) |",
                             "| 2026-11-18-dup-req | Dup | In-Testing | REQ-001 | None | [spec](./2026-11-18-dup-req/spec.md) |")
    _assert_fails(_check_pkg(tmp_path, "dup_req_bf", {**legacy_a, **new_dup_req, "docs/specs/INDEX.md": idx_req}, target_rel="docs/specs/2026-11-18-dup-req"), "Duplicate declared REQ REQ-001")

    new_dup_adr = _make_package_files(feature_id="2026-11-18-dup-adr", req_id="REQ-038", ac_num="038",
                                      adr_block="## ADR-001: Choice\n\n- Governs: REQ-038\n- State: Accepted\n\n", adr_index="ADR-001")
    _assert_fails(_check_pkg(tmp_path, "dup_adr_bf", {**legacy_a, **new_dup_adr, "docs/specs/INDEX.md": idx_ok.replace("ADR-006", "ADR-001").replace("2026-11-18-new-feat", "2026-11-18-dup-adr")}, target_rel="docs/specs/2026-11-18-dup-adr"), "Duplicate declared ADR ADR-001")


def test_skill_md_and_antigravity_reference_links_resolve() -> None:
    skill_md = PLUGIN_ROOT / "skills" / "spec-driven" / "SKILL.md"
    antigravity_md = PLUGIN_ROOT / "skills" / "spec-driven" / "references" / "antigravity.md"
    doc_paths = [
        PLUGIN_ROOT / "README.md",
        PLUGIN_ROOT / "c4-spec-driven.md",
        PLUGIN_ROOT / "rules" / "spec-driven.md",
        skill_md,
        *sorted((PLUGIN_ROOT / "skills" / "spec-driven" / "references").glob("*.md")),
    ]
    slug_cache: dict[Path, set[str]] = {}
    skill_targets: list[str] = []
    for doc_path in doc_paths:
        assert doc_path.is_file()
        cleaned = strip_inline_code(strip_fenced_code_blocks(doc_path.read_text(encoding="utf-8")), "code")
        for m in LINK_RE.finditer(cleaned):
            target = m.group(2).strip("<>")
            if doc_path == skill_md:
                skill_targets.append(target)
            if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target):
                continue
            rel_part, _, anchor = target.partition("#")
            dest = (PLUGIN_ROOT / rel_part.lstrip("/")).resolve() if rel_part.startswith("/") else ((doc_path.parent / rel_part).resolve() if rel_part else doc_path.resolve())
            assert dest.exists(), f"Broken link '{target}' in {doc_path.relative_to(PLUGIN_ROOT)}"
            if anchor and dest.suffix.lower() == ".md":
                slug_cache.setdefault(dest, extract_heading_slugs(dest.read_text(encoding="utf-8")))
                assert anchor in slug_cache[dest], f"Broken anchor '#{anchor}' in '{target}'"

    assert "references/antigravity.md" in skill_targets
    skill_text, anti_text = skill_md.read_text(encoding="utf-8"), antigravity_md.read_text(encoding="utf-8")
    assert "spec-review" in skill_text and "design-review" in skill_text and "(new)" in skill_text
    assert "when running inside Google Antigravity" in skill_text
    assert "Phase-split context hygiene" in skill_text and "code-review" in skill_text
    for host_only_token in ("invoke_subagent", "ConversationService", "CreateConversation", "diff-auditor", "prepare_code_review.py"):
        assert host_only_token not in skill_text, f"SKILL.md leaked Antigravity/external token: {host_only_token}"
    assert "spec-review" in anti_text and "design-review" in anti_text
    for required_anti in (
        'Model="flash"',
        "Gemini Hydrogen (High)",
        "CreateConversation",
        "ANTIGRAVITY_PROJECT_ID",
        "Three-phase thread handoff",
        "/goal",
    ):
        assert required_anti in anti_text, f"antigravity.md missing required handoff/tier contract: {required_anti}"


def test_provisional_and_ac_backtick_parity(tmp_path: Path) -> None:
    assert PROVISIONAL_REQ_RE.findall("### `REQ-033`: Legacy [PROVISIONAL]\n") == ["REQ-033"]
    assert PROVISIONAL_REQ_RE.findall("### REQ-033: Normal [PROVISIONAL]\n") == ["REQ-033"]
    assert PROVISIONAL_REQ_RE.findall("### `REQ-033`: Settled\n") == []
    assert AC_DECL_RE.findall("- `AC-001-1` — Success\n") == ["AC-001-1"]
    assert PROVISIONAL_AC_RE.findall("- `AC-001-2` — Deferred [PROVISIONAL]\n") == ["AC-001-2"]
    assert VERIF_AC_HEADING_RE.findall("### `AC-001-1` (REQ-001)\n") == ["AC-001-1"]

    files = _patch(_make_package_files(), f"{_PKG}/spec.md", "- AC-001-1", "- `AC-001-1`")
    files = _patch(files, f"{_PKG}/verification.md", "### AC-001-1 (REQ-001)", "### `AC-001-1` (REQ-001)")
    assert _check_pkg(tmp_path, "ac_bt", files)["valid"] is True


@pytest.mark.parametrize(
    "case,tasks_body,expect_valid,err_substr",
    [
        ("disjoint", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/auth.py`, `tests/test_auth.py`\n- Dependencies: None\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: src/billing.py, tests/test_billing.py\n- Dependencies: none\n- Blocked by: `None`\n", True, None),
        ("missing_files", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/a.py`\n- Dependencies: None\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Dependencies: None\n", False, "missing required '- Files:' write-set"),
        ("blank_files", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/a.py`\n- Dependencies: None\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: \n- Dependencies: None\n", False, "missing required '- Files:' write-set"),
        ("explicit_none", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/a.py`\n- Dependencies: None\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: None\n- Dependencies: None\n", True, None),
        ("overlap_file", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/auth.py`, `tests/test_shared.py`\n- Dependencies: None\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/billing.py`, tests/test_shared.py\n- Dependencies: None\n", False, "overlapping '- Files:' write-set (tests/test_shared.py)"),
        ("serialized_dep", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/shared.py`\n- Dependencies: None\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/shared.py`\n- Dependencies: Task 1\n", True, None),
        ("serialized_blk", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/shared.py`\n- Dependencies: None\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/shared.py`\n- Blocked by: Task 1\n", True, None),
        ("omitted_defaults", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/a.py`\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/a.py`\n", False, "overlapping '- Files:' write-set"),
        ("punct_defaults", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/a.py`\n- Dependencies: `None.`\n- Blocked by: N/A;\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Dependencies: -\n- Blocked by: ``\n", False, "missing required '- Files:' write-set"),
        ("ext_blocked", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/a.py`\n- Dependencies: None\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/a.py`\n- Blocked by: ADR-002 decision\n", True, None),
        ("transitive_chain", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Dependencies: None\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/app.py`\n- Dependencies: Task 1\n\n## Task 3: Third\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/app.py`\n- Dependencies: Task 2\n", True, None),
        ("fork_overlap", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Dependencies: None\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/shared.py`\n- Dependencies: Task 1\n\n## Task 3: Third\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/shared.py`\n- Dependencies: Task 1\n", False, "Task 3: Third"),
        ("t1_vs_t10", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/a.py`\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/a.py`\n- Dependencies: Task 10\n", False, "overlapping '- Files:' write-set"),
        ("norm_overlap", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: [retry](src/retry.py)\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `./src/retry.py::compute_backoff`\n", False, "(src/retry.py)"),
        ("dir_overlap", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/auth/`\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/auth/token.py`\n", False, "overlapping '- Files:' write-set"),
        ("dir_sibling_ok", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/auth`\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/auth_v2.py`\n", True, None),
        ("blocked_vs_third", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/a.py`\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/shared.py`\n- Blocked by: Task 1\n\n## Task 3: Third\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/shared.py`\n", False, "Task 3: Third"),
        ("root_dot", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `.`\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/a.py`\n", False, "overlapping '- Files:' write-set"),
        ("root_dot_slash", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `./`\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/a.py`\n", False, "overlapping '- Files:' write-set"),
        ("glob_doublestar", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/**/*.py`\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/sub/mod.py`\n", False, "overlapping '- Files:' write-set"),
        ("glob_star", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `scripts/*.py`\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `scripts/common.py`\n", False, "overlapping '- Files:' write-set"),
        ("glob_nested", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/**/*.py`\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/sub/*.py`\n", False, "overlapping '- Files:' write-set"),
        ("glob_disjoint", "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `scripts/*.py`\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n- Files: `tests/*.py`\n", True, None),
    ],
)
def test_parallel_tasks_files_write_set_validation(
    tmp_path: Path, case: str, tasks_body: str, expect_valid: bool, err_substr: str | None
) -> None:
    files = _make_package_files()
    files[f"{_PKG}/tasks.md"] = _make_tasks_md(tasks_body)
    res = _check_pkg(tmp_path, case, files)
    if expect_valid:
        assert res["valid"] is True, res["errors"]
    else:
        _assert_fails(res, err_substr or "")


def test_brownfield_and_planning_missing_files_gating(tmp_path: Path) -> None:
    body_no_files = "## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n"
    for st in ("In-Progress", "Verified"):
        files = _make_package_files(
            status=st,
            first_entered="Never" if st == "In-Progress" else "2026-11-18",
            task_checked=(st == "Verified"),
            execution_ref="Not run." if st == "In-Progress" else "[Run 1](#run-1--2026-11-18)",
            execution_evidence="No checks have been executed." if st == "In-Progress" else None,
            real_world_obs="Confirmed in prod." if st == "Verified" else "No real-world confirmation has been recorded.",
        )
        files[f"{_PKG}/tasks.md"] = _make_tasks_md(body_no_files)
        assert _check_pkg(tmp_path, f"bf_{st}", files, force_all=True)["valid"] is True
        _assert_fails(_check_pkg(tmp_path, f"bf_s_{st}", files, target_rel=_PKG), "missing required '- Files:' write-set")

    files_pf = _make_package_files()
    files_pf[f"{_PKG}/tasks.md"] = _make_tasks_md("## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/a.py`\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-2\n")
    _assert_fails(_check_pkg(tmp_path, "partial_files", files_pf, force_all=True), "Task 2: Second", "missing required '- Files:' write-set")

    files_po = _make_package_files(status="Planning", first_entered="Never", gate1_status="UNCHECKED", gate2_status="UNCHECKED", gate2_extra_status="UNCHECKED", task_checked=False, execution_ref="Not run.", execution_evidence="No checks have been executed.")
    files_po[f"{_PKG}/tasks.md"] = _make_tasks_md("## Task 1: First\n\n- [ ] Todo.\n- Covers: REQ-001 / AC-001-1\n\n## Task 2: Second\n\n- [ ] Todo.\n- Covers: REQ-001 / AC-001-2\n")
    assert _check_pkg(tmp_path, "plan_omit", files_po)["valid"] is True
    files_po[f"{_PKG}/tasks.md"] = _make_tasks_md("## Task 1: First\n\n- [ ] Todo.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/shared.py`\n\n## Task 2: Second\n\n- [ ] Todo.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/shared.py`\n")
    _assert_fails(_check_pkg(tmp_path, "plan_ov", files_po), "overlapping '- Files:' write-set")


def test_gate1_and_gate2_require_concrete_evidence_and_traceability_cells(tmp_path: Path) -> None:
    for bad_ev in ("", "-", "—", "N/A", "None"):
        files = _make_package_files(status="Planning", first_entered="Never", include_derived=False)
        files = _patch(files, f"{_PKG}/decisions.md", "| Codebase grounding | PASS | Inspected `src/app.py`. |", f"| Codebase grounding | PASS | {bad_ev} |")
        for stg in ("gate1", "full"):
            _assert_fails(_check_pkg(tmp_path, f"g1_{stg}_{bad_ev or 'b'}", files, target_rel=_PKG, stage=stg), "Gate 1", "evidence")

    plan_files = _make_package_files(status="Planning", first_entered="Never", gate1_status="UNCHECKED", gate2_status="UNCHECKED", gate2_extra_status="UNCHECKED", task_checked=False, execution_ref="Not run.", execution_evidence="No checks have been executed.")
    plan_files = _patch(plan_files, f"{_PKG}/decisions.md", "| Codebase grounding | UNCHECKED | Inspected `src/app.py`. |", "| Codebase grounding | UNCHECKED | |")
    plan_files = _patch(plan_files, f"{_PKG}/tasks.md", "| REQ-001 | AC-001-1 | [Rationale](./decisions.md#architectural-rationale) |", "| REQ-001 | AC-001-1 | |")
    assert _check_pkg(tmp_path, "ws_plan_un", plan_files)["valid"] is True

    files_3col = _make_package_files()
    files_3col[f"{_PKG}/tasks.md"] = "# Tasks\n\n## Task 1: Implement validation\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1, AC-001-2\n- Files: `src/app.py`\n\n## Gate 2\n\n| Requirement | AC | Status / reason |\n| --- | --- | --- |\n| REQ-001 | AC-001-1 | PASS |\n| REQ-001 | AC-001-2 | PASS |\n\n- Backward scope check: PASS\n- Reference and catalog consistency: PASS\n"
    _assert_fails(_check_pkg(tmp_path, "g2_3col", files_3col), "expected 7 columns")

    for col_name, orig_val in (
        ("ADR or rationale", "[Rationale](./decisions.md#architectural-rationale)"),
        ("Design", "[Interfaces](./design.md#interfaces-and-flow)"),
        ("Task", "[Task 1](#task-1-implement-validation)"),
        ("Planned verification", "[AC-001-1](./verification.md#ac-001-1-req-001)"),
    ):
        for bad_cell in ("", "-", "—", "N/A", "None"):
            _assert_fails(_check_pkg(tmp_path, f"c_{col_name[:3]}_{bad_cell or 'b'}", _patch(_make_package_files(), f"{_PKG}/tasks.md", orig_val, bad_cell)), col_name)


def test_opt_in_check_paths_flag(tmp_path: Path) -> None:
    files = _patch(_make_package_files(), f"{_PKG}/tasks.md", "- Dependencies: None", "- Files: `src/app.py`, `tests/test_app.py`\n- Dependencies: None")
    _write_tree(tmp_path, files)
    assert validate_workspace(tmp_path)["valid"] is True
    _assert_fails(validate_workspace(tmp_path, check_paths=True), "cited path 'src/app.py' does not exist")
    assert main([str(tmp_path), "--check-paths"]) == 1

    _write_tree(tmp_path, {"src/app.py": "def run(c: int) -> bool:\n    return c >= 0\n", "tests/test_app.py": "def test_ok():\n    assert 1 == 1\n"})
    assert validate_workspace(tmp_path, check_paths=True)["valid"] is True
    assert main([str(tmp_path), "--check-paths"]) == 0

    glob_files = _patch(_patch(_make_package_files(), f"{_PKG}/tasks.md", "- Dependencies: None", "- Files: `src/*.py`\n- Dependencies: None"), f"{_PKG}/design.md", "`src/app.py::run`", "None")
    ws_glob = tmp_path / "glob_ws"
    _write_tree(ws_glob, glob_files)
    _assert_fails(validate_workspace(ws_glob, check_paths=True), "matched no existing files")
    _write_tree(ws_glob, {"src/app.py": "x = 1\n"})
    assert validate_workspace(ws_glob, check_paths=True)["valid"] is True

    esc_files = _patch(_patch(_make_package_files(), f"{_PKG}/design.md", "`src/app.py::run`", "N/A"), f"{_PKG}/tasks.md", "- Dependencies: None", "- Files: None, `../../../../etc/passwd`\n- Dependencies: None")
    _assert_fails(_check_pkg(tmp_path, "esc_files", esc_files, check_paths=True), "escapes workspace root")


def test_empty_specs_dir_with_header_only_index_fails_zero_targets(tmp_path: Path) -> None:
    ws = tmp_path / "zero_targets"
    _write_tree(ws, {"docs/specs/INDEX.md": "# Feature specifications\n\n| Feature ID | Title | Status | REQ IDs | ADR IDs | Specification |\n| --- | --- | --- | --- | --- | --- |\n"})
    _assert_fails(validate_workspace(ws), "No specification packages found")
    assert main([str(ws)]) == 1


def test_check_paths_new_marker_lifecycle_and_overlap(tmp_path: Path) -> None:
    assert _parse_file_token("[mod](src/linked_new.py) (new)") == ("src/linked_new.py", True)

    for st in ("Planning", "In-Progress"):
        files = _make_package_files(status=st, first_entered="Never", task_checked=False, execution_ref="Not run.", execution_evidence="No checks have been executed.")
        files = _patch(files, f"{_PKG}/design.md", "`src/app.py::run`", "`src/existing.py`, `src/new_mod.py::NewSym` (new), `src/inside_ticks.py (new)`")
        files = _patch(files, f"{_PKG}/tasks.md", "- Dependencies: None", "- Files: `src/existing.py`, `src/new_pkg/*.py` (new), `src/linked_new.py` (new)\n- Dependencies: None")
        assert _check_pkg(tmp_path, f"new_ok_{st}", {**files, "src/existing.py": "ok = True\n"}, check_paths=True)["valid"] is True

    files_mix = _patch(_make_package_files(status="Planning", first_entered="Never", task_checked=False, execution_ref="Not run.", execution_evidence="No checks have been executed."),
                       f"{_PKG}/design.md", "`src/app.py::run`", "`src/new_mod.py` (new), `src/new_mod.py`, `src/missing_brownfield.py`")
    _assert_fails(_check_pkg(tmp_path, "new_mixed", files_mix, check_paths=True), "src/new_mod.py", "src/missing_brownfield.py")

    files_esc = _patch(_patch(_make_package_files(status="Planning", first_entered="Never", task_checked=False, execution_ref="Not run.", execution_evidence="No checks have been executed."),
                              f"{_PKG}/design.md", "`src/app.py::run`", "None"), f"{_PKG}/tasks.md", "- Dependencies: None", "- Files: `../../../../etc/passwd` (new)\n- Dependencies: None")
    _assert_fails(_check_pkg(tmp_path, "new_esc", files_esc, check_paths=True), "escapes workspace root")

    for label, f1, f2 in (("both_new", "`src/new_mod.py` (new)", "`src/new_mod.py` (new)"), ("new_and_bare", "`src/new_mod.py` (new)", "`src/new_mod.py`")):
        files_ov = _make_package_files(status="Planning", first_entered="Never", task_checked=False, execution_ref="Not run.", execution_evidence="No checks have been executed.")
        files_ov[f"{_PKG}/tasks.md"] = _make_tasks_md(f"## Task 1: First\n\n- [ ] Todo.\n- Covers: REQ-001 / AC-001-1\n- Files: {f1}\n\n## Task 2: Second\n\n- [ ] Todo.\n- Covers: REQ-001 / AC-001-2\n- Files: {f2}\n")
        _assert_fails(_check_pkg(tmp_path, f"new_ov_{label}", files_ov), "overlapping '- Files:' write-set")

    for st in ("In-Testing", "Verified"):
        files_done = _make_package_files(status=st, first_entered="2026-11-18", real_world_obs="Confirmed in production." if st == "Verified" else "No real-world confirmation has been recorded.")
        files_done = _patch(files_done, f"{_PKG}/design.md", "`src/app.py::run`", "`src/new_mod.py` (new)")
        files_done = _patch(files_done, f"{_PKG}/tasks.md", "- Dependencies: None", "- Files: `src/new_pkg/*.py` (new)\n- Dependencies: None")
        _assert_fails(_check_pkg(tmp_path, f"new_done_{st}", files_done, check_paths=True), "src/new_mod.py", "src/new_pkg/*.py")


def test_task_covers_requirement_backward_scope(tmp_path: Path) -> None:
    for bad_covers in ("", "- Covers: None\n"):
        files = _make_package_files()
        files[f"{_PKG}/tasks.md"] = _make_tasks_md(f"## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1, AC-001-2\n- Files: `src/a.py`\n\n## Task 2: Second\n\n- [x] Gold.\n{bad_covers}- Files: `src/b.py`\n")
        _assert_fails(_check_pkg(tmp_path, f"miss_cov_{bool(bad_covers)}", files, target_rel=_PKG), "Task 2: Second", "missing required '- Covers: REQ-NNN'")

    files_ph = _make_package_files()
    files_ph[f"{_PKG}/tasks.md"] = _make_tasks_md("## Task 1: First\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1, AC-001-9\n- Files: `src/a.py`\n\n## Task 2: Second\n\n- [x] Ok.\n- Covers: REQ-999 / AC-001-2\n- Files: `src/b.py`\n")
    _assert_fails(_check_pkg(tmp_path, "ph_cov", files_ph, target_rel=_PKG), "unknown requirement 'REQ-999'", "unknown/phantom AC 'AC-001-9'")

    # Cross-REQ AC typo: REQ-001 / AC-002-1 without parent REQ-002 fails
    files_cross = _make_package_files()
    files_cross = _patch(files_cross, "docs/specs/INDEX.md", "| REQ-001 |", "| REQ-001, REQ-002 |")
    files_cross = _patch(
        files_cross,
        f"{_PKG}/spec.md",
        "## Assumptions and owner-deferred questions",
        "### REQ-002: Second\n\n- Source intent: User.\n- Statement: WHEN b, THE y SHALL c.\n- AC-002-1 — Success: Ok.\n\n## Assumptions and owner-deferred questions",
    )
    for d in ("decisions.md", "design.md"):
        files_cross = _append(files_cross, f"{_PKG}/{d}", "\nREQ-002.\n")
    files_cross = _patch(
        files_cross,
        f"{_PKG}/verification.md",
        "## Execution evidence",
        "### AC-002-1 (REQ-002)\n\n- Method: Unit.\n- Expected outcome: Ok.\n- Execution: [Run 1](#run-1--2026-11-18)\n\n## Execution evidence",
    )
    files_cross = _patch(files_cross, f"{_PKG}/verification.md", "AC-001-2 `PASS`", "AC-001-2 `PASS`, AC-002-1 `PASS`")
    files_cross[f"{_PKG}/tasks.md"] = (
        "# Tasks: Sample feature\n\nSources: [spec.md](./spec.md), [design.md](./design.md)\n\n"
        "## Task 1: Cross mismatch\n\n- [x] Ok.\n- Covers: REQ-001 / AC-001-1, AC-001-2, AC-002-1\n- Files: `src/a.py`\n\n"
        "## Gate 2: traceability and readiness\n\n"
        "| Requirement | AC | ADR or rationale | Design | Task | Planned verification | Status / reason |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n"
        "| REQ-001 | AC-001-1 | [Rationale](./decisions.md#architectural-rationale) | [Interfaces](./design.md#interfaces-and-flow) | [Task 1](#task-1-cross-mismatch) | [AC-001-1](./verification.md#ac-001-1-req-001) | PASS |\n"
        "| REQ-001 | AC-001-2 | [Rationale](./decisions.md#architectural-rationale) | [Boundaries](./design.md#boundaries-and-recovery) | [Task 1](#task-1-cross-mismatch) | [AC-001-2](./verification.md#ac-001-2-req-001) | PASS |\n"
        "| REQ-002 | AC-002-1 | [Rationale](./decisions.md#architectural-rationale) | [Interfaces](./design.md#interfaces-and-flow) | [Task 1](#task-1-cross-mismatch) | [AC-002-1](./verification.md#ac-002-1-req-002) | PASS |\n\n"
        "- Backward scope check: PASS\n- Reference and catalog consistency: PASS\n"
    )
    _assert_fails(_check_pkg(tmp_path, "cross_req_ac", files_cross, target_rel=_PKG), "without its parent 'REQ-002'")

    files_pl = _make_package_files(status="Planning", first_entered="Never", gate1_status="UNCHECKED", task_checked=False, execution_ref="Not run.", execution_evidence="No checks have been executed.")
    files_pl[f"{_PKG}/tasks.md"] = _make_tasks_md("## Task 1: First\n\n- [ ] Todo.\n\n## Task 2: Second\n\n- [ ] Todo.\n", status="UNCHECKED", extra_status="UNCHECKED")
    assert _check_pkg(tmp_path, "plan_no_cov", files_pl)["valid"] is True


def test_index_column6_spec_and_review_link_compat(tmp_path: Path) -> None:
    spec_checker = pytest.importorskip("spec_checker", reason="ai-review-plugin not installed")
    files = _patch(_make_package_files(), f"{_PKG}/tasks.md", "- Dependencies: None", "- Files: `src/app.py`\n- Dependencies: None")
    files[f"{_PKG}/reviews/spec-v1.json"] = '{"issues": []}\n'
    files = _patch(files, "docs/specs/INDEX.md", "[spec](./2026-11-18-sample-feature/spec.md)", "[spec](./2026-11-18-sample-feature/spec.md) ([review](./2026-11-18-sample-feature/reviews/spec-v1.json))")
    assert _check_pkg(tmp_path, "col6_rev", files)["valid"] is True
    assert spec_checker.verify_active_specification(tmp_path / "col6_rev", verify_evidence=True)["valid"] is True


def test_c4_spec_driven_template_and_contract_parity(tmp_path: Path) -> None:
    c4_text = (PLUGIN_ROOT / "c4-spec-driven.md").read_text(encoding="utf-8")
    templates_text = (PLUGIN_ROOT / "skills" / "spec-driven" / "references" / "templates.md").read_text(encoding="utf-8")
    for st in VALID_STATUSES:
        assert st in c4_text
    for label, text_body in (("templates.md", templates_text), ("c4-spec-driven.md", c4_text)):
        assert "Inversion bound" in text_body, f"{label} missing ADR Inversion bound"
        assert "State × Event" in text_body and "INV-1" in text_body, f"{label} missing stateful projection"
        assert "(new)" in text_body, f"{label} missing (new) path guidance"

    def _gate1_names(md_text: str) -> list[str]:
        m = re.search(r"## Gate 1: normative review\n\n(\|.*?\n)\n```", md_text, re.DOTALL)
        assert m is not None
        rows = [[c.strip() for c in line.strip("| ").split("|")] for line in m.group(1).splitlines() if line.strip().startswith("|")]
        return [r[0] for r in rows[2:]]

    assert _gate1_names(c4_text) == _gate1_names(templates_text)

    blocks = re.findall(r"^### `([^`]+)`[^\n]*\n\n(`{3,4})markdown\n(.*?)\n\2", c4_text, re.MULTILINE | re.DOTALL)
    assert len(blocks) == 6
    feat_id = "2026-11-18-feature-slug"
    extracted = {("docs/specs/INDEX.md" if n == "docs/specs/INDEX.md" else f"docs/specs/{feat_id}/{n}"): b + "\n" for n, _, b in blocks}
    dec_rel = f"docs/specs/{feat_id}/decisions.md"
    extracted[dec_rel] = re.sub(r"## ADR-001:.*?(?=## Gate 1:)", "", extracted[dec_rel], flags=re.DOTALL).replace("| UNCHECKED | |", "| PASS | Grounded in repo. |")
    tasks_rel = f"docs/specs/{feat_id}/tasks.md"
    extracted[tasks_rel] = extracted[tasks_rel].replace("| UNCHECKED |", "| PASS |").replace(": UNCHECKED", ": PASS")
    assert _check_pkg(tmp_path, "c4_parity", extracted)["valid"] is True


def _in_progress_files(**overrides: Any) -> dict[str, str]:
    base: dict[str, Any] = {
        "status": "In-Progress",
        "first_entered": "Never",
        "task_checked": False,
        "execution_ref": "Not run.",
        "execution_evidence": "No checks have been executed.",
    }
    return _make_package_files(**{**base, **overrides})


_NO_HISTORY = "No approval or lifecycle transition has been recorded yet."


@pytest.mark.parametrize(
    "case,doc,old,new,err_substr",
    [
        ("no_history", "spec.md", "- 2026-11-18 (`Planning -> In-Progress`): Approved for test.", _NO_HISTORY, "lifecycle history missing confirmation for In-Progress"),
        ("undated_history", "spec.md", "- 2026-11-18 (`Planning -> In-Progress`)", "- (`Planning -> In-Progress`)", "no dated lifecycle history entry names current status 'In-Progress'"),
        ("other_status", "spec.md", "(`Planning -> In-Progress`)", "(`Planning`)", "no dated lifecycle history entry names current status 'In-Progress'"),
        ("no_source", "spec.md", "- Source intent: User request.\n", "", "REQ-001 states no 'Source intent'"),
        ("blank_source", "spec.md", "- Source intent: User request.\n", "- Source intent:\n", "REQ-001 states no 'Source intent'"),
        ("no_shall", "spec.md", "THE validator SHALL check", "the validator checks", "REQ-001 has no 'Statement' with SHALL"),
        ("no_non_goals", "spec.md", "- Changing unrelated CLI flags.\n", "", "'## Non-goals' section"),
        ("no_boundary", "spec.md", "- AC-001-2 — Boundary/failure:", "- AC-001-3 — Boundary/failure:", "REQ-001 has no boundary/failure criterion AC-001-2"),
        ("dup_ac", "spec.md", "- AC-001-2 — Boundary", "- AC-001-1 — Success: Again.\n- AC-001-2 — Boundary", "duplicate AC-001-1"),
        ("delta_no_previous", "spec.md", "- Source intent: User request.\n", "- Changes: [prior](./spec.md)\n- Source intent: User request.\n", "states no 'Previous contract'"),
        ("uncovered_ac", "tasks.md", "- Covers: REQ-001 / AC-001-1, AC-001-2", "- Covers: REQ-001 / AC-001-1", "no task '- Covers:' AC-001-2"),
        ("wrong_check_link", "tasks.md", "[AC-001-2](./verification.md#ac-001-2-req-001)", "[AC-001-2](./verification.md#ac-001-1-req-001)", "'AC-001-2' links to the planned check for AC-001-1"),
        ("unknown_dep", "tasks.md", "- Dependencies: None", "- Dependencies: Task 9", "references unknown 'Task 9'"),
    ],
)
def test_single_target_authoring_rules(tmp_path: Path, case: str, doc: str, old: str, new: str, err_substr: str) -> None:
    files = _in_progress_files()
    assert _check_pkg(tmp_path, "ok", files, target_rel=_PKG)["errors"] == []
    _assert_fails(_check_pkg(tmp_path, case, _patch(files, f"{_PKG}/{doc}", old, new), target_rel=_PKG), err_substr)


def test_adr_inversion_bound_cycles_and_dates(tmp_path: Path) -> None:
    adr = "## ADR-001: Choice\n\n- Governs: REQ-001\n- State: Accepted\n- Decision: Stdlib.\n"
    for name, extra, ok in (("none", "\n", False), ("bound", "- Inversion bound: above 10k rps.\n\n", True)):
        res = _check_pkg(tmp_path, f"adr_{name}", _in_progress_files(adr_block=adr + extra, adr_index="ADR-001"), target_rel=_PKG)
        assert res["valid"] is ok, res["errors"]
        assert ok or any("ADR-001 states no 'Inversion bound'" in e for e in res["errors"])

    cyc = _in_progress_files()
    cyc[f"{_PKG}/tasks.md"] = _make_tasks_md(
        "## Task 1: First\n\n- [ ] Todo.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/a.py`\n- Dependencies: Task 2\n\n"
        "## Task 2: Second\n\n- [ ] Todo.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/b.py`\n- Dependencies: Task 1\n"
    )
    _assert_fails(_check_pkg(tmp_path, "cycle", cyc, target_rel=_PKG), "dependency cycle")

    _assert_fails(_check_pkg(tmp_path, "bad_date", _make_package_files(first_entered="2026-99-99")), "First entered In-Testing must be")
    for obs, ok in (("Works.", False), ("- 2026-11-19: Confirmed in production by Sam.", True)):
        res = _check_pkg(tmp_path, f"obs_{ok}", _make_package_files(status="Verified", real_world_obs=obs), target_rel=_PKG)
        assert res["valid"] is ok, res["errors"]
        assert ok or any("no dated entry for Verified" in e for e in res["errors"])


def test_result_lines_scope_and_path_token_forms(tmp_path: Path) -> None:
    head = "### Run 1 — 2026-11-18\n\n- Checked: REQ-001 / AC-001-1..2\n- Command: `pytest` (exit code: `0`)\n"
    for name, result, ok in (
        ("shared", "AC-001-1, AC-001-2 PASS", True),
        ("range", "AC-001-1..AC-001-2 `PASS`", True),
        ("emphasis_fail", "AC-001-1 `PASS`, AC-001-2 — **FAIL**", False),
        ("scoped_bare", "PASS", True),
    ):
        res = _check_pkg(tmp_path, f"res_{name}", _make_package_files(execution_evidence=f"{head}- Result: {result}\n"), target_rel=_PKG)
        assert res["valid"] is ok, res["errors"]
        assert ok or any("AC-001-2 latest Result is 'FAIL'" in e for e in res["errors"])

    files = _patch(_make_package_files(), f"{_PKG}/design.md", "`src/app.py::run`", "`src/{app,util}.py`, `src/app.py:10-20`")
    files = _append(files, f"{_PKG}/design.md", "\nTarget: p99<200ms, rps>500.\n")
    assert _check_pkg(tmp_path, "paths", {**files, "src/app.py": "x = 1\n", "src/util.py": "y = 1\n"}, check_paths=True)["errors"] == []


@pytest.mark.parametrize(
    "case,command,result,err_substr",
    [
        ("ok", "- Command: `pytest -q` (exit code: `0`)\n", "PASS", None),
        ("manual", "- Command: N/A — manual inspection\n", "PASS", None),
        ("separate_field", "- Command: `pytest -q`\n- Exit code: 0\n", "PASS", None),
        ("fenced", "- Command:\n  ```bash\n  pytest -q\n  ```\n- Exit code: `0`\n", "PASS", None),
        ("expected_nonzero", "- Command: `cli --bad` (exit code: `2`, expected)\n", "PASS", None),
        ("exit_in_command_text", "- Command: `sh -c 'exit 3' || true` (exit code: `0`)\n", "PASS", None),
        ("plural_list", "- Commands & outcomes:\n  - `gofmt -l cmd`: exit `0` (`0` unformatted files).\n  - `go test ./...`: exited `0`\n", "PASS", None),
        ("flat_list", "- Commands & outcomes:\n\n- `gofmt -l cmd`: exit `0` (`0` files).\n- `go test ./...`: exit `0`\n", "PASS", None),
        ("flat_nonzero", "- Commands:\n- `gofmt -l cmd`: exit `0`\n- `go test ./...`: exit `1`\n", "PASS", "exit code 1"),
        ("header_only", "- Commands:\n- Scope: everything, exit `0`\n", "PASS", "has no '- Command:'"),
        ("bold_plural", "- **Commands**:\n  - `pytest -q` (exit code: `0`)\n", "PASS", None),
        ("plural_nonzero", "- Commands:\n  - `ruff .`: exit `0`\n  - `pytest -q`: exit `1`\n", "PASS", "exit code 1"),
        ("plural_no_exit", "- Commands:\n  - `pytest -q` (3 passed)\n", "PASS", "records no exit code"),
        ("no_command", "", "PASS", "has no '- Command:'"),
        ("blank_command", "- Command:\n", "PASS", "has no '- Command:'"),
        ("no_exit_code", "- Command: `pytest -q`\n", "PASS", "records no exit code"),
        ("nonzero", "- Command: `pytest -q` (exit code: `1`)\n", "PASS", "exit code 1"),
        ("unexpected_nonzero", "- Command: `pytest -q` (exit code: `1`, unexpected)\n", "PASS", "exit code 1"),
        ("expected_after_dash", "- Command: `cli --bad` — exit code: `2` — expected\n", "PASS", None),
        ("expected_in_parens", "- Commands:\n  - `cli --bad`: exited `2` (expected)\n", "PASS", None),
        ("assertion_text", "- Commands:\n  - `pytest -q`: exit `1` (AssertionError: expected 200, got 500)\n", "PASS", "exit code 1"),
        ("assertion_first", "- Command: `pytest -q` (exit code: `1`, expected True but got False)\n", "PASS", "exit code 1"),
        ("expected_value", "- Command: `pytest -q` (exit code: `1`, expected 200 items)\n", "PASS", "exit code 1"),
        ("nested_detail", "- Commands:\n  - `pytest -q`: exit `0`\n    - `tests/test_app.py`: 3 passed\n", "PASS", None),
        ("code_in_header", "- Commands (each exit `0`):\n  - `ruff .`\n  - `pytest -q`\n", "PASS", None),
        ("expected_for_other", "- Command: `pytest` — exit code: `1`, `cli --bad` — exit code: `2` (expected)\n", "PASS", "exit code 1"),
        ("one_of_two_nested", "- Commands:\n  - `ruff .`: exit `0`\n  - `pytest -q` (3 passed)\n", "PASS", "records no exit code"),
        ("one_of_two_flat", "- Commands:\n- `ruff .`: exit `0`\n- `pytest -q` (3 passed)\n", "PASS", "records no exit code"),
        ("list_with_field", "- Commands:\n  - `ruff .`\n  - `pytest -q`\n- Exit code: `0`\n", "PASS", None),
        ("list_with_details", "- Commands:\n  - `pytest -q`\n    - exit `0`, 3 passed\n  - N/A — manual inspection\n", "PASS", None),
        ("code_in_command_text", "- Command: `rg \"exit code 1\" logs/` (exit code: `0`)\n", "PASS", None),
        ("code_only_in_command_text", "- Command: `rg \"exit code 0\" logs/`\n", "PASS", "records no exit code"),
        ("second_nonzero", "- Command: `ruff .` (exit code: `0`), `pytest -q` (exit code: `1`)\n", "PASS", "exit code 1"),
    ],
)
def test_passing_run_needs_command_and_zero_exit(tmp_path: Path, case: str, command: str, result: str, err_substr: str | None) -> None:
    run = f"### Run 1 — 2026-11-18\n\n- Checked: REQ-001 / AC-001-1, AC-001-2\n{command}- Result: AC-001-1 `{result}`, AC-001-2 `{result}` — bad input exits 1.\n"
    files = _make_package_files(execution_evidence=run)
    res = _check_pkg(tmp_path, case, files, target_rel=_PKG)
    if err_substr is None:
        assert res["errors"] == []
    else:
        _assert_fails(res, err_substr)
        assert validate_workspace(tmp_path / case, force_all=True)["valid"] is True


def test_run_evidence_judges_only_the_runs_relied_on(tmp_path: Path) -> None:
    red = "### Run 1 — 2026-11-18\n\n- Checked: AC-001-1, AC-001-2\n- Command: `pytest -q` (exit code: `1`)\n- Result: AC-001-1 `FAIL`, AC-001-2 `FAIL`\n\n"
    green = "### Run 2 — 2026-11-18\n\n- Checked: AC-001-1, AC-001-2\n- Command: `pytest -q` (exit code: `{}`)\n- Result: AC-001-1 `PASS`, AC-001-2 `PASS`\n"
    for code, ok in ((0, True), (1, False)):
        files = _make_package_files(execution_ref="[Run 2](#run-2--2026-11-18)", execution_evidence=red + green.format(code))
        assert _check_pkg(tmp_path, f"rg_{code}", files, target_rel=_PKG)["valid"] is ok

    # A partly failing suite may still prove one AC, but not on a non-zero exit it does not explain.
    mixed = red.replace("AC-001-1 `FAIL`", "AC-001-1 `PASS`") + green.format(0).replace("AC-001-1 `PASS`, ", "").replace("AC-001-1, ", "")
    _assert_fails(_check_pkg(tmp_path, "mixed", _make_package_files(execution_ref="[Run 2](#run-2--2026-11-18)", execution_evidence=mixed), target_rel=_PKG), "Run 1", "exit code 1")


def _git(ws: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args]
    return subprocess.run(cmd, cwd=ws, env=env, check=True, capture_output=True, text=True).stdout


def _commit(ws: Path, files: dict[str, str], msg: str) -> None:
    _write_tree(ws, files)
    _git(ws, "add", "-A")
    _git(ws, "commit", "-q", "-m", msg)


@pytest.fixture
def tested_repo(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """A repo whose spec was drafted, revised, and only then entered In-Testing."""
    ws = tmp_path / "repo"
    ws.mkdir()
    _git(ws, "init", "-q")
    draft = _in_progress_files()
    _commit(ws, _patch(draft, f"{_PKG}/spec.md", "Returns valid outcome", "Returns draft outcome"), "draft")
    _commit(ws, draft, "revise before testing")
    files = _make_package_files()
    _commit(ws, files, "enter In-Testing")
    return ws, files


@pytest.mark.parametrize(
    "case,old,new,err_substr",
    [
        ("ac_edited", "Raises ValueError on negative count.", "Returns 0 on negative count.", "REQ-001 body differs"),
        ("statement_edited", "SHALL check invariants", "SHALL skip invariants", "REQ-001 body differs"),
        ("ac_added", "- AC-001-2 —", "- AC-001-3 — Success: More.\n- AC-001-2 —", "REQ-001 body differs"),
        ("date_reset", "First entered In-Testing: 2026-11-18", "First entered In-Testing: Never", "first recorded as 2026-11-18"),
        ("date_moved", "First entered In-Testing: 2026-11-18", "First entered In-Testing: 2026-12-01", "first recorded as 2026-11-18"),
        ("req_added", "## Assumptions", "### REQ-002: New\n\n- Source intent: User.\n- Statement: THE x SHALL y.\n- AC-002-1 — Success: Ok.\n\n## Assumptions", "REQ-002 was added"),
        ("req_removed", "### REQ-001:", "### REQ-003:", "REQ-001 was removed"),
    ],
)
@pytest.mark.parametrize("committed", [False, True])
def test_frozen_requirements_after_testing(
    tested_repo: tuple[Path, dict[str, str]], case: str, old: str, new: str, err_substr: str, committed: bool
) -> None:
    ws, files = tested_repo
    assert validate_workspace(ws / _PKG)["errors"] == []
    changed = _patch(files, f"{_PKG}/spec.md", old, new)
    _commit(ws, changed, case) if committed else _write_tree(ws, changed)
    _assert_fails(validate_workspace(ws / _PKG), err_substr)
    _assert_fails(validate_workspace(ws / _PKG, stage="gate1"), err_substr)


def test_frozen_check_allows_documented_edits(tested_repo: tuple[Path, dict[str, str]]) -> None:
    ws, files = tested_repo
    spec = f"{_PKG}/spec.md"
    ok = _patch(files, spec, "- Source intent: User request.", "- Current contract: Changed by [delta/REQ-009](./spec.md)\n- Source intent: User request.")
    ok = _patch(ok, spec, "Approved for test.\n", "Approved for test.\n- 2026-12-01 (`In-Testing`): Delta activated.\n")
    ok = _patch(ok, spec, "- Related specifications: None", "- Related specifications: Implemented: Changes [self](./spec.md)")
    _write_tree(ws, ok)
    res = validate_workspace(ws / _PKG)
    assert res["errors"] == [] and res["notes"] == []

    (ws / spec).write_bytes(files[spec].replace("\n", "\r\n").encode("utf-8"))
    assert validate_workspace(ws / _PKG)["errors"] == []

    # Fenced content inside a criterion is part of the contract, and a fenced heading is not a boundary.
    fenced = _patch(files, spec, "negative count.\n", "negative count.\n  ```text\n  ### REQ-777: sample\n  code=1\n  ```\n")
    _write_tree(ws, fenced)
    _assert_fails(validate_workspace(ws / _PKG), "REQ-001 body differs")


def test_frozen_check_reports_when_it_could_not_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    res = _check_pkg(tmp_path, "nogit", _make_package_files(), target_rel=_PKG)
    assert res["valid"] is True and any("frozen REQ/AC check did not run" in n for n in res["notes"])
    assert main([str(tmp_path / "nogit" / _PKG)]) == 0
    assert "NOTE: " in capsys.readouterr().err

    ws = tmp_path / "uncommitted"
    ws.mkdir()
    _git(ws, "init", "-q")
    _commit(ws, _in_progress_files(), "draft")
    assert validate_workspace(ws / _PKG)["notes"] == []
    _write_tree(ws, _make_package_files())
    res = validate_workspace(ws / _PKG)
    assert res["valid"] is True and any("no commit records" in n for n in res["notes"])


def test_frozen_check_ignores_inherited_git_env(tested_repo: tuple[Path, dict[str, str]], monkeypatch: pytest.MonkeyPatch) -> None:
    ws, files = tested_repo
    monkeypatch.setenv("GIT_DIR", ".git")
    monkeypatch.setenv("GIT_WORK_TREE", ".")
    _write_tree(ws, _patch(files, f"{_PKG}/spec.md", "SHALL check", "SHALL ignore"))
    _assert_fails(validate_workspace(ws / _PKG), "REQ-001 body differs")


def test_missing_run_record_is_a_note_only_for_committed_history(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    _git(ws, "init", "-q")
    verif = f"{_PKG}/verification.md"
    command = "- Command: `pytest -q tests/test_app.py` (exit code: `0`)\n"

    # A run committed while the package was still In-Progress is not tested history yet.
    bare = _patch(_make_package_files(), verif, command, "")
    _commit(ws, {**_in_progress_files(), verif: bare[verif]}, "run recorded before testing")
    _write_tree(ws, bare)
    _assert_fails(validate_workspace(ws / _PKG), "has no '- Command:'")

    _commit(ws, bare, "enter In-Testing without a command record")
    res = validate_workspace(ws / _PKG)
    assert res["errors"] == []
    assert any("'Run 1 — 2026-11-18'" in n and "has no '- Command:'" in n for n in res["notes"])

    # A run added to the tested package is new evidence and still needs its record.
    run2 = "### Run 2 — 2026-12-01\n\n- Checked: AC-001-1, AC-001-2\n- Result: AC-001-1 `PASS`, AC-001-2 `PASS`\n\n"
    _write_tree(ws, _patch(bare, verif, "## Real-world observations", run2 + "## Real-world observations"))
    _assert_fails(validate_workspace(ws / _PKG), "'Run 2 — 2026-12-01'")

    # A recorded failure contradicts the PASS however old it is.
    _commit(ws, _patch(_make_package_files(), verif, "(exit code: `0`)", "(exit code: `1`)"), "nonzero exit")
    _assert_fails(validate_workspace(ws / _PKG), "exit code 1")


_APPROVAL = "- 2026-11-18 (`Planning -> In-Progress`): Approved for test.\n"
_AC2 = "Raises ValueError on negative count."


def _new_repo(tmp_path: Path) -> Path:
    ws = tmp_path / "repo"
    ws.mkdir()
    _git(ws, "init", "-q")
    return ws


@pytest.mark.parametrize("stage", ["gate1", "full"])
@pytest.mark.parametrize("committed", [False, True])
def test_requirements_edited_after_approval_need_a_new_approval(tmp_path: Path, committed: bool, stage: str) -> None:
    ws, spec, files = _new_repo(tmp_path), f"{_PKG}/spec.md", _in_progress_files()
    # Edits before approval are ordinary drafting.
    _commit(ws, _patch(_patch(files, spec, _APPROVAL, _NO_HISTORY + "\n"), spec, _AC2, "Returns -1."), "draft")
    _commit(ws, files, "approve")
    assert validate_workspace(ws / _PKG)["errors"] == validate_workspace(ws / _PKG)["notes"] == []

    edited = _patch(files, spec, _AC2, "Returns 0 on negative count.")
    save = (lambda f: _commit(ws, f, "edit")) if committed else (lambda f: _write_tree(ws, f))
    save(edited)
    _assert_fails(validate_workspace(ws / _PKG, stage=stage), "REQ-001 body differs since approval", "record a new approval")
    assert validate_workspace(ws, force_all=True)["valid"] is True

    # Progress notes and the later status change are not approvals of the edit.
    for extra in ("- 2026-11-19 (`In-Progress`): Task 1 done.\n", "- 2026-11-19 (`In-Progress -> Planning`): Paused.\n"):
        _write_tree(ws, _patch(edited, spec, _APPROVAL, _APPROVAL + extra))
        _assert_fails(validate_workspace(ws / _PKG, stage=stage), "REQ-001 body differs since approval")

    reapproved = _patch(edited, spec, _APPROVAL, _APPROVAL + "- 2026-11-20 (`Planning -> In-Progress`): Sam approved returning 0.\n")
    _write_tree(ws, reapproved)
    res = validate_workspace(ws / _PKG, stage=stage)
    assert res["errors"] == [] and any("approval check did not run" in n for n in res["notes"])
    _commit(ws, reapproved, "re-approve")
    assert validate_workspace(ws / _PKG, stage=stage)["notes"] == []
    _write_tree(ws, _patch(reapproved, spec, "Returns 0", "Returns 1"))
    _assert_fails(validate_workspace(ws / _PKG, stage=stage), "REQ-001 body differs since approval")


@pytest.mark.parametrize("approval", [_APPROVAL, "- 2026-11-18 — In-Progress: Approved for test.\n"])
def test_approval_check_covers_entry_to_testing_but_not_tested_packages(tmp_path: Path, approval: str) -> None:
    ws, spec = _new_repo(tmp_path), f"{_PKG}/spec.md"
    _commit(ws, _patch(_in_progress_files(), spec, _APPROVAL, approval), "approve")
    tested = _patch(_make_package_files(), spec, "- 2026-11-18 (`Planning -> In-Testing`): Approved for test.\n", approval + "- 2026-11-19 (`In-Progress -> In-Testing`): Checks pass.\n")
    _write_tree(ws, tested)
    assert validate_workspace(ws / _PKG)["errors"] == []

    edited = _patch(tested, spec, _AC2, "Returns 0 on negative count.")
    _write_tree(ws, edited)
    _assert_fails(validate_workspace(ws / _PKG), "REQ-001 body differs since approval")

    # Once testing is committed the text is frozen, so this could no longer be fixed.
    _commit(ws, edited, "enter In-Testing")
    assert validate_workspace(ws / _PKG)["errors"] == []


def test_approval_check_allows_descoping_a_deferred_requirement(tmp_path: Path) -> None:
    ws, spec, files = _new_repo(tmp_path), f"{_PKG}/spec.md", _in_progress_files()
    settled = "### REQ-002: Later{}\n\n- Source intent: User.\n- Statement: THE x SHALL y.\n- AC-002-1 — Success: Ok.\n\n## Assumptions"
    for suffix, blocked in ((" [PROVISIONAL]", False), ("", True)):
        _commit(ws, _patch(files, spec, "## Assumptions", settled.format(suffix)), f"approve{suffix}")
        _write_tree(ws, files)
        # Rewriting the approval entry would move the baseline, so only the requirement changes here.
        assert any("REQ-002 was removed since approval" in e for e in validate_workspace(ws / _PKG)["errors"]) is blocked
        _git(ws, "update-ref", "-d", "HEAD")


def _evidence_files() -> dict[str, str]:
    two_tasks = (
        "## Task 1: First\n\n- [x] Done.\n- Covers: REQ-001 / AC-001-1\n- Files: `src/app.py`, `src/pkg/**/*.py`, `docs/specs/INDEX.md`\n- Dependencies: None\n- Completion evidence: Run 1.\n\n"
        "## Task 2: Second\n\n- [x] Done.\n- Covers: REQ-001 / AC-001-2\n- Files: `src/other.py`, `tests/test_app.py`\n- Dependencies: None\n- Completion evidence: Run 1.\n"
    )
    code = {p: "x = 1\n" for p in ("src/app.py", "src/pkg/a/b.py", "src/other.py", "tests/test_app.py", "src/unrelated.py")}
    return {**_make_package_files(), f"{_PKG}/tasks.md": _make_tasks_md(two_tasks), **code}


@pytest.mark.parametrize("committed", [False, True])
@pytest.mark.parametrize(
    "path,acs",
    [
        ("src/app.py", "AC-001-1"),
        ("src/pkg/a/b.py", "AC-001-1"),
        ("tests/test_app.py", "AC-001-2"),
        ("src/unrelated.py", None),
        ("docs/specs/INDEX.md", None),
    ],
)
def test_files_changed_after_the_passing_run_are_noted(tmp_path: Path, path: str, acs: str | None, committed: bool) -> None:
    ws, files = _new_repo(tmp_path), _evidence_files()
    _commit(ws, files, "enter In-Testing")
    assert validate_workspace(ws / _PKG)["notes"] == []

    changed = _append(files, path, "\n")
    _commit(ws, changed, "later edit") if committed else _write_tree(ws, changed)
    res = validate_workspace(ws / _PKG)
    assert res["errors"] == []
    if acs is None:
        assert res["notes"] == []
    else:
        [note] = res["notes"]
        assert f"'Run 1 — 2026-11-18' passes {acs} but {path} changed since" in note
    assert validate_workspace(ws, force_all=True)["notes"] == []


def test_stale_evidence_clears_with_a_new_run_and_sees_deletions(tmp_path: Path) -> None:
    ws, files, verif = _new_repo(tmp_path), _evidence_files(), f"{_PKG}/verification.md"
    _commit(ws, files, "enter In-Testing")
    (ws / "src/app.py").unlink()
    assert any("src/app.py changed since" in n for n in validate_workspace(ws / _PKG)["notes"])

    changed = {**files, "src/app.py": "x = 2\n", "src/other.py": "x = 2\n"}
    run2 = "### Run 2 — 2026-12-01\n\n- Checked: AC-001-1\n- Command: `pytest -q` (exit code: `0`)\n- Result: AC-001-1 `PASS`\n\n"
    _commit(ws, _patch(changed, verif, "## Real-world observations", run2 + "## Real-world observations"), "rerun one criterion")
    [note] = validate_workspace(ws / _PKG)["notes"]
    assert "'Run 1 — 2026-11-18' passes AC-001-2 but src/other.py changed since" in note


@pytest.mark.parametrize(
    "declared,ids",
    [
        ("- INV-1: Never delivered twice.\n- **INV-2** — Order kept.\n", ["INV-1", "INV-2"]),
        ("| Invariant | Rule |\n| --- | --- |\n| `INV-3` | Order kept. |\n", ["INV-3"]),
        ("1. INV-4: Order kept.\n\n### INV-5: Bounded\n", ["INV-4", "INV-5"]),
        ("Unlike the parent's INV-7, order is not kept.\n\n```text\n- INV-8: sample\n```\n", []),
    ],
)
def test_declared_invariants_need_a_task_and_a_planned_check(tmp_path: Path, declared: str, ids: list[str]) -> None:
    files = _patch(_make_package_files(), f"{_PKG}/design.md", "## Boundaries and recovery", f"{declared}\n## Boundaries and recovery")
    errs = _check_pkg(tmp_path, "unmapped", files, target_rel=_PKG)["errors"]
    assert len(errs) == 2 * len(ids)
    for inv in ids:
        assert any(f"tasks.md: no task mentions {inv}" in e for e in errs)
        assert any(f"verification.md: no planned check mentions {inv}" in e for e in errs)
    assert validate_workspace(tmp_path / "unmapped", force_all=True)["valid"] is True

    if ids:
        num = [i.split("-")[1] for i in ids]
        cited = f"INV-{num[0]}..INV-{num[-1]}" if len(ids) > 1 else ids[0]
        mapped = _patch(files, f"{_PKG}/tasks.md", "- Work: Update", f"- Work: Uphold {cited}. Update")
        # A run that mentions the invariant is not a plan to check it.
        in_run = _patch(mapped, f"{_PKG}/verification.md", "- Output excerpt:", f"- Note: {cited}\n- Output excerpt:")
        _assert_fails(_check_pkg(tmp_path, "run_only", in_run, target_rel=_PKG), f"no planned check mentions {ids[0]}")
        mapped = _patch(mapped, f"{_PKG}/verification.md", "- Method: Unit test in", f"- Method: {cited}. Unit test in")
        assert _check_pkg(tmp_path, "mapped", mapped, target_rel=_PKG)["errors"] == []


def test_invariant_ids_do_not_match_by_prefix(tmp_path: Path) -> None:
    files = _patch(_make_package_files(), f"{_PKG}/design.md", "## Boundaries and recovery", "- INV-1: Bounded.\n\n## Boundaries and recovery")
    files = _patch(files, f"{_PKG}/tasks.md", "- Work: Update", "- Work: Uphold INV-12. Update")
    _assert_fails(_check_pkg(tmp_path, "prefix", files, target_rel=_PKG), "no task mentions INV-1")


@pytest.mark.parametrize(
    "text,expected",
    [
        ("AC-001-1..3", ["AC-001-1", "AC-001-2", "AC-001-3"]),
        ("AC-001-1–2", ["AC-001-1", "AC-001-2"]),
        ("`AC-001-1`..`AC-001-2`", ["AC-001-1", "AC-001-2"]),
        ("AC-001-1 – AC-001-2", ["AC-001-1", "AC-001-2"]),
        ("AC-001-1 .. AC-002-1", ["AC-001-1", "AC-002-1"]),
        ("AC-001-1 — 2 cases", ["AC-001-1"]),
        ("AC-001-1 – 3 retries", ["AC-001-1"]),
        ("AC-001-1 — 20261230 build", ["AC-001-1"]),
        ("AC-001-1..20261230", ["AC-001-1"]),
    ],
)
def test_ac_ranges_ignore_prose_numbers(text: str, expected: list[str]) -> None:
    assert _expand_ac_refs(text) == expected


@pytest.mark.parametrize(
    "line,acs,unscoped",
    [
        ("AC-001-1 — 2 assertions PASS", {"AC-001-1": "PASS"}, None),
        ("AC-001-1 `PASS`, AC-001-2 `FAIL` — AC-001-2 will PASS after fix", {"AC-001-1": "PASS", "AC-001-2": "FAIL"}, None),
        ("AC-001-1 `PASS` — AC-001-2 will PASS after fix", {"AC-001-1": "PASS"}, None),
        ("AC-001-1 `PASS` — AC-001-1 FAIL in Run 1 is fixed", {"AC-001-1": "PASS"}, None),
        ("AC-001-1 PASS — 3 tests; AC-001-2 — **FAIL** — broken", {"AC-001-1": "PASS", "AC-001-2": "FAIL"}, None),
        ("AC-001-1 `FAIL` (AC-001-1 will PASS after fix)", {"AC-001-1": "FAIL"}, None),
        ("PASS — earlier FAIL in Run 1 fixed", {}, "PASS"),
        ("FAIL — will PASS after fix", {}, "FAIL"),
    ],
)
def test_result_notes_do_not_change_outcomes(line: str, acs: dict[str, str], unscoped: str | None) -> None:
    assert _parse_result_line(line) == (acs, unscoped)


def test_new_marker_applies_to_every_brace_alternative() -> None:
    assert [_parse_file_token(t) for t in _split_file_tokens("`src/{a,b}.py` (new), `src/c.py`")] == [
        ("src/a.py", True), ("src/b.py", True), ("src/c.py", False)
    ]


def test_authoring_rules_apply_until_testing_is_committed(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    _git(ws, "init", "-q")
    _commit(ws, {"README.md": "x\n"}, "init")
    files = _patch(_make_package_files(), f"{_PKG}/spec.md", "- Source intent: User request.\n", "")
    _write_tree(ws, files)
    _assert_fails(validate_workspace(ws / _PKG), "REQ-001 states no 'Source intent'")
    # Committed testing history freezes the text, so the gap can no longer be fixed in place.
    _commit(ws, files, "enter In-Testing")
    assert validate_workspace(ws / _PKG)["errors"] == []


_PLAIN_APPROVAL = "- 2026-11-18 — In-Progress: Approved for test.\n"
_PAUSED = "- 2026-11-18 (`In-Progress -> Planning`): Reworking AC-001-2.\n"
_WRAPPED = "- 2026-11-18 (`Planning -> In-Progress`):\n  Sam approved {}.\n"


@pytest.mark.parametrize(
    "first,added,approves",
    [
        (_PLAIN_APPROVAL, "- 2026-11-19 (`In-Progress`): Task 1 done.\n", False),
        (_PLAIN_APPROVAL, "- 2026-11-19 — In-Progress: Owner has not approved the edit.\n", False),
        (_PLAIN_APPROVAL, "- 2026-11-19 — In-Progress: Sam authorized the edit.\n", True),
        (_APPROVAL, "- 2026-11-20 — In-Progress: Sam approved the edit.\n", True),
        (_APPROVAL, _PAUSED + _APPROVAL, True),
        (_APPROVAL, "- 2026-11-20 (`Planning -> In-Progress`): Sam said go ahead.\n", True),
        (_APPROVAL, "- 2026-11-20 (`In-Progress -> Planning`): Sam approved pausing.\n", False),
        (_WRAPPED.format("the draft"), _PAUSED + _WRAPPED.format("the edit"), True),
        ("- 2026-11-18:\n  `Planning -> In-Progress`, approved.\n", _APPROVAL, True),
    ],
)
def test_only_a_further_approval_covers_an_edit(tmp_path: Path, first: str, added: str, approves: bool) -> None:
    ws, spec = _new_repo(tmp_path), f"{_PKG}/spec.md"
    base = _patch(_in_progress_files(), spec, _APPROVAL, first)
    _commit(ws, base, "approve")
    edited = _patch(base, spec, _AC2, "Returns 0 on negative count.")
    _commit(ws, edited, "edit")
    _assert_fails(validate_workspace(ws / _PKG), "REQ-001 body differs since approval")
    _commit(ws, _patch(edited, spec, first, first + added), "history entry")
    assert validate_workspace(ws / _PKG)["valid"] is approves


def test_rewording_an_approval_does_not_cover_an_edit(tmp_path: Path) -> None:
    ws, spec, files = _new_repo(tmp_path), f"{_PKG}/spec.md", _in_progress_files()
    _commit(ws, files, "approve")
    edited = _patch(files, spec, _AC2, "Returns 0 on negative count.")
    _commit(ws, _patch(edited, spec, "Approved for test.", "Approved, including AC-001-2."), "reword")
    _assert_fails(validate_workspace(ws / _PKG), "REQ-001 body differs since approval")


@pytest.mark.parametrize(
    "cited,covered",
    [
        ("`INV-2` – 1 retry max", {2}),
        ("INV-1 – 3 retries", {1}),
        ("INV-1 — 3 retries", {1}),
        ("INV-1..3", {1, 2, 3}),
        ("`INV-1`..`INV-3`", {1, 2, 3}),
        ("INV-2 – INV-3", {2, 3}),
        ("INV-1–2", {1, 2}),
        ("INV-3..1", {3}),
    ],
)
def test_invariant_ranges_ignore_prose_numbers(tmp_path: Path, cited: str, covered: set[int]) -> None:
    files = _patch(_make_package_files(), f"{_PKG}/design.md", "## Boundaries and recovery", "- INV-1: A.\n- INV-2: B.\n- INV-3: C.\n\n## Boundaries and recovery")
    files = _patch(files, f"{_PKG}/tasks.md", "- Work: Update", f"- Work: Uphold {cited}. Update")
    errs = _check_pkg(tmp_path, "inv", files, target_rel=_PKG)["errors"]
    assert {n for n in (1, 2, 3) if not any(f"no task mentions INV-{n} " in e for e in errs)} == covered


def test_gate2_mention_of_an_invariant_is_not_a_task(tmp_path: Path) -> None:
    files = _patch(_make_package_files(), f"{_PKG}/design.md", "## Boundaries and recovery", "- INV-1: A.\n\n## Boundaries and recovery")
    files = _patch(files, f"{_PKG}/tasks.md", "PASS — verified mapping", "PASS — covers INV-1")
    _assert_fails(_check_pkg(tmp_path, "gate2", files, target_rel=_PKG), "no task mentions INV-1")


def test_stale_evidence_ignores_spec_files_when_specs_are_the_repo_root(tmp_path: Path) -> None:
    ws = _new_repo(tmp_path)
    files = {k.removeprefix("docs/specs/"): v for k, v in _evidence_files().items()}
    name = _PKG.rsplit("/", 1)[-1]
    files = _patch(files, f"{name}/tasks.md", "`docs/specs/INDEX.md`", f"`INDEX.md`, `{name}/design.md`")
    _commit(ws, files, "enter In-Testing")
    changed = _append(_append(files, "INDEX.md", "\n"), f"{name}/design.md", "\n")
    _write_tree(ws, changed)
    assert validate_workspace(ws / name)["notes"] == []
    _write_tree(ws, _append(changed, "src/app.py", "\n"))
    assert any("src/app.py changed since" in n for n in validate_workspace(ws / name)["notes"])

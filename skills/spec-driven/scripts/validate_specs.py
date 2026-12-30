#!/usr/bin/env python3
"""Zero-dependency validator for five-document docs/specs packages."""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import re
import subprocess
import sys
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import unquote

VALID_STATUSES = {"Planning", "In-Progress", "In-Testing", "Verified", "Superseded", "Abandoned"}
DERIVED_DOCS = ("design.md", "tasks.md", "verification.md")

DECLARED_REQ_RE = re.compile(r"^#{2,6}\s+`?(REQ-\d+)`?\b", re.MULTILINE)
DECLARED_ADR_RE = re.compile(r"^#{2,6}\s+`?(ADR-\d+)`?\b", re.MULTILINE)
PROVISIONAL_REQ_RE = re.compile(r"^#{2,6}\s+`?(REQ-\d+)`?\b[^\n]*\[PROVISIONAL\]", re.MULTILINE)
PROVISIONAL_AC_RE = re.compile(r"^[-*]\s+`?(AC-\d+-\d+)`?\b[^\n]*\[PROVISIONAL\]", re.MULTILINE)
AC_DECL_RE = re.compile(r"^[-*]\s+`?(AC-\d+-\d+)`?\b", re.MULTILINE)
VERIF_AC_HEADING_RE = re.compile(r"^#{2,6}\s+`?(AC-\d+-\d+)`?\b", re.MULTILINE)
# ` — ` also separates prose, so a bare ordinal ends a range only when nothing spaces it from `..` or `–`.
AC_REF_RE = re.compile(r"\bAC-(\d+)-(\d+)\b(?:`?(?:\s*(?:\.\.|[–—])\s*`?AC-(\d+)-(\d+)|(?:\.\.|–)`?(\d+))\b)?")
MAX_AC_RANGE = 99
OUTCOME_RE = re.compile(r"\b(PASS|FAIL|BLOCKED|UNCHECKED)\b")
REQ_TOKEN_RE = re.compile(r"\bREQ-\d+\b")
ISO_DATE_RE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
LINK_RE = re.compile(r"(?<!!)\[([^\]]*)\]\(((?:[^()\s]|\([^()\s]*\))+)(?:\s+\"[^\"]*\")?\)")
PLACEHOLDER_RE = re.compile(r"<(?!https?://|mailto:)([^\s<>\n](?:[^<>\n]*[^\s<>\n])?)>")
# `<200ms, rps>` inside `p99<200ms, rps>500` is two comparisons; `<1-line note>` is still a placeholder.
COMPARISON_RE = re.compile(r"^=?\s*[-+]?\d[\d.,]*(?![\d.,]|-[A-Za-z]).+")
TODO_RE = re.compile(r"\b(TODO|TBD|FIXME)\b")
FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
HTML_TAG_RE = re.compile(r"^/?([a-zA-Z][a-zA-Z0-9]*)(?:\s+[^<>]*)?/?$")
SAFE_HTML_TAGS = {
    "div", "span", "ul", "ol", "li", "table", "thead", "tbody", "tr", "th", "td",
    "img", "blockquote", "pre", "dl", "dt", "dd", "section", "sup", "sub",
    "br", "hr", "details", "summary", "kbd", "em", "strong", "code", "a", "p",
}


def _is_iso_date(value: str) -> bool:
    if not ISO_DATE_RE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _has_iso_date(text: str) -> bool:
    return any(_is_iso_date(token) for token in ISO_DATE_RE.findall(text))


def _read_utf8(path: Path, label: str, errors: list[str]) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        errors.append(f"{label}: unreadable UTF-8 file ({exc})")
        return None


def strip_fenced_code_blocks(text: str) -> str:
    """Return text with CommonMark fenced code block contents removed."""
    out: list[str] = []
    fence_char = ""
    fence_len = 0
    for line in text.splitlines():
        if not fence_char:
            m = FENCE_OPEN_RE.match(line)
            if m:
                fence_char = m.group(1)[0]
                fence_len = len(m.group(1))
                out.append("")
                continue
            out.append(line)
        else:
            if re.match(rf"^ {{0,3}}{re.escape(fence_char)}{{{fence_len},}}\s*$", line):
                fence_char = ""
                fence_len = 0
            out.append("")
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def strip_inline_code(text: str, replacement: str = "") -> str:
    """Replace CommonMark inline backtick spans with replacement."""
    return re.sub(r"(`+)(?!`)(.*?)(?<!`)\1(?!`)", replacement, text)


def heading_slug(title: str) -> str:
    """Compute GitHub-Flavored Markdown heading slug."""
    cleaned = re.sub(r"<[^>]+>", "", title)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", cleaned)
    cleaned = cleaned.replace("`", "").replace("\t", " ").strip().lower()
    cleaned = re.sub(r"[^\w\s-]", "", cleaned)
    return cleaned.replace(" ", "-")


def extract_heading_slugs(text: str) -> set[str]:
    """Return deduplicated GFM heading slugs for a markdown file."""
    seen: set[str] = set()
    for line in strip_fenced_code_blocks(text).splitlines():
        m = HEADING_RE.match(line)
        if not m:
            continue
        base = heading_slug(m.group(1))
        slug = base
        idx = 1
        while slug in seen:
            slug = f"{base}-{idx}"
            idx += 1
        seen.add(slug)
    return seen


def _masked_lines(text: str) -> list[tuple[str, str]]:
    """Pair each line with a copy that is blank inside fenced code, for finding structure safely."""
    return list(zip(strip_fenced_code_blocks(text).splitlines(), text.splitlines()))


def _extract_section(text: str, heading_prefix: str) -> str:
    """Return body under `## <heading_prefix>...` up to the next `## ` heading."""
    lines = strip_fenced_code_blocks(text).splitlines()
    capturing = False
    buf: list[str] = []
    prefix_lower = heading_prefix.lower()
    for line in lines:
        if line.startswith("## "):
            if capturing:
                break
            if line[3:].strip().lower().startswith(prefix_lower):
                capturing = True
            continue
        if capturing:
            buf.append(line)
    return "\n".join(buf).strip()


def _parse_table_rows(section_text: str) -> list[list[str]]:
    """Parse data rows from the first markdown pipe table in section_text."""
    rows: list[list[str]] = []
    header_seen = False
    for line in section_text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            if header_seen:
                break
            continue
        raw = stripped[1:-1] if stripped.endswith("|") and not stripped.endswith(r"\|") else stripped[1:]
        cells = [c.replace(r"\|", "|").strip() for c in re.split(r"(?<!\\)\|", raw)]
        if all(re.match(r"^:?-+:?$", c.strip()) or not c.strip() for c in cells):
            continue
        if not header_seen:
            header_seen = True
            continue
        rows.append(cells)
    return rows


def _expand_id_cell(cell: str, prefix: str) -> set[str]:
    """Expand ID lists or ranges (`REQ-001..REQ-003`) from an INDEX.md cell."""
    normalized = cell.replace("`", "").strip()
    if not normalized or normalized.lower() == "none":
        return set()
    ids = set(re.findall(rf"\b{prefix}-\d+\b", normalized))
    for m in re.finditer(rf"\b{prefix}-(\d+)\s*(?:\.\.|[–—])\s*{prefix}-(\d+)\b", normalized):
        start_s, end_s = m.group(1), m.group(2)
        width = len(start_s)
        for num in range(int(start_s), int(end_s) + 1):
            ids.add(f"{prefix}-{num:0{width}d}")
    return ids


def _expand_ac_refs(text: str) -> list[str]:
    """Return AC IDs in text, expanding `AC-001-1..AC-001-3` and `AC-001-1..3` ranges."""
    ids: list[str] = []
    for m in AC_REF_RE.finditer(text):
        req_num, first = m.group(1), int(m.group(2))
        last = int(m.group(5) or (m.group(4) if m.group(3) == req_num else first))
        if last - first > MAX_AC_RANGE:
            last = first
        ids.extend(f"AC-{req_num}-{n}" for n in range(first, max(first, last) + 1))
        if m.group(3) not in (None, req_num):
            ids.append(f"AC-{m.group(3)}-{m.group(4)}")
    return ids


def _parse_result_line(line: str) -> tuple[dict[str, str], str | None]:
    """Return (outcomes by AC, unscoped outcome) for one `- Result:` line.

    An outcome applies to every AC named since the previous outcome, whatever the
    separator or emphasis, so `AC-001-2 — **FAIL**` and `AC-001-1, AC-001-2 PASS` both parse.
    A spaced dash after an outcome starts a note, which may add an AC that directly
    precedes its outcome but never changes one already recorded.
    """
    outcomes: dict[str, str] = {}
    unscoped: list[str] = []
    pos = 0
    in_note = False
    for m in OUTCOME_RE.finditer(line):
        gap = line[pos:m.start()]
        in_note = in_note or (pos > 0 and re.match(r"[`*_)]*\s+[—–-]+\s", gap) is not None)
        pos = m.end()
        acs = _expand_ac_refs(gap)
        if in_note:
            if acs and re.search(r"-\d+[`*_\s:=(,—–-]*$", gap):
                for ac in acs:
                    outcomes.setdefault(ac, m.group(1))
            continue
        for ac in acs:
            if outcomes.get(ac, "PASS") == "PASS":
                outcomes[ac] = m.group(1)
        if not acs and not outcomes:
            unscoped.append(m.group(1))
    if not unscoped:
        return outcomes, None
    return outcomes, "PASS" if set(unscoped) == {"PASS"} else "FAIL"


def _acs_in_scope(text: str, spec_acs: list[str]) -> set[str]:
    """Return ACs named in text; a REQ listed without any of its ACs stands for all of them."""
    acs = set(_expand_ac_refs(text))
    explicit_reqs = {ac.split("-")[1] for ac in acs}
    for req in _expand_id_cell(text, "REQ"):
        num = req.split("-", 1)[1]
        if num not in explicit_reqs:
            acs.update(ac for ac in spec_acs if ac.split("-")[1] == num)
    return acs


def _checked_scope(block: str, spec_acs: list[str]) -> set[str] | None:
    """Return ACs a run's `- Checked:` line covers, or None when it names no IDs."""
    m = re.search(r"^[-*]\s+Checked:\s*(.+)$", block, re.MULTILINE)
    if not m:
        return None
    return _acs_in_scope(m.group(1), spec_acs) or None


def _parse_metadata_fields(spec_text: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in strip_fenced_code_blocks(spec_text).splitlines():
        m = re.match(r"^[-*]\s+([^:]+):\s*(.*)$", line.strip())
        if m:
            fields.setdefault(m.group(1).strip(), m.group(2).strip())
    return fields


def _check_prose_hygiene(label: str, text: str, errors: list[str]) -> None:
    prose = strip_inline_code(HTML_COMMENT_RE.sub("", strip_fenced_code_blocks(text)), "")
    for m in PLACEHOLDER_RE.finditer(prose):
        inner = m.group(1).strip()
        if COMPARISON_RE.match(inner):
            continue
        tag_m = HTML_TAG_RE.match(inner)
        if tag_m and tag_m.group(1).lower() in SAFE_HTML_TAGS:
            continue
        errors.append(f"{label}: leftover placeholder '<{inner}>'")
    for m in TODO_RE.finditer(prose):
        errors.append(f"{label}: unowned '{m.group(1)}' marker found")


def _check_links(
    md_path: Path,
    text: str,
    workspace_root: Path,
    slug_cache: dict[Path, set[str]],
    errors: list[str],
    label: str,
) -> None:
    prose = strip_inline_code(HTML_COMMENT_RE.sub("", strip_fenced_code_blocks(text)), "code")
    for m in LINK_RE.finditer(prose):
        target = m.group(2).strip("<>")
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target):
            continue
        raw_rel, _, raw_anchor = target.partition("#")
        rel_part = unquote(raw_rel)
        anchor = unquote(raw_anchor)
        if rel_part.startswith("/"):
            dest = (workspace_root / rel_part.lstrip("/")).resolve()
        elif rel_part:
            dest = (md_path.parent / rel_part).resolve()
        else:
            dest = md_path.resolve()
        if not dest.is_relative_to(workspace_root):
            errors.append(f"{label}: link target '{target}' escapes workspace root")
            continue
        if not dest.exists():
            errors.append(f"{label}: broken link target '{target}'")
            continue
        if anchor:
            if not dest.is_file():
                errors.append(f"{label}: anchor '#{anchor}' requires a file target in '{target}'")
                continue
            if dest.suffix.lower() == ".md":
                if dest not in slug_cache:
                    target_text = _read_utf8(dest, f"{label} -> {target}", errors)
                    if target_text is None:
                        continue
                    slug_cache[dest] = extract_heading_slugs(target_text)
                if anchor not in slug_cache[dest]:
                    errors.append(f"{label}: broken heading anchor '#{anchor}' in '{target}'")


def _parse_index(text: str, errors: list[str]) -> dict[str, dict[str, Any]]:
    _check_prose_hygiene("INDEX.md", text, errors)
    rows = _parse_table_rows(text)
    records: dict[str, dict[str, Any]] = {}
    ambiguous_re = re.compile(r"\b(?:REQ|ADR)-\d+\s+-\s+(?:REQ|ADR)-\d+\b")
    for row in rows:
        if len(row) != 6:
            errors.append(f"INDEX.md: malformed row with {len(row)} columns (expected 6)")
            continue
        feat_id = row[0].strip("` ")
        if feat_id in records:
            errors.append(f"INDEX.md: duplicate catalog entry for '{feat_id}'")
            continue
        ambiguous_hyphen = any(
            ambiguous_re.search(cell.replace("`", ""))
            for cell in (row[3], row[4])
        )
        records[feat_id] = {
            "feature_id": feat_id,
            "status": row[2].strip("` "),
            "reqs": _expand_id_cell(row[3], "REQ"),
            "adrs": _expand_id_cell(row[4], "ADR"),
            "ambiguous_hyphen": ambiguous_hyphen,
        }
    return records


def _status_token(cell: str) -> str:
    m = re.match(r"^(PASS|FAIL|BLOCKED|UNCHECKED)\b", cell.strip())
    return m.group(1) if m else cell.strip()


def _validate_gate1(
    decisions_text: str,
    pkg_label: str,
    errors: list[str],
    *,
    allow_unchecked: bool = False,
) -> None:
    g1_rows = _parse_table_rows(_extract_section(decisions_text, "Gate 1"))
    if not g1_rows:
        errors.append(f"{pkg_label}/decisions.md: missing Gate 1 table rows")
        return
    if len(g1_rows) != 6:
        errors.append(f"{pkg_label}/decisions.md: Gate 1 expected 6 normative checks, got {len(g1_rows)}")
    allowed = {"PASS", "UNCHECKED"} if allow_unchecked else {"PASS"}
    for row in g1_rows:
        check_name = row[0] if row else "unknown"
        token = _status_token(row[1]) if len(row) >= 2 else ""
        if len(row) < 3:
            errors.append(
                f"{pkg_label}/decisions.md: Gate 1 check '{check_name}' expected 3 columns (Check, Status, Evidence), got {len(row)}"
            )
        if token not in allowed:
            errors.append(f"{pkg_label}/decisions.md: Gate 1 check '{check_name}' is '{token or 'missing'}' (expected PASS)")
        elif token != "UNCHECKED" and len(row) >= 3:
            evidence = row[2].strip("` -—").strip()
            if not evidence or evidence.lower() in {"n/a", "none"}:
                errors.append(
                    f"{pkg_label}/decisions.md: Gate 1 check '{check_name}' is '{token}' without concrete evidence"
                )


def _validate_gate2_and_tasks(
    tasks_text: str,
    spec_acs: list[str],
    status: str,
    provisional_reqs: set[str],
    provisional_acs: set[str],
    pkg_label: str,
    errors: list[str],
    *,
    unique_reqs: list[str] | None = None,
    single_target: bool = True,
    allow_unchecked: bool = False,
) -> None:
    g2_section = _extract_section(tasks_text, "Gate 2")
    g2_rows = _parse_table_rows(g2_section)
    if not g2_rows:
        errors.append(f"{pkg_label}/tasks.md: missing Gate 2 table rows")
        return
    mapped_acs = {row[1].strip("` ") for row in g2_rows if len(row) >= 2}
    for ac in spec_acs:
        if ac not in mapped_acs:
            errors.append(f"{pkg_label}/tasks.md: missing Gate 2 row for {ac}")

    spec_acs_set = set(spec_acs)
    for row in g2_rows:
        req_id = row[0].strip("` ")
        ac_id = row[1].strip("` ") if len(row) > 1 else "?"
        if spec_acs_set:
            if ac_id not in spec_acs_set:
                errors.append(f"{pkg_label}/tasks.md: Gate 2 row references unknown/phantom AC '{ac_id}'")
            else:
                req_m = re.match(r"^REQ-(\d+)$", req_id)
                ac_m = re.match(r"^AC-(\d+)-\d+$", ac_id)
                if not req_m or not ac_m or req_m.group(1) != ac_m.group(1):
                    errors.append(f"{pkg_label}/tasks.md: Gate 2 row '{req_id}' does not match '{ac_id}'")
        if status in {"Planning", "In-Progress"}:
            if ac_id in provisional_acs:
                allowed = {"BLOCKED"}
            elif req_id in provisional_reqs:
                allowed = {"PASS", "BLOCKED"}
            else:
                allowed = {"PASS"}
        else:
            allowed = {"PASS"}
        if allow_unchecked:
            allowed = allowed | {"UNCHECKED"}
        token = _status_token(row[-1])
        if token not in allowed:
            errors.append(f"{pkg_label}/tasks.md: Gate 2 row '{ac_id}' has invalid status '{token}' for {status}")
        if len(row) != 7:
            errors.append(
                f"{pkg_label}/tasks.md: Gate 2 row '{ac_id}' expected 7 columns, got {len(row)}"
            )
        elif token in allowed and token != "UNCHECKED":
            for col_idx, col_name in (
                (2, "ADR or rationale"),
                (3, "Design"),
                (4, "Task"),
                (5, "Planned verification"),
            ):
                cell_val = row[col_idx].strip("` -—").strip()
                if not cell_val or (token == "PASS" and cell_val.lower() in {"n/a", "none"}):
                    errors.append(
                        f"{pkg_label}/tasks.md: Gate 2 row '{ac_id}' missing '{col_name}' traceability entry"
                    )
        if len(row) == 7:
            linked = {
                f"AC-{req}-{ordinal}"
                for req, ordinal in re.findall(r"#ac-(\d+)-(\d+)(?!\d)", row[5], re.IGNORECASE)
            }
            if linked and ac_id not in linked:
                errors.append(
                    f"{pkg_label}/tasks.md: Gate 2 row '{ac_id}' links to the planned check for {', '.join(sorted(linked))}"
                )
    allowed_bullets = {"PASS", "UNCHECKED"} if allow_unchecked else {"PASS"}
    for bullet_name in ("Backward scope check", "Reference and catalog consistency"):
        m = re.search(rf"^[-*]\s+{re.escape(bullet_name)}:\s*(.+)$", g2_section, re.MULTILINE)
        if not m:
            errors.append(f"{pkg_label}/tasks.md: missing Gate 2 '{bullet_name}' bullet")
        else:
            token = _status_token(m.group(1))
            if token not in allowed_bullets:
                errors.append(f"{pkg_label}/tasks.md: Gate 2 '{bullet_name}' is '{token}' (expected PASS)")

    if status in {"In-Testing", "Verified"} and re.search(r"^\s*[-*]\s+\[\s\]", strip_fenced_code_blocks(tasks_text), re.MULTILINE):
        errors.append(f"{pkg_label}/tasks.md: unchecked task '- [ ]' remains in {status}")
    parsed_tasks = _parse_task_blocks(tasks_text)
    any_covers_field = any("Covers" in fields for _, fields in parsed_tasks)
    require_covers = (not allow_unchecked) and (single_target or any_covers_field)
    declared_reqs_set = set(unique_reqs or ())
    if require_covers and parsed_tasks:
        covered: set[str] = set()
        for _, fields in parsed_tasks:
            covered |= _acs_in_scope(fields.get("Covers", ""), spec_acs)
        for ac in dict.fromkeys(spec_acs):
            if ac not in covered and ac not in provisional_acs:
                errors.append(f"{pkg_label}/tasks.md: no task '- Covers:' {ac}")
    if single_target:
        _validate_task_graph(parsed_tasks, pkg_label, errors)
    for title, fields in parsed_tasks:
        covers_raw = fields.get("Covers", "")
        covered_reqs = REQ_TOKEN_RE.findall(covers_raw)
        covered_acs = re.findall(r"\bAC-\d+-\d+\b", covers_raw)
        if require_covers and not covered_reqs:
            errors.append(
                f"{pkg_label}/tasks.md: task '{title}' missing required '- Covers: REQ-NNN' requirement mapping"
            )
        if declared_reqs_set:
            for req_tok in dict.fromkeys(covered_reqs):
                if req_tok not in declared_reqs_set:
                    errors.append(
                        f"{pkg_label}/tasks.md: task '{title}' '- Covers:' references unknown requirement '{req_tok}'"
                    )
        covered_reqs_set = set(covered_reqs)
        if spec_acs_set:
            for ac_tok in dict.fromkeys(covered_acs):
                if ac_tok not in spec_acs_set:
                    errors.append(
                        f"{pkg_label}/tasks.md: task '{title}' '- Covers:' references unknown/phantom AC '{ac_tok}'"
                    )
                elif covered_reqs_set:
                    parent_req = f"REQ-{ac_tok.split('-')[1]}"
                    if parent_req not in covered_reqs_set:
                        errors.append(
                            f"{pkg_label}/tasks.md: task '{title}' '- Covers:' lists '{ac_tok}' without its parent '{parent_req}'"
                        )
    _validate_task_parallelism(
        tasks_text,
        pkg_label,
        errors,
        parsed_tasks=parsed_tasks,
        single_target=single_target,
        allow_unchecked=allow_unchecked,
    )


def _parse_task_blocks(tasks_text: str) -> list[tuple[str, dict[str, str]]]:
    """Extract (title, metadata_fields) pairs from `## Task ...` blocks."""
    tasks: list[tuple[str, dict[str, str]]] = []
    current_title: str | None = None
    buf: list[str] = []
    for line in strip_fenced_code_blocks(tasks_text).splitlines():
        if line.startswith("## "):
            if current_title is not None:
                tasks.append((current_title, _parse_metadata_fields("\n".join(buf))))
                current_title = None
                buf = []
            heading = line[3:].strip()
            if re.match(r"^Task\b", heading):
                current_title = heading
            continue
        if current_title is not None:
            buf.append(line)
    if current_title is not None:
        tasks.append((current_title, _parse_metadata_fields("\n".join(buf))))
    return tasks


_UNBLOCKED_VALUES = {"", "none", "n/a", "-"}
_NEW_MARKER_RE = re.compile(r"\s*\(new\)\s*$", re.IGNORECASE)


_PATHLIKE_RE = re.compile(r"^[^\s()]*(?:/|\.[A-Za-z0-9]+(?::|$))[^\s()]*$")
_LINE_SUFFIX_RE = re.compile(r"(?::\d+(?:[-:]\d+)?|#L\d+(?:-L?\d+)?)$")


def _expand_braces(token: str) -> list[str]:
    """Expand shell-style `{a,b}` alternatives in a path token."""
    m = re.search(r"\{([^{}]*,[^{}]*)\}", token)
    if not m:
        return [token]
    return [
        expanded
        for alt in m.group(1).split(",")
        for expanded in _expand_braces(token[: m.start()] + alt.strip() + token[m.end() :])
    ]


def _split_file_tokens(cell: str) -> list[str]:
    """Split a path cell on commas outside backticks and braces, dropping prose after each path."""
    if cell.count("`") % 2:
        return cell.split(",")
    # Braces expand on the path only, so commas in a `::Symbol{A, B}` suffix are left alone.
    cell = re.sub(
        r"`([^`]+)`(\s*\(new\))?",
        lambda m: ", ".join(f"`{t}`{m.group(2) or ''}" for t in _expand_braces(m.group(1).split("::", 1)[0])),
        cell,
        flags=re.IGNORECASE,
    )
    tokens: list[str] = []
    for part in re.split(r",(?=(?:[^`]*`[^`]*`)*[^`]*$)", cell):
        part = part.strip()
        if not part.startswith("`"):
            tokens.append(re.sub(r"\s+[—–-]\s+.*$", "", part))
            continue
        for idx, m in enumerate(re.finditer(r"`([^`]+)`(\s*\(new\))?", part, re.IGNORECASE)):
            if idx == 0 or _PATHLIKE_RE.match(m.group(1)):
                tokens.append(m.group(0))
    return tokens


def _parse_file_token(raw_tok: str) -> tuple[str, bool]:
    """Parse a `- Files:` / `Components` token into `(normalized_path, has_new_marker)`."""
    tok = raw_tok.strip()
    is_new = False
    if _NEW_MARKER_RE.search(tok):
        tok = _NEW_MARKER_RE.sub("", tok).strip()
        is_new = True
    tok = tok.strip("` ").strip()
    if _NEW_MARKER_RE.search(tok):
        tok = _NEW_MARKER_RE.sub("", tok).strip()
        is_new = True
    if not tok or tok.lower() in {"none", "n/a", "-"}:
        return "", False
    link_m = re.match(r"^\[[^\]]*\]\(([^)]+)\)$", tok)
    if link_m:
        tok = link_m.group(1).strip("<> ")
    tok = _LINE_SUFFIX_RE.sub("", tok.split("::", 1)[0].strip("` ").strip())
    if _NEW_MARKER_RE.search(tok):
        tok = _NEW_MARKER_RE.sub("", tok).strip()
        is_new = True
    if not tok or tok.lower() in {"none", "n/a", "-"}:
        return "", False
    return posixpath.normpath(tok), is_new


def _normalize_file_token(raw_tok: str) -> str:
    """Normalize a `- Files:` token by stripping `(new)`, links, `::symbol`, and `./`."""
    return _parse_file_token(raw_tok)[0]


def _task_depends_on(deps_raw: str, target_title: str) -> bool:
    """Return True if deps_raw references target_title by `Task <N>` or title substring."""
    num_m = re.match(r"^Task\s+([A-Za-z0-9_.-]+?)(?::|\s|$)", target_title, re.IGNORECASE)
    if num_m:
        # `Task 1` must not match a reference to `Task 1.2` or `Task 12`.
        if re.search(rf"\bTask\s+{re.escape(num_m.group(1))}(?![\w-]|\.\w)", deps_raw, re.IGNORECASE):
            return True
    elif target_title.lower() in deps_raw.lower():
        return True
    if ":" in target_title and not re.search(r"\bTask\s+[A-Za-z0-9_.-]+", deps_raw, re.IGNORECASE):
        suffix = target_title.split(":", 1)[1].strip().lower()
        if len(suffix) >= 3 and suffix in deps_raw.lower():
            return True
    return False


def _validate_task_graph(
    parsed_tasks: list[tuple[str, dict[str, str]]],
    pkg_label: str,
    errors: list[str],
) -> None:
    """Report dependencies on undeclared tasks and dependency cycles."""
    titles = [title for title, _ in parsed_tasks]
    declared = {m.group(1) for t in titles if (m := re.match(r"^Task\s+(\d+(?:\.\d+)*)\b", t, re.IGNORECASE))}
    edges: dict[str, set[str]] = {}
    for title, fields in parsed_tasks:
        edges[title] = set()
        for field in ("Dependencies", "Blocked by"):
            raw = fields.get(field, "").strip("` .;,")
            if raw.lower() in _UNBLOCKED_VALUES or re.match(r"none\b", raw, re.IGNORECASE):
                continue
            edges[title].update(t for t in titles if t != title and _task_depends_on(raw, t))
            # A field naming another package may cite that package's task numbers.
            if re.search(r"\.\./|docs/specs/|\b\d{4}-\d{2}-\d{2}-\w", raw):
                continue
            for num in dict.fromkeys(re.findall(r"\bTask\s+(\d+(?:\.\d+)*)\b", raw, re.IGNORECASE)):
                if num not in declared:
                    errors.append(f"{pkg_label}/tasks.md: task '{title}' '- {field}:' references unknown 'Task {num}'")
    remaining = dict(edges)
    while ready := [t for t, deps in remaining.items() if not deps & remaining.keys()]:
        for title in ready:
            del remaining[title]
    # Drop tasks that only sit downstream of a cycle, leaving its members.
    while leaves := [t for t in remaining if not any(t in remaining[o] for o in remaining)]:
        for title in leaves:
            del remaining[title]
    if remaining:
        errors.append(f"{pkg_label}/tasks.md: dependency cycle involving {', '.join(repr(t) for t in remaining)}")


def _has_glob(path: str) -> bool:
    return any(ch in path for ch in "*?[")


def _glob_static_root(pattern: str) -> str:
    prefix_parts: list[str] = []
    for part in pattern.split("/"):
        if _has_glob(part):
            break
        prefix_parts.append(part)
    return "/".join(prefix_parts) if prefix_parts else "."


def _glob_match(pattern: str, candidate: str) -> bool:
    parts: list[str] = ["^"]
    i = 0
    n = len(pattern)
    while i < n:
        if pattern.startswith("**/", i):
            parts.append("(?:.+/)?")
            i += 3
        elif pattern.startswith("/**", i) and i + 3 == n:
            parts.append("(?:/.*)?")
            i += 3
        elif pattern.startswith("**", i):
            parts.append(".*")
            i += 2
        elif pattern[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(pattern[i]))
            i += 1
    parts.append("$")
    return re.match("".join(parts), candidate) is not None


def _paths_overlap(p1: str, p2: str) -> bool:
    """Return True if two normalized file/dir/glob tokens overlap."""
    if p1 == p2 or p1 == "." or p2 == ".":
        return True
    if p1.startswith(p2 + "/") or p2.startswith(p1 + "/"):
        return True
    g1, g2 = _has_glob(p1), _has_glob(p2)
    if g1 and _glob_match(p1, p2):
        return True
    if g2 and _glob_match(p2, p1):
        return True
    if g1 and g2:
        r1, r2 = _glob_static_root(p1), _glob_static_root(p2)
        if r1 == "." or r2 == "." or r1 == r2 or r1.startswith(r2 + "/") or r2.startswith(r1 + "/"):
            return True
    return False


def _validate_task_parallelism(
    tasks_text: str,
    pkg_label: str,
    errors: list[str],
    *,
    parsed_tasks: list[tuple[str, dict[str, str]]] | None = None,
    single_target: bool = True,
    allow_unchecked: bool = False,
) -> None:
    """Ensure concurrently executable unblocked tasks declare disjoint non-empty `- Files:` write-sets."""
    if parsed_tasks is None:
        parsed_tasks = _parse_task_blocks(tasks_text)
    any_files_field = any("Files" in fields for _, fields in parsed_tasks)
    require_files = (not allow_unchecked) and (single_target or any_files_field)

    active_tasks: list[tuple[str, str, list[str], bool]] = []
    for title, fields in parsed_tasks:
        blocked_raw = fields.get("Blocked by", "none")
        blocked_norm = blocked_raw.strip("` .;,").lower()
        refs_other_task = blocked_norm not in _UNBLOCKED_VALUES and any(
            _task_depends_on(blocked_raw, ot) for ot, _ in parsed_tasks if ot != title
        )
        if blocked_norm not in _UNBLOCKED_VALUES and not refs_other_task:
            continue

        deps_field = fields.get("Dependencies", "none")
        deps_parts = [deps_field] if deps_field.strip("` .;,").lower() not in _UNBLOCKED_VALUES else []
        if refs_other_task:
            deps_parts.append(blocked_raw)
        deps_raw = ", ".join(deps_parts) if deps_parts else "none"

        has_files_field = "Files" in fields
        files_raw = fields.get("Files", "")
        is_explicit_none = has_files_field and files_raw.strip("` .;,").lower() in {"none", "n/a", "-"}
        files = [
            norm
            for tok in _split_file_tokens(files_raw)
            if (norm := _normalize_file_token(tok))
        ]
        satisfied_files = is_explicit_none or bool(files)
        active_tasks.append((title, deps_raw, files, satisfied_files))

    n = len(active_tasks)
    if n < 2:
        return

    reachable: list[set[int]] = [set() for _ in range(n)]
    for i, (_, deps_raw, _, _) in enumerate(active_tasks):
        deps_norm = deps_raw.strip("` .;,").lower()
        if deps_norm in _UNBLOCKED_VALUES:
            continue
        for j, (other_title, _, _, _) in enumerate(active_tasks):
            if i != j and _task_depends_on(deps_raw, other_title):
                reachable[i].add(j)

    changed = True
    while changed:
        changed = False
        for i in range(n):
            extra: set[int] = set()
            for j in reachable[i]:
                extra |= reachable[j]
            extra.discard(i)
            if not extra.issubset(reachable[i]):
                reachable[i] |= extra
                changed = True

    concurrent_indices: set[int] = set()
    concurrent_pairs: list[tuple[int, int]] = []
    for i in range(n):
        for j in range(i + 1, n):
            if j not in reachable[i] and i not in reachable[j]:
                concurrent_indices.add(i)
                concurrent_indices.add(j)
                concurrent_pairs.append((i, j))

    if require_files:
        for i in sorted(concurrent_indices):
            title, _, _, satisfied_files = active_tasks[i]
            if not satisfied_files:
                errors.append(
                    f"{pkg_label}/tasks.md: parallel task '{title}' missing required '- Files:' write-set"
                )

    for i, j in concurrent_pairs:
        t1_title, _, t1_files, _ = active_tasks[i]
        t2_title, _, t2_files, _ = active_tasks[j]
        overlaps: list[str] = []
        for p1 in t1_files:
            for p2 in t2_files:
                if _paths_overlap(p1, p2):
                    overlaps.append(p1 if p1 == p2 else f"{p1} <-> {p2}")
        if overlaps:
            unique_overlaps = sorted(set(overlaps))
            errors.append(
                f"{pkg_label}/tasks.md: parallel tasks '{t1_title}' and '{t2_title}' "
                f"have overlapping '- Files:' write-set ({', '.join(unique_overlaps)}); "
                "serialize via '- Dependencies:' or split files"
            )


# A bare "exit 3" may be command text, so without "code" the number must be backticked or parenthesized.
_EXIT_CODE_RE = re.compile(
    r"(?:(?:\bexit\s+(?:code|status)|\(exit)\b\s*[:=]?\s*`?|\bexit(?:ed)?(?:\s+with)?:?\s+`)(-?\d+)",
    re.IGNORECASE,
)
# "expected" must qualify the code itself; "expected 200, got 500" is a failure message.
_EXPECTED_EXIT_RE = re.compile(
    r"`?\s*[,;(—–-]?\s*(?:as\s+)?expected\b(?!\s*[:=]|\s+\d)(?![^)\n]*\b(?:got|but|received|actual)\b)", re.IGNORECASE
)
_EXIT_SPAN_RE = re.compile(r"(?:exit(?:ed)?(?:\s+(?:code|status))?\s*[:=]?\s*)?-?\d+", re.IGNORECASE)
_MANUAL_COMMAND_RE = re.compile(r"[`\s]*(?:N/?A|manual)(?![\w./-])", re.IGNORECASE)


def _exit_code_text(text: str) -> str:
    """Drop inline code that is command text, keeping spans that only state an exit code."""
    return re.sub(r"(`+)(?!`)(.*?)(?<!`)\1(?!`)", lambda m: m[0] if _EXIT_SPAN_RE.fullmatch(m[2].strip()) else "", text)


def _run_command_problem(block: list[tuple[str, str]]) -> tuple[str, bool] | None:
    """Return (why a run's command record cannot support a PASS, whether it is merely missing), or None."""
    commands: list[tuple[str, str]] = []  # (raw, masked) text of each command and its details
    shared = ""  # text whose exit code covers every command
    field = ""
    in_list = False
    item_indent: int | None = None
    for masked, raw in block[1:]:
        # A bare `- Commands:` header may be followed by nested bullets or by sibling ones.
        item = re.match(r"^(\s*)(?:[-*]|\d+[.)])\s+(?=`|N/A\b)", masked) if field == "command" and in_list else None
        if item and (item_indent is None or len(item[1]) <= item_indent):
            item_indent = len(item[1])
            commands.append((raw[item.end():], masked[item.end():]))
        elif m := re.match(r"^[-*]\s+([^:]+):(.*)$", masked):
            in_list = not m.group(2).strip("* ")
            item_indent = None
            field = m.group(1).strip("* ").lower()
            if re.match(r"commands?\b", field):
                field = "command"
                commands.append((m.group(2), m.group(2)))
                shared += f"{m.group(1)}\n"
            elif field == "exit code":
                shared += f"{masked}\n"
        elif re.match(r"^(?:[-*]\s|#)", masked):
            field = ""
        elif field == "command":
            prev_raw, prev_masked = commands[-1]
            commands[-1] = (f"{prev_raw}\n{raw}", f"{prev_masked}\n{masked}")
    commands = [c for c in commands if c[0].strip("*` \n")]
    if not commands:
        return "has no '- Command:' entry", True
    shared = _exit_code_text(shared)
    texts = [_exit_code_text(masked) for _, masked in commands]
    for text in (shared, *texts):
        for m in _EXIT_CODE_RE.finditer(text):
            if int(m[1]) != 0 and not _EXPECTED_EXIT_RE.match(text, m.end()):
                return f"recorded exit code {m[1]}; write '(exit code: `{m[1]}`, expected)' if that is the passing result", False
    bare = sum(
        not (_EXIT_CODE_RE.search(text) or _MANUAL_COMMAND_RE.match(raw))
        for (raw, _), text in zip(commands, texts, strict=True)
    )
    if bare and not _EXIT_CODE_RE.search(shared):
        which = "its command" if len(commands) == 1 else f"{bare} of its {len(commands)} commands"
        return f"records no exit code for {which}", True
    return None


def _validate_execution_runs(
    verif_text: str,
    planned_sec: str,
    spec_acs: list[str],
    status: str,
    pkg_label: str,
    errors: list[str],
    notes: list[str],
    *,
    single_target: bool = True,
    committed_runs: frozenset[str] = frozenset(),
) -> dict[str, list[str]]:
    """Validate recorded runs; for a single target, return the ACs each run's title supplies the latest PASS for."""
    exec_sec = _extract_section(verif_text, "Execution evidence")
    run_blocks = [
        p for p in re.split(r"(?=^###\s+Run\s+\d+\b)", exec_sec, flags=re.MULTILINE)
        if re.match(r"^###\s+Run\s+\d+\b", p)
    ]
    if "No checks have been executed." in exec_sec or not run_blocks:
        errors.append(f"{pkg_label}/verification.md: Execution evidence missing run record in {status}")
        return {}

    raw_blocks: list[list[tuple[str, str]]] = []
    in_evidence = in_run = False
    for masked, raw in _masked_lines(verif_text):
        if masked.startswith("## "):
            in_evidence = masked[3:].strip().lower().startswith("execution evidence")
            in_run = False
        elif in_evidence and re.match(r"^###\s+Run\s+\d+\b", masked):
            in_run = True
            raw_blocks.append([])
        if in_run:
            raw_blocks[-1].append((masked, raw))

    ac_outcomes: dict[str, str] = {}
    ac_run: dict[str, int] = {}
    run_by_slug: dict[str, tuple[dict[str, str], str | None]] = {}
    any_result_line = False
    block_fallback: str | None = None

    for run_idx, block in enumerate(run_blocks):
        base_slug = heading_slug(block.splitlines()[0].lstrip("#").strip())
        run_slug = base_slug
        if run_slug in run_by_slug:
            errors.append(f"{pkg_label}/verification.md: duplicate execution run heading slug '#{base_slug}'")
            idx = 1
            while run_slug in run_by_slug:
                run_slug = f"{base_slug}-{idx}"
                idx += 1
        block_clean = strip_fenced_code_blocks(block)
        result_lines = re.findall(r"^[-*]\s+Result:\s*(.+)$", block_clean, re.MULTILINE)
        block_acs: dict[str, str] = {}
        block_fallback = None
        for rl in result_lines:
            any_result_line = True
            line_acs, line_fallback = _parse_result_line(rl)
            block_acs.update(line_acs)
            block_fallback = line_fallback or block_fallback
        run_outcomes = dict(block_acs)
        scope = _checked_scope(block_clean, spec_acs)
        for ac in spec_acs:
            if ac in block_acs:
                continue
            if scope is not None:
                if ac in scope:
                    run_outcomes[ac] = block_fallback or "missing"
            elif block_fallback == "FAIL":
                run_outcomes[ac] = "FAIL"
            elif block_fallback == "PASS" and ac not in ac_outcomes:
                # Without a scope, a bare PASS cannot be shown to have re-run an earlier failure.
                run_outcomes[ac] = "PASS"
        ac_outcomes.update(run_outcomes)
        ac_run.update(dict.fromkeys(run_outcomes, run_idx))
        run_by_slug[run_slug] = (block_acs, block_fallback)

    if not any_result_line:
        errors.append(f"{pkg_label}/verification.md: execution runs missing Result line in {status}")
    elif not spec_acs:
        if block_fallback != "PASS":
            errors.append(f"{pkg_label}/verification.md: latest execution run Result is '{block_fallback or 'missing'}' (expected PASS) in {status}")
    else:
        for ac in spec_acs:
            outcome = ac_outcomes.get(ac, "missing")
            if outcome != "PASS":
                errors.append(f"{pkg_label}/verification.md: {ac} latest Result is '{outcome}' (expected PASS) in {status}")

    relied_on_titles: dict[str, list[str]] = {}
    if single_target:
        # Only runs that supply an AC's latest PASS are evidence; earlier failed runs are history.
        relied_on: dict[int, list[str]] = {}
        for ac in dict.fromkeys(spec_acs):
            if ac_outcomes.get(ac) == "PASS":
                relied_on.setdefault(ac_run[ac], []).append(ac)
        for run_idx, acs in sorted(relied_on.items()):
            title = raw_blocks[run_idx][0][0].lstrip("#").strip()
            relied_on_titles[title] = acs
            if problem := _run_command_problem(raw_blocks[run_idx]):
                reason, is_missing = problem
                # Demanding a record nobody kept would invite invented evidence, so committed history only gets a note.
                sink = notes if is_missing and title in committed_runs else errors
                sink.append(f"{pkg_label}/verification.md: '{title}' passes {', '.join(acs)} but {reason}")

    current_ac: str | None = None
    for line in planned_sec.splitlines():
        hm = VERIF_AC_HEADING_RE.match(line)
        if hm:
            current_ac = hm.group(1)
        elif current_ac and re.match(r"^[-*]\s+Execution:", line):
            for anchor in re.findall(r"\]\([^)]*#(run-[^)\s]+)\)", line):
                if anchor not in run_by_slug:
                    continue
                r_acs, r_fb = run_by_slug[anchor]
                linked_outcome = r_acs.get(current_ac, r_fb)
                if linked_outcome is not None and linked_outcome != "PASS":
                    errors.append(
                        f"{pkg_label}/verification.md: {current_ac} Execution links to '#{anchor}' which recorded '{linked_outcome}'"
                    )
    return relied_on_titles


def _validate_verification(
    verif_text: str,
    spec_acs: list[str],
    status: str,
    pkg_label: str,
    errors: list[str],
    notes: list[str],
    *,
    single_target: bool = True,
    committed_runs: frozenset[str] = frozenset(),
) -> dict[str, list[str]]:
    """Validate verification.md and return the ACs each relied-on run supplies the latest PASS for."""
    relied_on: dict[str, list[str]] = {}
    verif_clean = strip_fenced_code_blocks(verif_text)
    planned_sec = _extract_section(verif_text, "Planned checks")
    if not planned_sec:
        errors.append(f"{pkg_label}/verification.md: missing or empty '## Planned checks' section")
    planned_headings = set(VERIF_AC_HEADING_RE.findall(verif_clean))
    for ac in spec_acs:
        if ac not in planned_headings:
            errors.append(f"{pkg_label}/verification.md: missing planned check heading for {ac}")

    if status in {"In-Testing", "Verified"}:
        if re.search(r"^[-*]\s+Execution:\s*(?:Not run\b|Blocked pending)", verif_clean, re.MULTILINE):
            errors.append(f"{pkg_label}/verification.md: planned check still marked Not run / Blocked pending in {status}")
        relied_on = _validate_execution_runs(
            verif_text, planned_sec, spec_acs, status, pkg_label, errors, notes,
            single_target=single_target, committed_runs=committed_runs,
        )

    if status == "Verified":
        obs_sec = _extract_section(verif_text, "Real-world observations")
        if not obs_sec or obs_sec.strip() == "No real-world confirmation has been recorded.":
            errors.append(f"{pkg_label}/verification.md: Real-world observations missing confirmation for Verified")
        elif single_target and not _has_iso_date(obs_sec):
            errors.append(f"{pkg_label}/verification.md: Real-world observations have no dated entry for Verified")
    return relied_on


_INV_DECL_RE = re.compile(r"^\s*(?:[-*]\s+|\d+[.)]\s+|\|\s*|#{2,6}\s+)[`*_]*INV-(\d+)\b", re.MULTILINE)
_INV_REF_RE = re.compile(r"\bINV-(\d+)\b(?:`?(?:\s*(?:\.\.|[–—])\s*`?INV-(\d+)|(?:\.\.|–)`?(\d+))\b)?")


def _validate_invariants(contents: dict[str, str], pkg_label: str, errors: list[str]) -> None:
    """Require each `INV-k` that opens a design.md bullet, row, or heading to reach a task and a planned check."""
    declared = dict.fromkeys(int(n) for n in _INV_DECL_RE.findall(strip_fenced_code_blocks(contents["design.md"])))
    sections = re.split(r"^(?=## )", strip_fenced_code_blocks(contents["tasks.md"]), flags=re.MULTILINE)
    task_text = "".join(sec for sec in sections if re.match(r"## Task\b", sec))
    for doc, text, what in (
        ("tasks.md", task_text, "task"),
        ("verification.md", _extract_section(contents["verification.md"], "Planned checks"), "planned check"),
    ):
        cited = [(int(a), max(int(a), int(b or c or a))) for a, b, c in _INV_REF_RE.findall(text)]
        for num in declared:
            if not any(first <= num <= last for first, last in cited):
                errors.append(f"{pkg_label}/{doc}: no {what} mentions INV-{num} declared in design.md")


def _validate_cited_paths(
    pkg_dir: Path,
    contents: dict[str, str],
    workspace_root: Path,
    status: str,
    pkg_label: str,
    errors: list[str],
) -> None:
    """Verify cited file paths in design.md and tasks.md exist under workspace_root."""
    raw_entries: list[tuple[str, str]] = []
    if "design.md" in contents:
        comp_sec = _extract_section(contents["design.md"], "Components")
        for row in _parse_table_rows(comp_sec):
            if len(row) >= 2:
                for tok in _split_file_tokens(row[1]):
                    raw_entries.append(("design.md", tok))
    if "tasks.md" in contents:
        for _, fields in _parse_task_blocks(contents["tasks.md"]):
            for tok in _split_file_tokens(fields.get("Files", "")):
                raw_entries.append(("tasks.md", tok))

    entries_by_key: dict[tuple[str, str], bool] = {}
    for doc_name, raw_tok in raw_entries:
        norm, is_new = _parse_file_token(raw_tok)
        if not norm:
            continue
        key = (doc_name, norm)
        entries_by_key[key] = is_new if key not in entries_by_key else (entries_by_key[key] and is_new)

    rel_files: list[str] | None = None
    for (doc_name, norm), all_marked_new in entries_by_key.items():
        allow_missing = all_marked_new and status in {"Planning", "In-Progress"}

        if _has_glob(norm):
            static_root_str = _glob_static_root(norm)
            if norm.startswith(".."):
                static_root = (pkg_dir / static_root_str).resolve()
            else:
                static_root = (workspace_root / static_root_str.lstrip("/")).resolve()
            if not static_root.is_relative_to(workspace_root):
                errors.append(f"{pkg_label}/{doc_name}: cited path '{norm}' escapes workspace root")
                continue
            if allow_missing:
                continue
            if rel_files is None:
                rel_files = [
                    p.relative_to(workspace_root).as_posix()
                    for p in workspace_root.rglob("*")
                    if ".git" not in p.parts
                ]
            pat = norm.lstrip("/")
            if not any(_glob_match(pat, cand) for cand in rel_files):
                errors.append(
                    f"{pkg_label}/{doc_name}: cited glob '{norm}' matched no existing files under workspace root"
                )
        else:
            if norm.startswith(".."):
                dest = (pkg_dir / norm).resolve()
            else:
                dest = (workspace_root / norm.lstrip("/")).resolve()
            if not dest.is_relative_to(workspace_root):
                errors.append(f"{pkg_label}/{doc_name}: cited path '{norm}' escapes workspace root")
                continue
            if not allow_missing and not dest.exists():
                errors.append(
                    f"{pkg_label}/{doc_name}: cited path '{norm}' does not exist under workspace root"
                )


def _validate_requirement_bodies(req_section: str, pkg_label: str, errors: list[str]) -> None:
    """Check each `### REQ-NNN` body for its source, statement, and delta fields."""
    for block in re.split(r"(?=^#{2,6}\s+`?REQ-\d+)", req_section, flags=re.MULTILINE):
        req_m = DECLARED_REQ_RE.match(block)
        if not req_m:
            continue
        req = req_m.group(1)
        if not re.search(r"^[-*]\s+Source intent:[ \t]*\S", block, re.MULTILINE | re.IGNORECASE):
            errors.append(f"{pkg_label}/spec.md: {req} states no 'Source intent'")
        stmt = re.search(r"^[-*]\s+Statement:(.*?)(?=^[-*#]|\Z)", block, re.MULTILINE | re.DOTALL | re.IGNORECASE)
        if not stmt or not re.search(r"\bSHALL\b", stmt.group(1), re.IGNORECASE):
            errors.append(f"{pkg_label}/spec.md: {req} has no 'Statement' with SHALL")
        if re.search(r"^[-*]\s+(?:Changes|Retires):", block, re.MULTILINE) and not re.search(
            r"^[-*]\s+Previous contract:[ \t]*\S", block, re.MULTILINE | re.IGNORECASE
        ):
            errors.append(f"{pkg_label}/spec.md: {req} changes prior behavior but states no 'Previous contract'")


def _validate_history(
    spec_text: str, status: str, pkg_label: str, errors: list[str], *, single_target: bool
) -> None:
    """Require a recorded transition; for a single target, a dated entry that names the current status."""
    hist = _extract_section(spec_text, "Approvals and lifecycle history")
    if not hist or hist.strip() == "No approval or lifecycle transition has been recorded yet.":
        errors.append(f"{pkg_label}/spec.md: Approvals and lifecycle history missing confirmation for {status}")
    elif single_target and not any(
        status.lower() in entry.lower() and _has_iso_date(entry)
        for entry in re.split(r"^(?=[-*|#])", hist, flags=re.MULTILINE)
    ):
        errors.append(f"{pkg_label}/spec.md: no dated lifecycle history entry names current status '{status}'")


_GIT_LOCATION_VARS = {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX"}


def _git(cwd: Path, *args: str) -> str | None:
    """Run a read-only git command, or return None when git or its history is unavailable."""
    # Hooks export repository locations relative to their own directory, which break `-C`.
    env = {k: v for k, v in os.environ.items() if k not in _GIT_LOCATION_VARS} | {"GIT_OPTIONAL_LOCKS": "0"}
    try:
        proc = subprocess.run(
            ["git", "-C", str(cwd), *args],
            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout if proc.returncode == 0 else None


def _file_history(pkg_dir: Path, name: str) -> Iterator[tuple[str, str]]:
    """Yield (commit, text) for each committed version of a package file, oldest first."""
    for sha in (_git(pkg_dir, "log", "--topo-order", "--reverse", "--format=%H", "--", name) or "").split():
        if text := _git(pkg_dir, "show", f"{sha}:./{name}"):
            yield sha, text


def _run_titles(verif_text: str) -> set[str]:
    evidence = _extract_section(verif_text, "Execution evidence")
    return {t.strip() for t in re.findall(r"^###\s+(Run\s+\d+\b.*)$", evidence, re.MULTILINE)}


def _committed_tested_runs(pkg_dir: Path) -> frozenset[str]:
    """Return run titles in HEAD's verification.md when HEAD already records the package as tested."""
    spec_text = _git(pkg_dir, "show", "HEAD:./spec.md")
    if spec_text is None or not _is_iso_date(_parse_metadata_fields(spec_text).get("First entered In-Testing", "")):
        return frozenset()
    return frozenset(_run_titles(_git(pkg_dir, "show", "HEAD:./verification.md") or ""))


def _note_stale_evidence(
    pkg_dir: Path,
    workspace_root: Path,
    tasks_text: str,
    spec_acs: list[str],
    relied_on: dict[str, list[str]],
    notes: list[str],
) -> None:
    """Note passing runs whose tasks' `- Files:` differ now from the commit that first recorded the run."""
    recorded: dict[str, str] = {}
    for sha, text in _file_history(pkg_dir, "verification.md"):
        for title in _run_titles(text) & relied_on.keys():
            recorded.setdefault(title, sha)
        if len(recorded) == len(relied_on):
            break

    specs_rel = pkg_dir.parent.relative_to(workspace_root).as_posix()
    # A repository may keep its packages at the root, where only this package and the catalog are known specs.
    spec_paths = (f"{pkg_dir.name}/", "INDEX.md") if specs_rel == "." else (f"{specs_rel}/",)
    files_by_ac: dict[str, set[str]] = {}
    for _, fields in _parse_task_blocks(tasks_text):
        files: set[str] = set()
        for tok in _split_file_tokens(fields.get("Files", "")):
            if norm := _normalize_file_token(tok):
                if norm.startswith(".."):
                    norm = posixpath.normpath(posixpath.join(specs_rel, pkg_dir.name, norm))
                files.add(norm.lstrip("/"))
        for ac in _acs_in_scope(fields.get("Covers", ""), spec_acs):
            files_by_ac.setdefault(ac, set()).update(files)

    for title, acs in relied_on.items():
        if title not in recorded or not any(files_by_ac.get(ac) for ac in acs):
            continue
        since = f"commit {recorded[title][:9]}"
        diff = _git(pkg_dir, "diff", "-z", "--name-only", "--no-renames", "--no-relative", recorded[title])
        if diff is None:
            notes.append(f"{pkg_dir.name}/verification.md: stale-evidence check did not run for '{title}' (cannot diff {since})")
            continue
        # Specification files change with every status update, so they never make a run stale.
        changed = [f for f in diff.split("\0") if f and not f.startswith(spec_paths)]
        stale = {ac: hits for ac in acs if (hits := {f for f in changed if any(_paths_overlap(p, f) for p in files_by_ac.get(ac, ()))})}
        if stale:
            paths = sorted(set().union(*stale.values()))
            shown = ", ".join(paths[:5]) + (f" and {len(paths) - 5} more" if len(paths) > 5 else "")
            notes.append(
                f"{pkg_dir.name}/verification.md: '{title}' passes {', '.join(stale)} but {shown} changed since ({since}); "
                "rerun the checks, or confirm a later package covers the change"
            )


def _requirement_bodies(spec_text: str) -> dict[str, list[str]]:
    """Return each REQ's non-blank body lines, minus the `- Current contract:` pointer a delta may add."""
    bodies: dict[str, list[str]] = {}
    current: list[str] | None = None
    level = 0
    in_pointer = False
    for masked, raw in _masked_lines(spec_text):
        heading = re.match(r"^(#{1,6})\s", masked)
        if req_m := DECLARED_REQ_RE.match(masked):
            current = bodies.setdefault(req_m.group(1), [])
            level = len(heading.group(1)) if heading else 0
            in_pointer = False
            continue
        if heading and len(heading.group(1)) <= level:
            current = None
        if current is None or not raw.strip():
            continue
        if re.match(r"^[-*]\s+Current contract:", masked):
            in_pointer = True
        elif not (in_pointer and raw[0].isspace()):
            in_pointer = False
            current.append(raw)
    return bodies


def _requirement_changes(before: str, after: str) -> Iterator[tuple[str, str]]:
    """Yield (REQ, problem) for each requirement whose body differs between two spec.md texts."""
    old, new = _requirement_bodies(before), _requirement_bodies(after)
    for req in sorted(old.keys() | new.keys()):
        if req not in new:
            yield req, "was removed"
        elif req not in old:
            yield req, "was added"
        elif old[req] != new[req]:
            yield req, "body differs"


_ENTERS_IN_PROGRESS_RE = re.compile(r"(?:->|→|=>|\bto)\s*[`*_]*In-Progress\b", re.IGNORECASE)
_LEAVES_IN_PROGRESS_RE = re.compile(r"\bIn-Progress[`*_]*\s*(?:->|→|=>|to\b)", re.IGNORECASE)


_APPROVES_RE = re.compile(r"\b(?:approv|authori[sz])", re.IGNORECASE)
_WITHHOLDS_RE = re.compile(r"\b(?:not|never|without|pending|awaiting|needs?)\b[^.;,]*\b(?:approv|authori[sz])", re.IGNORECASE)


def _approval_count(spec_text: str) -> int:
    """Count dated history entries that move the package into In-Progress or approve work under that status."""
    hist = _extract_section(spec_text, "Approvals and lifecycle history")
    return sum(
        _has_iso_date(entry)
        and "in-progress" in entry.lower()
        and (
            _ENTERS_IN_PROGRESS_RE.search(entry) is not None
            or bool(_APPROVES_RE.search(entry) and not _WITHHOLDS_RE.search(entry) and not _LEAVES_IN_PROGRESS_RE.search(entry))
        )
        for entry in re.split(r"^(?=[-*|#])", hist, flags=re.MULTILINE)
    )


def _validate_approved_requirements(pkg_dir: Path, spec_text: str, errors: list[str], notes: list[str]) -> None:
    """Compare REQ/AC bodies with the first commit that records as many approvals as spec.md does now.

    Counting, rather than matching text, keeps a reworded old entry from passing as a new approval.
    """
    label = f"{pkg_dir.name}/spec.md"
    if _git(pkg_dir, "rev-parse", "HEAD") is None:
        return
    approvals = _approval_count(spec_text)
    if not approvals:
        notes.append(f"{label}: approval check did not run (history has no dated '-> In-Progress' entry)")
        return
    for sha, approved in _file_history(pkg_dir, "spec.md"):
        if _approval_count(approved) >= approvals:
            break
    else:
        notes.append(f"{label}: approval check did not run (no commit holds the current In-Progress approval yet)")
        return
    # Descoping a deferred requirement removes work that was never approved for implementation.
    deferred = set(PROVISIONAL_REQ_RE.findall(strip_fenced_code_blocks(approved)))
    for req, problem in _requirement_changes(approved, spec_text):
        if problem == "was removed" and req in deferred:
            continue
        errors.append(
            f"{label}: {req} {problem} since approval (commit {sha[:9]}); "
            "restore it, or return to Planning and record a new approval as a further dated 'Planning -> In-Progress' entry"
        )


def _validate_frozen_requirements(
    pkg_dir: Path, spec_text: str, first_entered: str, errors: list[str], notes: list[str]
) -> bool:
    """Compare REQ/AC bodies with the commit that first recorded `First entered In-Testing`.

    Return whether the package counts as tested; without readable history its own date decides.
    """
    label = f"{pkg_dir.name}/spec.md"
    pattern = r"^[-*][[:space:]]+First entered In-Testing:[[:space:]]*[0-9]{4}-"
    log = _git(pkg_dir, "log", "--topo-order", "--reverse", "--format=%H", "-a", f"-G{pattern}", "--", "spec.md")
    if log is None:
        notes.append(f"{label}: frozen REQ/AC check did not run, nor did the approval and stale-evidence checks (no readable git history)")
        return _is_iso_date(first_entered)
    if (_git(pkg_dir, "rev-parse", "--is-shallow-repository") or "").strip() == "true":
        notes.append(f"{label}: frozen REQ/AC check saw only a shallow clone; earlier edits may be missed")
    for sha in log.split():
        frozen_text = _git(pkg_dir, "show", f"{sha}:./spec.md")
        frozen_date = _parse_metadata_fields(frozen_text or "").get("First entered In-Testing", "")
        if frozen_text and _is_iso_date(frozen_date):
            break
    else:
        if _is_iso_date(first_entered):
            notes.append(f"{label}: frozen REQ/AC check did not run (no commit records 'First entered In-Testing' yet)")
        return False

    since = f"commit {sha[:9]}"
    if first_entered != frozen_date:
        errors.append(
            f"{label}: First entered In-Testing is '{first_entered}' but was first recorded as {frozen_date} in {since}; never reset it"
        )
    for req, problem in _requirement_changes(frozen_text, spec_text):
        errors.append(f"{label}: {req} {problem} since testing began ({since}); restore it and use a linked delta package")
    return True


def _validate_single_package(
    pkg_dir: Path,
    *,
    stage: str,
    single_target: bool,
    workspace_root: Path,
    index_records: dict[str, dict[str, Any]],
    slug_cache: dict[Path, set[str]],
    errors: list[str],
    notes: list[str],
    check_paths: bool = False,
) -> tuple[list[str], list[str]]:
    """Validate one spec package directory and return (declared_reqs, declared_adrs)."""
    pkg_id = pkg_dir.name
    spec_path = pkg_dir / "spec.md"
    if not spec_path.is_file():
        errors.append(f"{pkg_id}: missing or empty required file 'spec.md'")
        return [], []
    spec_text = _read_utf8(spec_path, f"{pkg_id}/spec.md", errors)
    if spec_text is None:
        return [], []
    if not spec_text.strip():
        errors.append(f"{pkg_id}: missing or empty required file 'spec.md'")
        return [], []

    spec_clean = strip_fenced_code_blocks(spec_text)
    meta = _parse_metadata_fields(spec_text)
    status = meta.get("Status", "")
    if status not in VALID_STATUSES:
        errors.append(f"{pkg_id}/spec.md: invalid Status '{status}'")
    if meta.get("Feature ID", "") != pkg_id:
        errors.append(f"{pkg_id}/spec.md: Feature ID '{meta.get('Feature ID', '')}' does not match directory '{pkg_id}'")

    is_abandoned = status == "Abandoned"
    is_workspace_planning = not single_target and status == "Planning"
    contents: dict[str, str] = {"spec.md": spec_text}
    _check_prose_hygiene(f"{pkg_id}/spec.md", spec_text, errors)
    _check_links(spec_path, spec_text, workspace_root, slug_cache, errors, f"{pkg_id}/spec.md")

    other_docs = ("decisions.md",) if stage == "gate1" else ("decisions.md",) + DERIVED_DOCS
    for fname in other_docs:
        fpath = pkg_dir / fname
        if not fpath.is_file():
            if not (is_abandoned or is_workspace_planning):
                errors.append(f"{pkg_id}: missing or empty required file '{fname}'")
            continue
        text = _read_utf8(fpath, f"{pkg_id}/{fname}", errors)
        if text is None:
            continue
        if not text.strip():
            if not (is_abandoned or is_workspace_planning):
                errors.append(f"{pkg_id}: missing or empty required file '{fname}'")
            continue
        contents[fname] = text
        _check_prose_hygiene(f"{pkg_id}/{fname}", text, errors)
        _check_links(fpath, text, workspace_root, slug_cache, errors, f"{pkg_id}/{fname}")

    declared_reqs = DECLARED_REQ_RE.findall(spec_clean)
    if not declared_reqs:
        errors.append(f"{pkg_id}/spec.md: no declared REQ-NNN headings found")
    elif len(declared_reqs) != len(set(declared_reqs)):
        errors.append(f"{pkg_id}/spec.md: duplicate REQ-NNN declaration within package")

    decisions_clean = strip_fenced_code_blocks(contents["decisions.md"]) if "decisions.md" in contents else ""
    declared_adrs = DECLARED_ADR_RE.findall(decisions_clean)
    if len(declared_adrs) != len(set(declared_adrs)):
        errors.append(f"{pkg_id}/decisions.md: duplicate ADR-NNN declaration within package")

    if pkg_id not in index_records:
        errors.append(f"INDEX.md: missing catalog entry for '{pkg_id}'")
    else:
        rec = index_records[pkg_id]
        if rec.get("ambiguous_hyphen") and (single_target or "First entered In-Testing" in meta):
            errors.append(
                f"INDEX.md: ambiguous ' - ' separator in catalog row for '{pkg_id}'; "
                "use '..' or '–' for inclusive ranges, or ',' for non-contiguous IDs"
            )
        if rec["status"] != status:
            errors.append(f"INDEX.md: status '{rec['status']}' mismatches spec.md '{status}' for '{pkg_id}'")
        if rec["reqs"] != set(declared_reqs):
            errors.append(f"INDEX.md: REQ IDs {sorted(rec['reqs'])} mismatch spec.md {sorted(set(declared_reqs))} for '{pkg_id}'")
        if rec["adrs"] != set(declared_adrs):
            errors.append(f"INDEX.md: ADR IDs {sorted(rec['adrs'])} mismatch decisions.md {sorted(set(declared_adrs))} for '{pkg_id}'")

    unique_reqs = list(dict.fromkeys(declared_reqs))
    unique_adrs = list(dict.fromkeys(declared_adrs))
    if is_abandoned:
        return unique_reqs, unique_adrs

    req_section = _extract_section(spec_text, "Requirements")
    spec_acs = AC_DECL_RE.findall(req_section)
    for ac in sorted({ac for ac in spec_acs if spec_acs.count(ac) > 1}):
        errors.append(f"{pkg_id}/spec.md: duplicate {ac} declaration within package")
    provisional_reqs = set(PROVISIONAL_REQ_RE.findall(spec_clean))
    provisional_acs = set(PROVISIONAL_AC_RE.findall(spec_clean))

    if not is_workspace_planning:
        if not req_section:
            errors.append(f"{pkg_id}/spec.md: missing or empty '## Requirements' section")
        for req in unique_reqs:
            req_num = req.split("-", 1)[1]
            if not any(ac.startswith(f"AC-{req_num}-") for ac in spec_acs):
                errors.append(f"{pkg_id}/spec.md: {req} has no declared AC-{req_num}-* acceptance criteria")

        first_entered = meta.get("First entered In-Testing", "")
        # Tested packages have frozen REQ/AC/ADR bodies, so authoring rules apply only until that is committed.
        # Under `--all`, packages that predate the `First entered In-Testing` field are exempt too.
        if single_target:
            tested = _validate_frozen_requirements(pkg_dir, spec_text, first_entered, errors, notes)
            if not tested and status in {"In-Progress", "In-Testing", "Verified"}:
                _validate_approved_requirements(pkg_dir, spec_text, errors, notes)
        else:
            tested = _is_iso_date(first_entered) or "First entered In-Testing" not in meta
        if not tested and (status in {"Planning", "In-Progress"} or _is_iso_date(first_entered)):
            for req in unique_reqs:
                req_num = req.split("-", 1)[1]
                success = f"AC-{req_num}-1"
                if success in spec_acs and success not in provisional_acs and f"AC-{req_num}-2" not in spec_acs:
                    errors.append(f"{pkg_id}/spec.md: {req} has no boundary/failure criterion AC-{req_num}-2")
            _validate_requirement_bodies(req_section, pkg_id, errors)
            if not _extract_section(spec_text, "Non-goals"):
                errors.append(f"{pkg_id}/spec.md: missing or empty '## Non-goals' section")
            for block in re.split(r"(?=^#{2,6}\s)", decisions_clean, flags=re.MULTILINE):
                adr_m = DECLARED_ADR_RE.match(block)
                if (
                    adr_m
                    and not re.search(r"^[-*]\s+State:\s*(?:Superseded|Abandoned)", block, re.MULTILINE)
                    and not re.search(r"^[-*]\s+Inversion bound:[ \t]*\S", block, re.MULTILINE | re.IGNORECASE)
                ):
                    errors.append(f"{pkg_id}/decisions.md: {adr_m.group(1)} states no 'Inversion bound'")
        if status in {"In-Testing", "Verified"}:
            if not _is_iso_date(first_entered):
                errors.append(f"{pkg_id}/spec.md: First entered In-Testing must be YYYY-MM-DD in {status} (got '{first_entered}')")
            if provisional_reqs or provisional_acs:
                errors.append(f"{pkg_id}/spec.md: [PROVISIONAL] items cannot remain in {status}")
        if status == "Verified" or (single_target and status in {"In-Progress", "In-Testing"}):
            _validate_history(spec_text, status, pkg_id, errors, single_target=single_target)

        for doc_name, doc_text in contents.items():
            if doc_name == "spec.md":
                continue
            tokens = set(REQ_TOKEN_RE.findall(doc_text))
            for req in unique_reqs:
                if req not in tokens:
                    errors.append(f"{pkg_id}/{doc_name}: missing requirement reference {req}")

    if "decisions.md" in contents:
        _validate_gate1(contents["decisions.md"], pkg_id, errors, allow_unchecked=is_workspace_planning)

    if stage == "full":
        if "tasks.md" in contents:
            _validate_gate2_and_tasks(
                contents["tasks.md"],
                spec_acs,
                status,
                provisional_reqs,
                provisional_acs,
                pkg_id,
                errors,
                unique_reqs=unique_reqs,
                single_target=single_target,
                allow_unchecked=is_workspace_planning,
            )
        if "verification.md" in contents and not is_workspace_planning:
            relied_on = _validate_verification(
                contents["verification.md"], spec_acs, status, pkg_id, errors, notes,
                single_target=single_target,
                committed_runs=_committed_tested_runs(pkg_dir) if single_target else frozenset(),
            )
            if relied_on and "tasks.md" in contents and pkg_dir.is_relative_to(workspace_root):
                _note_stale_evidence(pkg_dir, workspace_root, contents["tasks.md"], spec_acs, relied_on, notes)
        if single_target and status != "Superseded" and all(doc in contents for doc in DERIVED_DOCS):
            _validate_invariants(contents, pkg_id, errors)
    if check_paths and status != "Superseded":
        _validate_cited_paths(pkg_dir, contents, workspace_root, status, pkg_id, errors)

    return unique_reqs, unique_adrs


def _find_workspace_root(specs_dir: Path) -> Path:
    for anc in (specs_dir, *specs_dir.parents):
        if (anc / ".git").exists():
            return anc.resolve()
    return (specs_dir.parent.parent if specs_dir.parent.name == "docs" else specs_dir.parent).resolve()


def _resolve_specs_dir(root: Path) -> tuple[Path | None, Path | None]:
    """Resolve (specs_dir, single_pkg_dir) from a workspace root, docs/specs, or package path."""
    resolved = root.resolve()
    if (resolved / "docs" / "specs").is_dir():
        return resolved / "docs" / "specs", None
    if (resolved / "INDEX.md").is_file():
        return resolved, None
    if (resolved / "spec.md").is_file():
        return resolved.parent, resolved
    if resolved.name == "specs":
        return resolved, None
    return None, None


def validate_workspace(
    root: Path | str,
    *,
    stage: str = "full",
    force_all: bool = False,
    check_paths: bool = False,
) -> dict[str, Any]:
    """Validate all specs (or one package) under root and return structured report."""
    errors: list[str] = []
    notes: list[str] = []
    specs_dir, single_pkg = _resolve_specs_dir(Path(root))
    if force_all:
        single_pkg = None
    if specs_dir is None or not specs_dir.is_dir():
        return {"valid": False, "errors": [f"docs/specs directory not found under '{root}'"], "notes": notes, "packages": []}

    index_path = specs_dir / "INDEX.md"
    if not index_path.is_file():
        return {"valid": False, "errors": [f"Missing catalog file: {index_path}"], "notes": notes, "packages": []}

    index_text = _read_utf8(index_path, "INDEX.md", errors)
    if index_text is None:
        return {"valid": False, "errors": errors, "notes": notes, "packages": []}

    workspace_root = _find_workspace_root(specs_dir)
    slug_cache: dict[Path, set[str]] = {}
    _check_links(index_path, index_text, workspace_root, slug_cache, errors, "INDEX.md")
    index_records = _parse_index(index_text, errors)

    all_pkg_dirs = sorted(p.resolve() for p in specs_dir.iterdir() if p.is_dir() and not p.name.startswith("."))
    if single_pkg is not None and single_pkg not in all_pkg_dirs:
        all_pkg_dirs = sorted([*all_pkg_dirs, single_pkg])
    target_dirs = [single_pkg] if single_pkg else all_pkg_dirs
    if not target_dirs:
        errors.append(f"No specification packages found under '{specs_dir}'")
    req_owners: dict[str, list[str]] = {}
    adr_owners: dict[str, list[str]] = {}

    for pkg_dir in all_pkg_dirs:
        if pkg_dir in target_dirs:
            reqs, adrs = _validate_single_package(
                pkg_dir,
                stage=stage,
                single_target=single_pkg is not None,
                workspace_root=workspace_root,
                index_records=index_records,
                slug_cache=slug_cache,
                errors=errors,
                notes=notes,
                check_paths=check_paths,
            )
        else:
            spec_p = pkg_dir / "spec.md"
            dec_p = pkg_dir / "decisions.md"
            spec_txt = _read_utf8(spec_p, f"{pkg_dir.name}/spec.md", errors) if spec_p.is_file() else None
            dec_txt = _read_utf8(dec_p, f"{pkg_dir.name}/decisions.md", errors) if dec_p.is_file() else None
            reqs = DECLARED_REQ_RE.findall(strip_fenced_code_blocks(spec_txt)) if spec_txt else []
            adrs = DECLARED_ADR_RE.findall(strip_fenced_code_blocks(dec_txt)) if dec_txt else []
        for req in dict.fromkeys(reqs):
            req_owners.setdefault(req, []).append(pkg_dir.name)
        for adr in dict.fromkeys(adrs):
            adr_owners.setdefault(adr, []).append(pkg_dir.name)

    if not single_pkg:
        pkg_names = {p.name for p in all_pkg_dirs}
        for feat_id in index_records:
            if feat_id not in pkg_names:
                errors.append(f"INDEX.md: catalog entry '{feat_id}' has no package directory")

    for kind, owners_map in (("REQ", req_owners), ("ADR", adr_owners)):
        for item_id, owners in sorted(owners_map.items()):
            if len(owners) > 1 and (single_pkg is None or single_pkg.name in owners):
                errors.append(f"Duplicate declared {kind} {item_id} across packages: {', '.join(owners)}")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "notes": notes,
        "packages": [p.name for p in target_dirs],
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for validate_specs."""
    parser = argparse.ArgumentParser(description="Validate five-document docs/specs packages.")
    parser.add_argument("target", nargs="?", default=".", help="Workspace root, docs/specs, or package path")
    parser.add_argument("--all", action="store_true", help="Validate all packages under docs/specs")
    parser.add_argument("--stage", choices=("gate1", "full"), default="full", help="Validation stage")
    parser.add_argument(
        "--check-paths",
        action="store_true",
        help="Verify cited design.md and tasks.md file paths exist under workspace root",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    report = validate_workspace(
        Path(args.target),
        stage=args.stage,
        force_all=args.all,
        check_paths=args.check_paths,
    )

    if args.json:
        print(json.dumps(report, indent=2))
        return 0 if report["valid"] else 1
    for note in report["notes"]:
        print(f"NOTE: {note}", file=sys.stderr)
    if report["valid"]:
        print(f"OK ({len(report['packages'])} package(s) validated, stage={args.stage})")
    else:
        for err in report["errors"]:
            print(f"ERROR: {err}", file=sys.stderr)
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())

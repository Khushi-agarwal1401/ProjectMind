"""Deterministic heuristic auditing for Excel workbooks."""
from __future__ import annotations

import csv
import html
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .explanations import explain


ERRORS = ("#REF!", "#DIV/0!", "#NAME?", "#VALUE!", "#N/A", "#NUM!", "#NULL!")
VOLATILE = ("NOW", "TODAY", "RAND", "RANDBETWEEN", "OFFSET", "INDIRECT", "CELL", "INFO")
CELL_REF = re.compile(r"(?<![A-Z0-9_])\$?[A-Z]{1,3}\$?\d+(?![A-Z0-9_])", re.I)
RANGE_REF = re.compile(r"(?<![A-Z0-9_])\$?([A-Z]{1,3})\$?(\d+):\$?([A-Z]{1,3})\$?(\d+)(?![A-Z0-9_])", re.I)
NUMBER = re.compile(r"(?<![A-Z0-9_])(?:\d+\.?\d*|\.\d+)(?![A-Z0-9_])", re.I)
TOTAL_LABEL = re.compile(r"total|revenue|amount|balance|sum|net|gross", re.I)


def _cell_value(sheet, coordinate: str):
    return sheet[coordinate].value


def _source_totals(source: Path) -> dict[str, float]:
    if source.suffix.lower() == ".csv":
        with source.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
        candidates = [(row[0].strip().casefold(), row[-1].strip()) for row in rows if len(row) >= 2]
    else:
        import openpyxl
        workbook = openpyxl.load_workbook(source, read_only=True, data_only=True)
        candidates = []
        for sheet in workbook.worksheets:
            for row in sheet.iter_rows(values_only=True):
                if len(row) >= 2 and row[0] is not None:
                    candidates.append((str(row[0]).strip().casefold(), row[-1]))
    totals = {}
    for label, value in candidates:
        try:
            if TOTAL_LABEL.search(label):
                totals[label] = float(value)
        except (TypeError, ValueError):
            continue
    return totals


def audit_sheet(path: Path, source: Path | None = None) -> dict[str, Any]:
    """Inspect workbook structure and formula patterns without recalculating formulas."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Spreadsheet not found: {path}")
    try:
        import openpyxl
        from openpyxl.formula.translate import Translator
        from openpyxl.utils.cell import range_boundaries
    except ImportError:
        return {"status": "skipped", "grade": "Unverified", "reason": "skipped: spreadsheet auditing needs openpyxl; install with: python -m pip install 'projectmind-cli[sheets]'",
                "findings": [], "limits": ["Workbook contents were not read because openpyxl is unavailable."], "explanations": {"Unverified": explain("unverified")}}
    try:
        workbook = openpyxl.load_workbook(path, data_only=False, read_only=False, keep_links=True)
        cached = openpyxl.load_workbook(path, data_only=True, read_only=False, keep_links=False)
    except Exception as exc:
        return {"status": "incomplete", "grade": "Unverified", "reason": f"Workbook could not be opened ({type(exc).__name__}).",
                "findings": [], "limits": ["Encrypted, damaged, macro-enabled, or unsupported workbook features may not be readable."],
                "explanations": {"Unverified": explain("unverified")}}

    findings: list[dict[str, Any]] = []
    inspected_formulas = 0
    formula_count = 0
    formula_cells: dict[str, dict[str, str]] = defaultdict(dict)
    known_names = {str(name).casefold() for name in workbook.defined_names}
    used_names: set[str] = set()

    def add(kind: str, severity: str, sheet: str, cell: str, message: str, evidence=None):
        findings.append({"kind": kind, "severity": severity, "sheet": sheet, "cell": cell,
                         "message": message, "evidence": evidence})

    for sheet in workbook.worksheets:
        cached_sheet = cached[sheet.title]
        if sheet.sheet_state != "visible":
            add("hidden_sheet", "low", sheet.title, "", "This worksheet is hidden.")
        formulas = []
        for row in sheet.iter_rows():
            for cell in row:
                value = cell.value
                if value is not None and isinstance(value, str) and any(error in value.upper() for error in ERRORS):
                    add("formula_error", "high", sheet.title, cell.coordinate, f"Cell contains {value}.")
                if not (isinstance(value, str) and value.startswith("=")):
                    continue
                formula_count += 1
                formulas.append(cell)
                formula_cells[sheet.title][cell.coordinate] = value
                cached_value = cached_sheet[cell.coordinate].value
                if isinstance(cached_value, str) and cached_value.upper() in ERRORS:
                    add("formula_error", "high", sheet.title, cell.coordinate, f"Cached formula result is {cached_value}.")
                if re.search(r"(?:^|[^A-Z0-9_])(?:" + "|".join(VOLATILE) + r")\s*\(", value, re.I):
                    add("volatile_formula", "medium", sheet.title, cell.coordinate, "Formula uses a volatile or environment-dependent function.")
                for name in known_names:
                    if re.search(rf"(?<![A-Z0-9_]){re.escape(name)}(?![A-Z0-9_])", value, re.I):
                        used_names.add(name)
                stripped = CELL_REF.sub("", value)
                stripped = RANGE_REF.sub("", stripped)
                for number in NUMBER.finditer(stripped):
                    # Excel row/column separators and function arity are not meaningful numeric constants.
                    literal = number.group(0)
                    add("hardcoded_number", "medium", sheet.title, cell.coordinate,
                        f"Formula contains numeric literal {literal}; confirm the value is intentional.")
                if re.search(r"\bSUM\s*\(", value, re.I) and isinstance(cached_value, (int, float)):
                    match = RANGE_REF.search(value)
                    if match:
                        min_col, min_row, max_col, max_row = range_boundaries(match.group(0))
                        total = 0.0
                        values_available = True
                        for row_no in range(min_row, max_row + 1):
                            for col_no in range(min_col, max_col + 1):
                                component = cached_sheet.cell(row_no, col_no).value
                                if isinstance(component, (int, float)):
                                    total += component
                                elif component is not None:
                                    values_available = False
                        if values_available:
                            inspected_formulas += 1
                            if abs(total - float(cached_value)) > max(0.01, abs(total) * 1e-6):
                                add("total_mismatch", "high", sheet.title, cell.coordinate,
                                    "Cached total differs from the numeric components in its SUM range.", {"components": total, "cached_total": cached_value})
                # A data cell immediately beyond a SUM range is a possible omitted final row.
                for match in RANGE_REF.finditer(value):
                    min_col, min_row, max_col, max_row = range_boundaries(match.group(0))
                    for col_no, row_no in ((min_col, min_row - 1), (max_col, max_row + 1)):
                        if row_no > 0 and sheet.cell(row_no, col_no).value is not None:
                            add("short_range", "low", sheet.title, cell.coordinate,
                                f"Adjacent data at {sheet.cell(row_no, col_no).coordinate} sits just outside a referenced range.")
                            break
        # Compare formulas after translating their relative references to a common origin.
        patterns_by_column: dict[int, list[tuple[Any, str]]] = defaultdict(list)
        patterns_by_row: dict[int, list[tuple[Any, str]]] = defaultdict(list)
        for cell in formulas:
            try:
                normalized = Translator(cell.value, origin=cell.coordinate).translate_formula("A1")
            except Exception:
                continue
            patterns_by_column[cell.column].append((cell, normalized))
            patterns_by_row[cell.row].append((cell, normalized))
        for groups in (patterns_by_column, patterns_by_row):
            for group in groups.values():
                patterns = Counter(pattern for _, pattern in group)
                dominant, count = patterns.most_common(1)[0] if patterns else (None, 0)
                if count < 2 or count / len(group) < 0.6:
                    continue
                for cell, pattern in group:
                    if pattern != dominant:
                        add("inconsistent_formula", "medium", sheet.title, cell.coordinate,
                            "Formula pattern differs from the dominant relative-reference pattern in this row or column.",
                            {"formula": cell.value, "dominant_pattern": dominant})
        for dimension, hidden in sheet.row_dimensions.items():
            if hidden.hidden:
                add("hidden_row", "low", sheet.title, str(dimension), "This row is hidden.")
        for dimension, hidden in sheet.column_dimensions.items():
            if hidden.hidden:
                add("hidden_column", "low", sheet.title, str(dimension), "This column is hidden.")

    for name in sorted(known_names - used_names):
        add("unused_named_range", "low", "", name, "Defined name is not referenced by a formula.")
    external_links = len(getattr(workbook, "_external_links", []))
    for index in range(external_links):
        add("external_link", "medium", "", str(index + 1), "Workbook contains a link to an external workbook.")

    source_result = {"status": "not_requested", "matched": [], "unmatched": []}
    if source:
        try:
            source_values = _source_totals(Path(source))
            workbook_values: dict[str, float] = {}
            for sheet in cached.worksheets:
                for row in sheet.iter_rows():
                    if len(row) >= 2 and row[0].value is not None:
                        label = str(row[0].value).strip().casefold()
                        numeric = [cell.value for cell in row[1:] if isinstance(cell.value, (int, float))]
                        if TOTAL_LABEL.search(label) and numeric:
                            workbook_values[label] = float(numeric[-1])
            matched = []
            unmatched = []
            for label, value in source_values.items():
                candidate = workbook_values.get(label)
                if candidate is None:
                    unmatched.append({"label": label, "source": value})
                elif abs(candidate - value) > max(.01, abs(value) * 1e-6):
                    add("source_tie_out", "high", "", label, "Workbook total does not match the corresponding source total.", {"workbook": candidate, "source": value})
                    matched.append({"label": label, "source": value, "workbook": candidate, "matches": False})
                else:
                    matched.append({"label": label, "source": value, "workbook": candidate, "matches": True})
            source_result = {"status": "complete" if not unmatched else "partial", "matched": matched, "unmatched": unmatched}
        except Exception as exc:
            source_result = {"status": "incomplete", "reason": f"Source data could not be read ({type(exc).__name__}).", "matched": [], "unmatched": []}

    high = any(item["severity"] == "high" for item in findings)
    grade = "Broken" if high else "Low-Confidence" if formula_count or findings else "Unverified"
    status = "complete" if grade != "Unverified" and source_result.get("status") not in {"partial", "incomplete"} else "incomplete"
    not_checked = []
    if formula_count:
        not_checked.append("Formula recalculation and fresh cached values are unavailable; Excel or LibreOffice is not invoked.")
    if source_result.get("unmatched"):
        not_checked.append(f"{len(source_result['unmatched'])} source total(s) did not have an identifiable workbook total for comparison.")
    if source_result.get("status") == "incomplete":
        not_checked.append(source_result.get("reason", "Source tie-out did not complete."))
    limits = ["This audit is heuristic and does not calculate workbook formulas; cached formula values may be absent or stale.",
              "A matching formula pattern or total does not prove that the spreadsheet's business logic is correct.",
              "Formula range and total checks are best-effort and may need human review."]
    explanations = {grade: explain(grade)}
    for kind in sorted({item["kind"] for item in findings}):
        explanations[kind] = explain(kind)
    return {"schema_version": 1, "status": status, "grade": grade, "workbook": path.name,
            "summary": {"sheets": len(workbook.worksheets), "formulas": formula_count, "findings": len(findings), "cached_totals_checked": inspected_formulas},
            "findings": findings, "source_tie_out": source_result, "not_checked": not_checked,
            "limits": limits, "explanations": explanations}


def render_sheet_html(report: dict[str, Any]) -> str:
    body = "".join(f"<li><strong>{html.escape(item['severity'])} · {html.escape(item['kind'])}</strong> "
                   f"{html.escape(item['message'])} <code>{html.escape(item.get('sheet',''))}!{html.escape(item.get('cell',''))}</code></li>"
                   for item in report.get("findings", [])) or "<li>No heuristic findings were recorded.</li>"
    encoded = html.escape(json.dumps(report, ensure_ascii=False, indent=2))
    return ("<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>Spreadsheet audit</title><style>:root{color-scheme:light dark;font:16px system-ui,sans-serif}body{max-width:900px;margin:2rem auto;padding:0 1rem}li{margin:.8rem 0}pre{white-space:pre-wrap;overflow-wrap:anywhere}a:focus-visible,summary:focus-visible{outline:3px solid #2670dc}</style>"
            f"<main><h1>Spreadsheet audit · {html.escape(str(report.get('grade')))}</h1><p>{html.escape(str(report.get('workbook')))}</p>"
            f"<ul>{body}</ul><details><summary>Full audit data</summary><pre>{encoded}</pre></details></main></html>")

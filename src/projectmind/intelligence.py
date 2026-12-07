"""Deterministic, incremental Python and SQL repository intelligence."""
from __future__ import annotations

import ast
import difflib
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .engine import canonical_json

SCHEMA_VERSION = 1
SKIP_DIRS = {".git", ".projectmind", ".venv", "venv", "node_modules", "__pycache__", "dist", "build"}


def _hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _module(path: str) -> str:
    value = path[:-3] if path.endswith(".py") else path
    value = value.replace("/", ".")
    if value.endswith(".__init__"):
        value = value[:-9]
    return value


def _decorator_name(node: ast.expr) -> str:
    if isinstance(node, ast.Call):
        return _decorator_name(node.func)
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ""


def _scan_python(path: str, source: str) -> dict[str, Any]:
    tree = ast.parse(source, filename=path)
    handler_keys = {node.name: sorted({key.value for child in ast.walk(node) if isinstance(child, ast.Dict)
                                       for key in child.keys if isinstance(key, ast.Constant) and isinstance(key.value, str)})
                    for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    decorator_calls = {decorator for function in ast.walk(tree) if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
                       for decorator in function.decorator_list if isinstance(decorator, ast.Call)}
    imports: set[str] = set()
    public: list[dict[str, Any]] = []
    routes: list[dict[str, Any]] = []
    raises: set[str] = set()
    rules = []
    for line_no, line in enumerate(source.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith(("# RULE:", '"""RULE:', "'''RULE:")):
            rules.append({"line": line_no, "text": stripped.split("RULE:", 1)[1].strip().strip('"\'')})
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add("." * node.level + node.module)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and not node.name.startswith("_"):
            item = {"name": node.name, "kind": "class" if isinstance(node, ast.ClassDef) else "function", "line": node.lineno}
            public.append(item)
            for decorator in node.decorator_list:
                dec = _decorator_name(decorator)
                if dec in {"route", "get", "post", "put", "patch", "delete"}:
                    call = decorator if isinstance(decorator, ast.Call) else None
                    route_path = call.args[0].value if call and call.args and isinstance(call.args[0], ast.Constant) else None
                    method = dec.upper() if dec != "route" else "ROUTE"
                    routes.append({"method": method, "path": route_path, "handler": node.name,
                                   "returned_keys": sorted({key.value for child in ast.walk(node) if isinstance(child, ast.Dict) for key in child.keys if isinstance(key, ast.Constant) and isinstance(key.value, str)})})
        elif isinstance(node, ast.Raise) and node.exc:
            exception = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
            if isinstance(exception, ast.Name):
                raises.add(exception.id)
            elif isinstance(exception, ast.Attribute):
                raises.add(exception.attr)
        elif isinstance(node, ast.Call) and node not in decorator_calls and isinstance(node.func, ast.Attribute) and node.func.attr.lower() in {"route", "get", "post", "put", "patch", "delete"}:
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                handler = node.args[1].id if len(node.args) > 1 and isinstance(node.args[1], ast.Name) else None
                routes.append({"method": node.func.attr.upper() if node.func.attr.lower() != "route" else "ROUTE",
                               "path": node.args[0].value, "handler": handler,
                               "returned_keys": handler_keys.get(handler, [])})
    return {"module": _module(path), "depends_on": sorted(imports), "public": sorted(public, key=lambda v: (v["line"], v["name"])),
            "routes": routes, "raises": sorted(raises), "rules": rules}


def scan_repository(root: Path, output: Path | None = None) -> dict[str, Any]:
    """Update knowledge.json using per-file hashes and retained parse results."""
    root = root.resolve()
    target = output or root / ".projectmind" / "knowledge.json"
    old: dict[str, Any] = {}
    if target.exists():
        try:
            old = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            old = {}
    if old.get("schema_version", 0) > SCHEMA_VERSION:
        raise ValueError(f"Knowledge index schema {old['schema_version']} is newer than supported schema {SCHEMA_VERSION}; upgrade ProjectMind.")
    old_files = old.get("files", {}) if old.get("schema_version") == SCHEMA_VERSION else {}
    found: dict[str, bytes] = {}
    not_extracted: dict[str, str] = {}
    for path in root.rglob("*"):
        if not path.is_file() or any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        rel = path.relative_to(root).as_posix()
        if path.suffix not in {".py", ".sql", ".js", ".ts", ".tsx", ".jsx"}:
            if rel.startswith("docs/adr/"):
                not_extracted[rel] = "ADR path recorded; decision text is not treated as a fact"
            continue
        try:
            if path.stat().st_size > 2_000_000:
                not_extracted[rel] = "file exceeds the 2 MB extraction limit"
                continue
            found[rel] = path.read_bytes()
        except OSError as exc:
            not_extracted[rel] = f"cannot read file: {type(exc).__name__}"
    records: dict[str, Any] = {}
    for rel, content in sorted(found.items()):
        digest = _hash(content)
        prior = old_files.get(rel, {})
        if prior.get("sha256") == digest:
            records[rel] = prior
            continue
        record: dict[str, Any] = {"sha256": digest, "loc": len(content.splitlines())}
        text = content.decode("utf-8", "replace")
        if rel.endswith(".py"):
            try:
                record.update(_scan_python(rel, text))
            except SyntaxError as exc:
                not_extracted[rel] = f"Python syntax error at line {exc.lineno}"
        elif rel.endswith(".sql"):
            record["tables"] = sorted(set(re.findall(r"(?i)\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"`\[]?([\w.]+)", text)))
        else:
            from .js_adapters import AdapterUnavailable, tree_sitter_facts
            try:
                record.update(tree_sitter_facts(rel, text))
            except AdapterUnavailable as exc:
                not_extracted[rel] = str(exc)
        records[rel] = record
    records = {path: value for path, value in records.items() if path in found}
    graph = {record["module"]: record.get("depends_on", []) for record in records.values() if record.get("module")}
    callers: dict[str, list[str]] = {}
    for source, dependencies in graph.items():
        for dependency in dependencies:
            module = dependency.lstrip(".")
            if module in graph:
                callers.setdefault(module, []).append(source)
    modules = {record["module"]: record for record in records.values() if record.get("module")}
    for module, record in modules.items():
        record["used_by"] = sorted(callers.get(module, []))
    test_imports: dict[str, list[str]] = {}
    for path, record in records.items():
        if path.startswith("tests/") and record.get("module"):
            for dependency in record.get("depends_on", []):
                if dependency in modules:
                    test_imports.setdefault(dependency, []).append(path)
    conventions = _conventions(modules)
    pins_path = root / ".projectmind" / "pins.json"
    try:
        pins = json.loads(pins_path.read_text(encoding="utf-8")) if pins_path.exists() else []
    except (OSError, json.JSONDecodeError):
        pins = []
    knowledge = {"schema_version": SCHEMA_VERSION, "files": records, "modules": modules, "import_graph": graph,
                 "routes": [{"file": p, **route} for p, item in records.items() for route in item.get("routes", [])],
                 "tables": [{"file": p, "name": name} for p, item in records.items() for name in item.get("tables", [])],
                 "tests_by_module": {key: sorted(value) for key, value in sorted(test_imports.items())},
                 "rules": [{"file": p, **rule} for p, item in records.items() for rule in item.get("rules", [])],
                 "adr_paths": sorted(path for path in not_extracted if path.startswith("docs/adr/")),
                 "conventions": conventions, "pins": pins, "not_extracted": not_extracted}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(canonical_json(knowledge), encoding="utf-8")
    return knowledge


def _conventions(modules: dict[str, Any]) -> dict[str, Any]:
    envelopes: dict[str, int] = {}
    errors: dict[str, int] = {}
    for record in modules.values():
        for route in record.get("routes", []):
            keys = tuple(route.get("returned_keys") or [])
            if keys:
                label = ",".join(keys)
                envelopes[label] = envelopes.get(label, 0) + 1
        for error in record.get("raises", []):
            errors[error] = errors.get(error, 0) + 1
    def dominant(counts: dict[str, int]) -> dict[str, Any] | None:
        if not counts:
            return None
        value, count = min(counts.items(), key=lambda item: (-item[1], item[0]))
        total = sum(counts.values())
        if count < 3 or count / total < .6:
            return None
        return {"value": value, "count": count, "total": total, "share": count / total}
    return {"response_envelopes": dict(sorted(envelopes.items())), "error_styles": dict(sorted(errors.items())),
            "dominant_response_envelope": dominant(envelopes), "dominant_error_style": dominant(errors)}


def analyze_impact(knowledge: dict[str, Any], changed_files: list[str]) -> dict[str, Any]:
    graph = knowledge.get("import_graph", {})
    modules = knowledge.get("modules", {})
    reverse: dict[str, set[str]] = {}
    for source, dependencies in graph.items():
        for dependency in dependencies:
            dependency = dependency.lstrip(".")
            if dependency in graph:
                reverse.setdefault(dependency, set()).add(source)
    roots = {_module(path) for path in changed_files if path.endswith(".py")}
    impacted = set(roots)
    pending = list(roots)
    while pending:
        current = pending.pop()
        for caller in reverse.get(current, set()):
            if caller not in impacted:
                impacted.add(caller)
                pending.append(caller)
    routes = [route for route in knowledge.get("routes", []) if _module(route["file"]) in impacted]
    tables = [table for table in knowledge.get("tables", []) if any(_module(table["file"]) in impacted or table["file"] == path for path in changed_files)]
    tests = sorted({test for module in impacted for test in knowledge.get("tests_by_module", {}).get(module, [])})
    return {"changed_files": sorted(changed_files), "modules": sorted(impacted), "routes": routes, "tables": tables, "tests": tests,
            "plan": {"database": bool(tables), "backend": bool(impacted), "api": bool(routes), "frontend": False,
                     "tests": tests, "required_evidence": ["one discriminating check per criterion", "edge and error checks where specified", "regressions for preserved behavior"]}}


class _Normalize(ast.NodeTransformer):
    def __init__(self):
        self.names: dict[str, str] = {}

    def visit_Name(self, node):
        if node.id not in self.names:
            self.names[node.id] = f"v{len(self.names)}"
        node.id = self.names[node.id]
        return node

    def visit_arg(self, node):
        if node.arg not in self.names:
            self.names[node.arg] = f"v{len(self.names)}"
        node.arg = self.names[node.arg]
        return node

    def visit_Constant(self, node):
        if isinstance(node.value, bool):
            node.value = "<bool>"
        elif isinstance(node.value, (int, float)):
            node.value = "<number>"
        elif isinstance(node.value, str):
            node.value = "<string>"
        elif node.value is None:
            node.value = "<none>"
        return node


def duplicate_functions(root: Path, changed_files: list[str], limit: int = 2000) -> dict[str, Any]:
    """Compare normalized changed functions with Python functions at head."""
    root = root.resolve()
    all_functions = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if any(part in SKIP_DIRS for part in Path(rel).parts):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        except (OSError, SyntaxError, UnicodeError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            body = list(node.body)
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
                body = body[1:]
            if len(body) < 6:
                continue
            clone = ast.Module(body=body, type_ignores=[])
            clone = _Normalize().visit(clone)
            ast.fix_missing_locations(clone)
            normalized = ast.dump(clone, include_attributes=False)
            all_functions.append({"file": rel, "name": node.name, "line": node.lineno, "normalized": normalized,
                                  "hash": hashlib.sha256(normalized.encode()).hexdigest(), "changed": rel in changed_files})
            if len(all_functions) > limit:
                return {"findings": [], "function_count": len(all_functions), "capped": True, "limit": limit}
    findings = []
    for index, current in enumerate(all_functions):
        if not current["changed"]:
            continue
        for other in all_functions[:index] + all_functions[index + 1:]:
            if (current["file"], current["name"], current["line"]) >= (other["file"], other["name"], other["line"]):
                continue
            similarity = 1.0 if current["hash"] == other["hash"] else difflib.SequenceMatcher(None, current["normalized"], other["normalized"]).ratio()
            if similarity >= .85:
                findings.append({"kind": "duplicate_code", "severity": "medium", "file": current["file"], "function": current["name"],
                                 "line": current["line"], "duplicate_of": {"file": other["file"], "function": other["name"], "line": other["line"]},
                                 "similarity": round(similarity, 3)})
    return {"findings": findings, "function_count": len(all_functions), "capped": False, "limit": limit}


def convention_drift(knowledge: dict[str, Any], changed_files: list[str]) -> list[dict[str, Any]]:
    """Compare changed API/error facts to the repository's dominant profile."""
    counts = knowledge.get("conventions", {})
    pins = knowledge.get("pins", [])
    pinned = {str(item.get("key", "")): (",".join(str(value) for value in item["value"]) if isinstance(item.get("value"), list) else str(item.get("value", "")))
              for item in pins if isinstance(item, dict)}
    dominant_envelope = pinned.get("response_envelope_keys") or pinned.get("response_envelope")
    if dominant_envelope and "," in dominant_envelope:
        dominant_envelope = ",".join(sorted(value.strip() for value in dominant_envelope.split(",") if value.strip()))
    dominant_error = pinned.get("error_classes") or pinned.get("error_style")
    envelope_profile = counts.get("dominant_response_envelope")
    error_profile = counts.get("dominant_error_style")
    if not dominant_envelope and envelope_profile:
        dominant_envelope = envelope_profile["value"]
    if not dominant_error and error_profile:
        dominant_error = error_profile["value"]
    flags = []
    for path in changed_files:
        record = knowledge.get("files", {}).get(path, {})
        for route in record.get("routes", []):
            keys = ",".join(route.get("returned_keys") or [])
            if dominant_envelope and keys and keys != dominant_envelope:
                flags.append({"kind": "response_format_drift", "severity": "medium", "file": path,
                              "route": route.get("path"), "observed": keys, "dominant": dominant_envelope,
                              "pinned": bool(pinned.get("response_envelope_keys") or pinned.get("response_envelope")),
                              "profile": envelope_profile})
        for error in record.get("raises", []):
            if dominant_error and error != dominant_error:
                flags.append({"kind": "error_style_drift", "severity": "low", "file": path,
                              "observed": error, "dominant": dominant_error,
                              "pinned": bool(pinned.get("error_classes") or pinned.get("error_style")), "profile": error_profile})
    return flags

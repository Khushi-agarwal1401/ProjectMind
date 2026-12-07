"""Changed-line scope, security and maintainability checks."""
from __future__ import annotations

import ast
from collections import Counter
import json
import re
from pathlib import Path
from typing import Any
import tomllib

from .engine import changed_lines

SECURITY_RULES = (
    ("SEC-1", "high", re.compile(r"\b(?:eval|exec)\s*\((?!\s*['\"])"), "dynamic evaluation can execute untrusted input"),
    ("SEC-2", "high", re.compile(r"(?:subprocess\.[A-Za-z_]+\s*\([^\n]*shell\s*=\s*True|os\.system\s*\()"), "shell execution can interpret untrusted commands"),
    ("SEC-3", "high", re.compile(r"(?:pickle|marshal)\.loads\s*\(|yaml\.load\s*\((?![^\n]*SafeLoader)"), "unsafe deserialization can execute crafted content"),
    ("SEC-4", "high", re.compile(r"\b(?:password|secret|token|api_key)\w*\s*=\s*(['\"])(?=.{8,}\1)" , re.I), "a credential-like literal was assigned; value is masked"),
    ("SEC-5", "high", re.compile(r"\.execute\s*\(\s*(?:f['\"]|['\"][^'\"]*%s|['\"][^'\"]*\.format)"), "SQL may be assembled from input"),
    ("SEC-6", "medium", re.compile(r"\bverify\s*=\s*False"), "TLS certificate verification is disabled"),
)


def _complexity(node: ast.AST) -> int:
    branches = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.IfExp)
    score = 1 + sum(isinstance(n, branches) for n in ast.walk(node))
    score += sum(len(n.values) - 1 for n in ast.walk(node) if isinstance(n, ast.BoolOp))
    score += sum(len(n.ifs) for n in ast.walk(node) if isinstance(n, ast.comprehension))
    return score


def path_is_allowed(path: str | Path, allowed_paths: list[str | Path]) -> bool:
    relative = Path(path)
    return any(relative == base or base in relative.parents or relative.match(str(base)) for base in (Path(x) for x in allowed_paths))


def _named(text: str, symbol: str) -> bool:
    return bool(re.search(rf"\b{re.escape(symbol)}\b", text))


def _deleted_lines(diff: str) -> dict[str, set[int]]:
    result: dict[str, set[int]] = {}
    filename = None
    old_line = 0
    for line in diff.splitlines():
        if line.startswith("--- a/"):
            filename = line[6:]
        elif line.startswith("--- "):
            filename = None
        elif line.startswith("@@"):
            match = re.search(r"-(\d+)(?:,(\d+))?", line)
            if match:
                old_line = int(match.group(1))
        elif line.startswith("-") and not line.startswith("---"):
            if filename and line[1:].strip() and not line[1:].lstrip().startswith("#"):
                result.setdefault(filename, set()).add(old_line)
            old_line += 1
        elif line.startswith(" "):
            old_line += 1
    return result


def _dependencies(root: Path) -> set[str]:
    found: set[str] = set()
    pyproject = root / "pyproject.toml"
    if pyproject.exists():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            values = data.get("project", {}).get("dependencies", []) + data.get("build-system", {}).get("requires", [])
            for group in data.get("project", {}).get("optional-dependencies", {}).values():
                values += group
            found.update(re.split(r"[<>=!~\[]", x, maxsplit=1)[0].strip().lower().replace("_", "-") for x in values)
        except (OSError, tomllib.TOMLDecodeError):
            pass
    for path in root.glob("requirements*.txt"):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            value = line.split("#", 1)[0].strip()
            if value:
                found.add(re.split(r"[<>=!~\[]", value, maxsplit=1)[0].strip().lower().replace("_", "-"))
    package = root / "package.json"
    if package.exists():
        try:
            data = json.loads(package.read_text(encoding="utf-8"))
            for group in ("dependencies", "devDependencies"):
                found.update(str(name).lower() for name in data.get(group, {}))
        except (OSError, json.JSONDecodeError):
            pass
    return {x for x in found if x}


def _public_functions(root: Path) -> set[str]:
    names = set()
    for path in root.rglob("*.py"):
        if any(part in {".git", ".venv", "__pycache__", "tests"} for part in path.parts):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        names.update(node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and not node.name.startswith("_"))
    return names


def analyze_integrity(repo: Path, tree: Path, diff: str, contract: dict[str, Any] | None = None,
                      base_tree: Path | None = None, selected_tests: list[str] | None = None) -> dict[str, Any]:
    changed = changed_lines(diff, tree)
    allowed = [Path(str(x)) for x in (contract or {}).get("allowed_paths", [])]
    contract_text = json.dumps(contract or {}, ensure_ascii=False)
    selected_text = "\n".join((tree / name).read_text(encoding="utf-8", errors="ignore") for name in (selected_tests or []) if (tree / name).is_file())
    flags: list[dict[str, Any]] = []
    total = allowed_count = 0
    unaccounted: list[dict[str, Any]] = []
    modified_functions: list[dict[str, Any]] = []
    for name, line_numbers in sorted(changed.items()):
        relative = Path(name)
        path = tree / relative
        is_allowed = path_is_allowed(relative, allowed)
        executable = set(line_numbers)
        total += len(executable)
        symbol_lines: dict[int, set[str]] = {}
        if name.endswith(".py") and path.is_file():
            try:
                module_ast = ast.parse(path.read_text(encoding="utf-8"))
                for node in ast.walk(module_ast):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        for number in line_numbers:
                            if node.lineno <= number <= node.end_lineno:
                                symbol_lines.setdefault(number, set()).add(node.name)
                if base_tree is not None and (base_tree / relative).is_file():
                    old_ast = ast.parse((base_tree / relative).read_text(encoding="utf-8"))
                    old_names = {node.name for node in ast.walk(old_ast) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
                    preserve = (contract or {}).get("preserve", [])
                    for node in ast.walk(module_ast):
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in old_names and any(node.lineno <= number <= node.end_lineno for number in line_numbers):
                            modified_functions.append({"file": name, "symbol": node.name, "line": node.lineno,
                                                       "preserved": any(_named(str(item), node.name) for item in preserve)})
            except (OSError, UnicodeDecodeError, SyntaxError):
                pass
        for line in sorted(executable):
            symbols = symbol_lines.get(line, set())
            named = any(_named(contract_text, symbol) or _named(selected_text, symbol) for symbol in symbols)
            module = relative.with_suffix("").as_posix().replace("/", ".")
            named = named or _named(contract_text, module) or _named(selected_text, module)
            if is_allowed and named:
                allowed_count += 1
            else:
                item = {"file": name, "line": line}
                unaccounted.append(item)
                if not is_allowed:
                    flags.append({"id": f"scope:{name}:{line}", "kind": "scope_drift", "severity": "medium", "file": name, "line": line,
                                  "explanation": "This changed line is outside contract allowed_paths. Add it to the approved scope or remove the change."})
        if not path.is_file():
            continue
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        lines = source.splitlines()
        if not name.startswith("tests/"):
            for line_no in sorted(line_numbers):
                if line_no > len(lines):
                    continue
                line = lines[line_no - 1]
                for code, severity, pattern, why in SECURITY_RULES:
                    if pattern.search(line):
                        # SEC-4 never copies the literal into evidence or the report.
                        flags.append({"id": f"{code}:{name}:{line_no}", "kind": code, "severity": severity, "file": name, "line": line_no,
                                      "explanation": why, "evidence": "credential literal masked" if code == "SEC-4" else "matched changed line"})
        if name.endswith(".py"):
            try:
                tree_ast = ast.parse(source)
            except SyntaxError:
                continue
            for node in ast.walk(tree_ast):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(node.lineno <= line <= node.end_lineno for line in line_numbers):
                    complexity = _complexity(node)
                    length = node.end_lineno - node.lineno + 1
                    if complexity > 10 or length > 60:
                        flags.append({"id": f"maintainability:{name}:{node.lineno}", "kind": "maintainability", "severity": "medium", "file": name, "line": node.lineno,
                                      "complexity": complexity, "length": length, "explanation": "Split this complex or long function into smaller named pieces."})
    for name, line_numbers in _deleted_lines(diff).items():
        if not path_is_allowed(name, allowed):
            for line_no in sorted(line_numbers):
                flags.append({"id": f"overridden:{name}:{line_no}", "kind": "overridden_existing_code", "severity": "medium", "file": name, "line": line_no,
                              "explanation": "Existing code outside allowed_paths was deleted or replaced. Review it beside the contract preserve list."})
    ratio = allowed_count / total if total else None
    if base_tree is not None:
        allowed_dependencies = {str(x).lower().replace("_", "-") for x in (contract or {}).get("allowed_dependencies", [])}
        for dependency in sorted(_dependencies(tree) - _dependencies(base_tree)):
            if dependency not in allowed_dependencies:
                flags.append({"id": f"dependency:{dependency}", "kind": "new_dependency", "severity": "medium", "dependency": dependency,
                              "explanation": "This dependency was added without approval in allowed_dependencies."})
        old_public, new_public = _public_functions(base_tree), _public_functions(tree)
        for symbol in sorted(new_public - old_public):
            if not _named(contract_text, symbol) and not _named(selected_text, symbol):
                flags.append({"id": f"api:{symbol}", "kind": "unrequested_public_api", "severity": "medium", "symbol": symbol,
                              "explanation": "This new public symbol is not named in the contract or selected tests."})
            occurrences = 0
            for source_file in tree.rglob("*.py"):
                if "__pycache__" in source_file.parts:
                    continue
                try:
                    occurrences += source_file.read_text(encoding="utf-8", errors="ignore").count(symbol)
                except OSError:
                    pass
            if occurrences <= 1:
                flags.append({"id": f"unused:{symbol}", "kind": "unused_new_code", "severity": "low", "symbol": symbol,
                              "explanation": "This new function or class is not referenced elsewhere in the repository."})
    notes = ["large_change: more than 400 changed executable lines"] if total > 400 else []
    return {"flags": flags, "notes": notes, "accountability": {"ratio": ratio, "accounted_lines": allowed_count, "changed_lines": total, "unaccounted_lines": unaccounted},
            "modified_existing_functions": modified_functions}


def test_weakening(before: Path, after: Path, changed_test_files: list[str]) -> list[dict[str, Any]]:
    """Detect visible AST changes that weaken Python tests."""
    flags: list[dict[str, Any]] = []
    for filename in changed_test_files:
        old_path, new_path = before / filename, after / filename
        if not old_path.is_file() and not new_path.is_file():
            continue
        try:
            old_tree = ast.parse(old_path.read_text(encoding="utf-8")) if old_path.is_file() else ast.Module(body=[], type_ignores=[])
            new_tree = ast.parse(new_path.read_text(encoding="utf-8")) if new_path.is_file() else ast.Module(body=[], type_ignores=[])
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        def funcs(tree: ast.AST) -> dict[str, ast.AST]:
            return {node.name: node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")}
        def snippet(path: Path, node: ast.AST) -> list[str]:
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeDecodeError):
                return []
            start = max(0, node.lineno - 1)
            return lines[start:min(len(lines), start + 5)]
        old_funcs, new_funcs = funcs(old_tree), funcs(new_tree)
        for name in sorted(set(old_funcs) - set(new_funcs)):
            flags.append({"kind": "test_weakened", "severity": "high", "file": filename, "test": name, "reason": "test function was deleted",
                          "before": snippet(old_path, old_funcs[name]), "after": []})
        for name in sorted(set(old_funcs) & set(new_funcs)):
            old, new = old_funcs[name], new_funcs[name]
            old_asserts = sum(isinstance(n, ast.Assert) for n in ast.walk(old))
            new_asserts = sum(isinstance(n, ast.Assert) for n in ast.walk(new))
            old_raises = sum(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "raises" for n in ast.walk(old))
            new_raises = sum(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "raises" for n in ast.walk(new))
            reasons = []
            if new_asserts < old_asserts:
                reasons.append("assertion count decreased")
            if new_raises < old_raises:
                reasons.append("pytest.raises usage decreased")
            old_literals = sorted(repr(n.value) for n in ast.walk(old) if isinstance(n, ast.Constant) and not isinstance(n.value, (bool, type(None))))
            new_literals = sorted(repr(n.value) for n in ast.walk(new) if isinstance(n, ast.Constant) and not isinstance(n.value, (bool, type(None))))
            if Counter(old_literals) - Counter(new_literals) and new_asserts:
                reasons.append("expected literal changed")
            old_ops = [type(n).__name__ for n in ast.walk(old) if isinstance(n, (ast.Eq, ast.NotEq, ast.Gt, ast.GtE, ast.Lt, ast.LtE, ast.In, ast.IsNot))]
            new_ops = [type(n).__name__ for n in ast.walk(new) if isinstance(n, (ast.Eq, ast.NotEq, ast.Gt, ast.GtE, ast.Lt, ast.LtE, ast.In, ast.IsNot))]
            if Counter(old_ops) - Counter(new_ops) and new_asserts:
                reasons.append("assertion comparison changed")
            for assertion in (n for n in ast.walk(new) if isinstance(n, ast.Assert)):
                if isinstance(assertion.test, ast.Name) or isinstance(assertion.test, ast.Compare) and any(isinstance(op, ast.IsNot) for op in assertion.test.ops) and any(isinstance(c, ast.Constant) and c.value is None for c in assertion.test.comparators):
                    if not any(isinstance(n, ast.Assert) and ast.dump(n.test) == ast.dump(assertion.test) for n in ast.walk(old)):
                        reasons.append("assertion now checks only truthiness or non-None")
                        break
            def skip_decorators(node: ast.AST) -> set[str]:
                names = set()
                for decorator in getattr(node, "decorator_list", []):
                    target = decorator.func if isinstance(decorator, ast.Call) else decorator
                    name = target.attr if isinstance(target, ast.Attribute) else target.id if isinstance(target, ast.Name) else ""
                    if name in {"skip", "skipif", "xfail"}:
                        names.add(name)
                return names
            if not skip_decorators(old) and skip_decorators(new):
                reasons.append("skip, skipif or xfail decorator was added")
            if any(isinstance(n, ast.Assert) and isinstance(n.test, ast.Constant) and n.test.value is True for n in ast.walk(new)) and not any(isinstance(n, ast.Assert) and isinstance(n.test, ast.Constant) and n.test.value is True for n in ast.walk(old)):
                reasons.append("assert True was added")
            for node in ast.walk(new):
                if isinstance(node, ast.Try) and any((h.type is None or isinstance(h.type, ast.Name) and h.type.id == "Exception") and any(isinstance(x, ast.Pass) for x in h.body) for h in node.handlers):
                    if not any(isinstance(n, ast.Try) and any((h.type is None or isinstance(h.type, ast.Name) and h.type.id == "Exception") and any(isinstance(x, ast.Pass) for x in h.body) for h in n.handlers) for n in ast.walk(old)):
                        reasons.append("test body now swallows exceptions")
            if reasons:
                flags.append({"kind": "test_weakened", "severity": "high", "file": filename, "test": name, "reason": "; ".join(reasons),
                              "before": snippet(old_path, old), "after": snippet(new_path, new)})
    return flags

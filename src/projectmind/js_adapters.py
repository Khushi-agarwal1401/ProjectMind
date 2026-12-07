"""Optional JavaScript and TypeScript static, V8 coverage, and Stryker adapters."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path


class AdapterUnavailable(RuntimeError):
    pass


def tree_sitter_facts(path: str, source: str) -> dict:
    """Extract basic imports and exported declarations when grammar packages exist."""
    suffix = Path(path).suffix.lower()
    try:
        from tree_sitter import Language, Parser
        if suffix in {".ts", ".tsx"}:
            import tree_sitter_typescript as grammar
            capsule = grammar.language_tsx() if suffix == ".tsx" else grammar.language_typescript()
        else:
            import tree_sitter_javascript as grammar
            capsule = grammar.language()
    except ImportError as exc:
        package = "tree-sitter-typescript" if suffix in {".ts", ".tsx"} else "tree-sitter-javascript"
        raise AdapterUnavailable(f"optional tree-sitter grammar unavailable; install {package}") from exc
    try:
        language = Language(capsule)
        try:
            parser = Parser(language)
        except TypeError:
            parser = Parser()
            parser.language = language
        tree = parser.parse(source.encode("utf-8"))
    except Exception as exc:
        raise AdapterUnavailable(f"tree-sitter parser setup failed: {type(exc).__name__}") from exc
    if tree.root_node.has_error:
        raise AdapterUnavailable("tree-sitter found syntax errors; facts were not extracted")
    imports, public = set(), []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        text = source.encode("utf-8")[node.start_byte:node.end_byte].decode("utf-8", "replace")
        if node.type in {"import_statement", "import_declaration"}:
            match = re.search(r"from\s*['\"]([^'\"]+)['\"]|import\s*['\"]([^'\"]+)['\"]", text)
            if match:
                imports.add(match.group(1) or match.group(2))
        if node.type in {"export_statement", "export_declaration"}:
            declaration = next((child for child in node.named_children if "declaration" in child.type), None)
            if declaration:
                name = next((child.text.decode("utf-8", "replace") for child in declaration.named_children if child.type in {"identifier", "type_identifier"}), None)
                if name:
                    public.append({"name": name, "kind": declaration.type, "line": declaration.start_point.row + 1})
        stack.extend(reversed(node.named_children))
    routes = []
    for match in re.finditer(r"\.(get|post|put|patch|delete|route)\s*\(\s*['\"]([^'\"]+)['\"]", source):
        routes.append({"method": match.group(1).upper(), "path": match.group(2), "line": source.count("\n", 0, match.start()) + 1})
    rules = [{"line": i, "text": match.group(1).strip()} for i, line in enumerate(source.splitlines(), 1)
             if (match := re.match(r"\s*//\s*RULE:\s*(.*)", line))]
    module = path.rsplit(".", 1)[0].replace("/", ".")
    return {"module": module, "depends_on": sorted(imports), "public": sorted(public, key=lambda item: (item["line"], item["name"])),
            "routes": routes, "raises": [], "rules": rules, "parser": "tree-sitter"}


def run_stryker(root: Path, changed_files: list[str], timeout: int = 120) -> dict:
    sources = sorted(path for path in changed_files if Path(path).suffix.lower() in {".js", ".jsx", ".ts", ".tsx"})
    if not sources:
        return {"status": "not_applicable", "reason": None, "score": None}
    executable = shutil.which("stryker")
    if not executable:
        return {"status": "skipped", "reason": "Stryker CLI is not installed", "score": None}
    if any(Path(path).is_absolute() or ".." in Path(path).parts for path in sources):
        return {"status": "skipped", "reason": "changed JavaScript paths failed safety validation", "score": None}
    with tempfile.TemporaryDirectory(prefix="projectmind-stryker-") as temp:
        snapshot = Path(temp) / "project"
        import shutil as filesystem
        filesystem.copytree(root, snapshot, ignore=filesystem.ignore_patterns(".git", ".projectmind", "node_modules", "__pycache__"))
        argv = [executable, "run", "--mutate", ",".join(sources), "--reporters", "json"]
        try:
            # Mutation testing only needs executable discovery and its normal locale;
            # do not pass CI credentials or unrelated application secrets to npm.
            clean_env = {"PATH": os.environ.get("PATH", ""), "HOME": str(Path.home()),
                         "CI": "1", "PYTHONDONTWRITEBYTECODE": "1"}
            result = subprocess.run(argv, cwd=snapshot, env=clean_env, capture_output=True,
                                    text=True, timeout=max(1, timeout), check=False)
        except subprocess.TimeoutExpired:
            return {"status": "incomplete", "reason": f"Stryker timed out after {timeout}s", "score": None}
        report_path = snapshot / "reports" / "mutation" / "mutation.json"
        if not report_path.is_file():
            detail = (result.stderr or result.stdout)[-1000:].strip()
            return {"status": "incomplete", "reason": f"Stryker did not produce its JSON report (exit {result.returncode}): {detail}", "score": None}
        try:
            payload = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"status": "incomplete", "reason": "Stryker JSON report could not be parsed", "score": None}
        score = payload.get("mutationScore")
        return {"status": "complete" if result.returncode == 0 and isinstance(score, (int, float)) else "incomplete",
                "reason": None if isinstance(score, (int, float)) else "Stryker report has no mutationScore", "score": score}

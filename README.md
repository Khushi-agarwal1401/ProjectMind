# ProjectMind

ProjectMind measures evidence for a code change. It checks whether selected tests distinguish the new code from its base, reach changed lines, and detect deterministic injected faults. An agent's completion statement is not evidence.

## Install

```sh
python -m pip install .
```

For the local REST API, install the optional web extra with `python -m pip install '.[web]'`.

## Three-command quickstart

```sh
projectmind init
projectmind contract new --id CHG-001 --title "Describe the change"
projectmind contract check
```

Edit `.projectmind/contract.toml` between commands two and three. Add a reason, allowed paths, preserve targets, criteria, and edge or error cases. Approve a complete contract with `projectmind contract approve`; then use `projectmind checks generate`, inspect with `projectmind checks show`, and lock with `projectmind checks lock`.

## Contract format

Contracts are TOML. Criteria can name an existing pytest test with a `covers: AC-1` tag, or define executable steps:

```toml
schema_version = 1
id = "CHG-001"
why = "The command must report its result."
allowed_paths = ["src"]
preserve = ["existing command behavior"]
out_of_scope = ["network access"]
open_questions = []

[[criteria]]
id = "AC-1"
text = "The command prints seven."
steps = ["run python -c 'print(7)'", "expect_stdout_contains 7"]
```

## Grades and gate

`High`, `Medium`, `Low`, `Broken`, and `Unverified` summarize measured test, changed-line coverage, mutation, and regression evidence. `PASS` requires strong evidence and a complete, proven contract. `REVIEW` means evidence is incomplete or a finding needs attention. `BLOCK` means a failure, high-severity finding, or integrity problem was measured. Thresholds are initial, uncalibrated values; skipped checks never count as a pass.

## Free-only policy

No telemetry or network activity occurs by default. Verdicts make no LLM calls. There is no paid API integration. A free-only provider guard is implemented, but LLM adapters are not; deterministic offline behavior is the default. Public GitHub issue import is an explicit network action.

## Limits

This tool is not a sandbox: repository tests and commands can run arbitrary code as the current user. Browser checks report a skip when Playwright or Chromium is unavailable. JavaScript and TypeScript parsing, MCP, agent loops, CI integrations, the full web interface and team authentication are incomplete. `audit-sheet` is DESIGNED ONLY until `openpyxl` can be installed. Security, scope, duplicate-code, and convention checks are heuristics. A clean report does not prove behavior omitted from the contract.

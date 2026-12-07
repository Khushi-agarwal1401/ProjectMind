# ProjectMind

ProjectMind checks whether a software change has evidence behind it. An agent's claim that work is done is not evidence. A human writes and approves a change contract; deterministic checks compare the old and new behavior, measure changed-line coverage, and inject small faults to see whether tests detect them.

## Install

```sh
python -m pip install .
```

Optional features: `python -m pip install '.[web]'` starts the local workspace UI/API; `python -m pip install '.[spreadsheet]'` enables Excel auditing; `python -m pip install '.[mcp]'` enables the read-only MCP server. Python 3.11 or newer is required. `projectmind doctor` lists missing tools and install commands.

### Coding-agent skill

Install the ProjectMind skill with the [Skills CLI](https://github.com/vercel-labs/skills):

```sh
npx skills add Khushi-agarwal1401/ProjectMind --skill projectmind
```

## Three-command quickstart

```sh
projectmind init
projectmind quickstart
projectmind contract check
```

Quickstart reads the last commit's changed paths, creates an unapproved draft contract, then runs verification with app startup, browser replay, and mutation testing disabled. It asks before executing repository tests the first time. Add observable criteria and preserve requirements before approval; no generated draft is a merge decision.

## Contract format

Contracts are TOML under `.projectmind/contract.toml`. They record why a change matters, allowed paths, behaviors, preserved behavior, and unresolved questions. A criterion can link to a test using a `covers: AC-1` tag, or use executable steps. Review and approve the contract before locking checks.

```toml
schema_version = 1
id = "CHG-001"
why = "The command must report its result."
allowed_paths = ["src"]
preserve = ["existing command behavior"]
open_questions = []

[[criteria]]
id = "AC-1"
text = "The command prints seven."
steps = ["run python -c 'print(7)'", "expect_stdout_contains 7"]
```

## Grades and gate

`High` means tests distinguished old from new code, reached changed lines, and detected injected faults. `Medium` means useful evidence is incomplete. `Low` means checks are weak. `Broken` means a check or regression failed. `Unverified` means required evidence was unavailable. The gate is `PASS`, `REVIEW`, or `BLOCK`; skipped, flaky, incomplete, or timed-out checks never count as a pass. Thresholds are initial and uncalibrated. Use `projectmind explain ID` for the catalog explanation and `projectmind calibrate` to inspect stored measurements without changing thresholds.

The local REST API is at `/api/v1` and the accessible workspace screens are at `/screens/*` after `projectmind serve`. The UI covers project connection, contract and behavior review, checks, setup, reports, evidence, history, ledger, settings, team roles, and CI setup. Verification runs and some integration settings still hand off to the CLI. Team mode uses local scrypt accounts and CSRF-checked session cookies: `projectmind serve --team-mode`; configure `PROJECTMIND_SESSION_SECRET` and place it behind trusted HTTPS before enabling team access.

## Free-only policy

No telemetry or network calls happen by default. Verdicts never call an LLM. Optional generation supports local Ollama only; remote Gemini and OpenAI-compatible providers are not connected because ProjectMind cannot guarantee they will remain free. Code sharing is off unless explicitly enabled. Local Ollama requests stay on loopback.

## Limits

ProjectMind is not a sandbox: tests and app commands from the audited repository can execute as the current user. Mutation survivors may be equivalent mutants; coverage is line-level and best effort for JavaScript and TypeScript; checks are heuristic; grade and gate thresholds are uncalibrated; convention and duplicate detection are approximate. Browser checks need Playwright and Chromium. Spreadsheet checks are heuristic, need `openpyxl`, and do not calculate formulas. It cannot prove behavior omitted from the contract, distributed-system or production-only behavior, scalability, deep security, business correctness beyond encoded checks, agent sycophancy, or student learning. OAuth integrations and container isolation are not built. There is no telemetry; debug and feedback bundles omit source code.

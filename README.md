# ProjectMind

ProjectMind checks whether a software change has evidence behind it. Coding agents can report “done” while a feature is incomplete, tests prove nothing, or tests are weakened to pass. ProjectMind asks a human to define the expected behavior in a change contract, then checks the diff and running code independently of the implementing agent.

## Install

ProjectMind needs Python 3.11 or newer. Once the package is published, install it with pipx:

```sh
pipx install projectmind
projectmind --version
projectmind doctor
```

On macOS, Homebrew Python may block global `pip install` under PEP 668; use pipx or Homebrew. Never bypass that protection. The Homebrew tap command is `brew tap YOURUSER/tap` followed by `brew install YOURUSER/tap/projectmind`; plain `brew install projectmind` requires Homebrew core and is not provided here. The tap repository is named `homebrew-tap`.

The standalone `projectmind.pyz` runs with `python3 projectmind.pyz COMMAND`. Installer scripts are attached to each GitHub release: run `sh install.sh` on macOS/Linux or `powershell -ExecutionPolicy Bypass -File .\install.ps1` on Windows. Both use pipx when available; see [the installation guide](docs/install.md) for upgrades, removal, PATH setup, and limitations. PyPI and the Homebrew tap have not been published by this repository workflow yet.

Optional extras: `projectmind[web]`, `[browser]`, `[sheets]`, `[js]`, and `[mcp]`; use `[all]` for all optional Python packages. Add one to pipx with `pipx inject projectmind 'projectmind[web]'` or install it in the active virtual environment with `python -m pip install 'projectmind[web]'`. `projectmind doctor` lists missing extras and exact install commands.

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

Quickstart reads the latest commit's changed paths, creates an unapproved draft contract, and runs verification with app startup, browser replay, and mutation testing disabled. On first verification, ProjectMind explains that it runs repository tests and modified code, asks for trust, and stores the choice in `.projectmind/trusted`. Use `--yes` in CI to acknowledge code execution, or `--no-run-app` to skip app startup in a regular verification run. ProjectMind is not a sandbox; only run it on repositories you trust.

## The contract and evidence

Contracts live in `.projectmind/contract.toml`. They capture the reason for a change, allowed paths, observable criteria, behavior to preserve, and open questions. Review the generated draft, add edge cases and executable steps or `covers: AC-1` test links, then approve it before locking checks.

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

The verification engine checks whether tests fail on the old code, reach changed lines, and detect injected faults. It also checks preserved behavior, test weakening, scope, dependencies, security patterns, and duplication. Codebase scans, impact reports, review queues, agent claim comparisons, and local evidence reports help direct human review. T1–T10 cover the engine and integrity checks; contracts and behavior replay; codebase intelligence and reports; agent, CI, and MCP interfaces; adversarial and JavaScript/TypeScript adapters; a local web application; and spreadsheet and readiness utilities.

## Grades and gate

`High` means checks distinguished old from new code, reached changed lines, and detected injected faults. `Medium` means useful evidence is incomplete. `Low` means checks are weak. `Broken` means a check or regression failed. `Unverified` means required evidence was unavailable. The gate is `PASS`, `REVIEW`, or `BLOCK`; skipped, flaky, incomplete, or timed-out checks never count as a pass. Each finding includes an explanation and next step. Use `projectmind explain ID` for the catalog entry, and `projectmind calibrate` to inspect stored measurements; calibration does not change thresholds. Thresholds are initial and uncalibrated.

## Local app and integrations

Install the web extra and run `projectmind serve` to use the local REST API at `/api/v1` and workspace screens at `/screens/*`. The screens cover projects, contracts, behavior review, checks, setup, reports, evidence, history, ledger, settings, team roles, and CI setup. Some verification and integration settings hand off to the CLI. Team mode uses local scrypt accounts and CSRF-checked session cookies: run `projectmind serve --team-mode`, set `PROJECTMIND_SESSION_SECRET`, and put it behind trusted HTTPS before enabling team access. The MCP server exposes read-only tools. GitHub Action support is in `action/action.yml`.

No telemetry or network calls happen by default, and verdicts never call an LLM. Optional text generation uses local Ollama only. Gemini and OpenAI-compatible providers are not connected because ProjectMind cannot guarantee they remain free. Code sharing is off unless explicitly enabled. Feedback and debug bundles are opt-in and source-free; inspect their preview before sharing them.

## Limits

Mutation survivors can be equivalent mutants. Coverage is line-level and best effort for JavaScript and TypeScript. Checks are heuristic; grade and gate thresholds are uncalibrated; convention and duplicate detection are approximate. Browser checks require Playwright and Chromium. Spreadsheet checks are heuristic, need `openpyxl`, and do not calculate formulas. Missing optional tools cause checks to be skipped or reported unavailable, never treated as passing evidence.

ProjectMind cannot prove behavior omitted from the contract or judge business logic beyond the contract and encoded checks. It does not detect production-only or distributed-system failures such as races, memory leaks, database locking, event ordering, network failures, or performance degradation. It does not analyze scalability, perform deep security auditing, measure agent sycophancy (it can only flag symptoms such as scope drift), or help students learn. OAuth integrations and container isolation are not built. Repository tests, app commands, and modified code execute as the current user.

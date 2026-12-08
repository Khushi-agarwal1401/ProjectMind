# ProjectMind

ProjectMind checks whether a software change has evidence behind it. Coding agents can report “done” while a feature is incomplete, tests prove nothing, or tests are weakened to pass. ProjectMind asks a human to define the expected behavior in a change contract, then checks the diff and running code independently of the implementing agent.

## Install

ProjectMind requires Python 3.11 or newer. The PyPI distribution is named `projectmind-cli`; the command it installs is `projectmind`. The commands below are **NOT TESTED HERE**: ProjectMind is not published to PyPI yet. They are the intended commands after publication.

```sh
pipx install projectmind-cli
projectmind --version
projectmind doctor
```

Upgrade and uninstall with `pipx upgrade projectmind-cli` and `pipx uninstall projectmind-cli`.

For an isolated virtual environment (also **NOT TESTED HERE** against a published package):

```sh
python3 -m venv .venv
# macOS/Linux: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install projectmind-cli
projectmind --version
python -m pip install --upgrade projectmind-cli  # upgrade
python -m pip uninstall projectmind-cli         # uninstall
```

On macOS, Homebrew Python may report `externally-managed-environment` for global pip installs. Use pipx or a virtual environment; never bypass PEP 668. PyPI, Homebrew tap, and release installer downloads are not available yet. The standalone zipapp is only built locally: `python3 projectmind.pyz COMMAND`.

| Platform | Status |
|---|---|
| macOS | Tested locally with Python 3.14.6 |
| Linux | NOT TESTED HERE |
| Windows | NOT TESTED HERE |

Optional extras are `web`, `browser`, `sheets`, `js`, and `mcp`; install them in an active venv with `python -m pip install 'projectmind-cli[web]'` (replace `web` as needed), or inject an extra into an existing pipx environment with `pipx inject projectmind-cli 'projectmind-cli[web]'`. The package's public install commands remain untested until a release is published. `projectmind doctor` lists missing extras and their install commands.

### Coding-agent skill

Install the ProjectMind skill with the [Skills CLI](https://github.com/vercel-labs/skills):

```sh
DO_NOT_TRACK=1 npx skills add Khushi-agarwal1401/ProjectMind --list
npx skills add Khushi-agarwal1401/ProjectMind --skill projectmind
```

The [Skills CLI collects its own anonymous telemetry](https://www.skills.sh/docs/cli) by default. Set `DO_NOT_TRACK=1` before invoking it to opt out ([telemetry implementation](https://github.com/vercel-labs/skills/blob/main/src/telemetry.ts)). This is separate from ProjectMind, which makes no network calls or telemetry by default.

## Three-command quickstart

```sh
projectmind init
projectmind quickstart --yes
projectmind contract check
```

Quickstart reads the latest commit's changed paths, creates an unapproved draft contract, and runs verification with app startup, browser replay, and mutation testing disabled. It can return `REVIEW` on a first run because the generated draft has no approved acceptance criteria or preserve requirements, and this quickstart deliberately omits mutation evidence. Review and complete the draft before treating its report as evidence for approval. ProjectMind is not a sandbox: it can run repository tests, apps, and modified code as your user.

The first-run trust acknowledgement is saved outside the checkout in the per-user config directory, keyed by the absolute repository path and first commit. A repository's `.projectmind/trusted` file is ignored and reported as untrusted. `projectmind init` adds the trust file, run reports, and evidence paths to `.gitignore`.

Selected fields from the captured JSON output of `projectmind demo --scenario weak`:

```json
{"criteria":{"AC-1":{"status":"weakly_proven"},"AC-2":{"status":"unproven"}},"demo":"weak","flags":[],"gate":{"reasons":["trust grade is Low"],"verdict":"REVIEW"},"trust_grade":"Low"}
```

Selected fields from captured `projectmind quickstart --yes --json` output on a temporary sample Git repository (the full output also contains the detailed evidence report):

```json
{"changed_paths":["src/value.py"],"contract":".projectmind/contract.toml","gate":"REVIEW","trust_grade":"Unverified"}
```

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

The verification engine checks whether tests fail on the old code, reach changed lines, and detect injected faults. It also checks preserved behavior, test weakening, scope, dependencies, security patterns, and duplication. Codebase scans, impact reports, review queues, agent claim comparisons, and local evidence reports help direct human review.

## Grades and gate

`High` means checks distinguished old from new code, reached changed lines, and detected injected faults. `Medium` means useful evidence is incomplete. `Low` means checks are weak. `Broken` means a check or regression failed. `Unverified` means required evidence was unavailable. The gate is `PASS`, `REVIEW`, or `BLOCK`; skipped, flaky, incomplete, or timed-out checks never count as a pass. Each finding includes an explanation and next step. Use `projectmind explain ID` for the catalog entry, and `projectmind calibrate` to inspect stored measurements; calibration does not change thresholds. Thresholds are initial and uncalibrated.

## Local app and integrations

The optional web extra provides a local REST API via `projectmind serve`; startup reached the bind step, but the sandbox denied localhost sockets, so endpoint behavior was not tested. The optional MCP extra provides a read-only MCP server via `projectmind mcp`; the SDK is not installed here. Spreadsheet auditing uses `projectmind audit-sheet FILE` and requires the `sheets` extra; it returned the expected skipped status because `openpyxl` is not installed. Skill files live in `skills/projectmind/SKILL.md` with Skills CLI front matter; remote discovery was not verified because npm registry access was unavailable. GitHub Action support is defined in `action/action.yml`.

There is one default active contract per checkout at `.projectmind/contract.toml`; `quickstart` refuses to overwrite it. Other contract files can be checked by passing `--file` to contract commands, but multi-contract project orchestration is not demonstrated here.

No telemetry or network calls happen by default, and verdicts never call an LLM. Optional text generation uses local Ollama only. Gemini and OpenAI-compatible providers are not connected because ProjectMind cannot guarantee they remain free. Code sharing is off unless explicitly enabled. Feedback and debug bundles are opt-in and source-free; inspect their preview before sharing them.

## Limits

Mutation survivors can be equivalent mutants. Coverage is line-level and best effort for JavaScript and TypeScript. Checks are heuristic; grade and gate thresholds are uncalibrated; convention and duplicate detection are approximate. Browser checks require Playwright and Chromium. Spreadsheet checks are heuristic, need `openpyxl`, and do not calculate formulas. Missing optional tools cause checks to be skipped or reported unavailable, never treated as passing evidence.

ProjectMind cannot prove behavior omitted from the contract or judge business logic beyond the contract and encoded checks. It does not detect production-only or distributed-system failures such as races, memory leaks, database locking, event ordering, network failures, or performance degradation. It does not analyze scalability, perform deep security auditing, measure agent sycophancy (it can only flag symptoms such as scope drift), or help students learn. OAuth integrations and container isolation are not built. Repository tests, app commands, and modified code execute as the current user.

## Troubleshooting

| Problem | What to try |
|---|---|
| `projectmind: command not found` | Ensure the venv is active or run `pipx ensurepath`, then open a new terminal. |
| `externally-managed-environment` | Use pipx or create a virtual environment. Do not use `--break-system-packages`. |
| Python is too old | Install Python 3.11 or newer, then recreate the virtual environment. |
| `pytest` is missing in the audited project | Install pytest into that project's environment; ProjectMind reports the test step as unavailable until then. |
| Browser checks are skipped | Install `projectmind-cli[browser]` and run `python -m playwright install chromium`. |

**License:** not yet chosen. The repository currently contains an MIT `LICENSE` file and MIT package metadata; that existing inconsistency needs maintainer resolution before release.

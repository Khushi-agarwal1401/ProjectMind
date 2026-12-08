# ProjectMind

ProjectMind is a Python CLI for checking whether a software change has evidence behind it. It compares a Git change with a human-reviewed contract, runs configured checks against isolated snapshots, and reports findings for review. It is an early-stage project (version `0.1.0`).

The PyPI distribution is `projectmind-cli`; the installed command and Python package are named `projectmind`.

## What it does

- Creates a TOML change contract describing intent, allowed paths, preserved behavior, and observable acceptance criteria.
- Compares base and head snapshots using the audited repository's tests, line tracing, contract checks, and Python mutation checks.
- Flags scope changes, test weakening, selected security patterns, symbol impact, duplicate functions, and convention drift.
- Produces JSON, Markdown, and HTML reports with a `PASS`, `REVIEW`, or `BLOCK` gate and an evidence-based trust grade.
- Tracks agent claims against reports and can run an agent command in an isolated Git worktree.
- Offers optional local web/API, browser, JavaScript/TypeScript, spreadsheet, and MCP integrations.

The checks are bounded and heuristic. A passing report is evidence about the contract and checks that were run; it is not proof that a change is correct.

## Requirements

- Python 3.11 or newer and Git.
- The core package uses only the Python standard library. Optional integrations install additional dependencies.
- The audited project must have `pytest` installed for the pytest-based comparison and coverage checks. If it does not, those checks are unavailable rather than passing.
- Optional integrations require their corresponding extras; browser checks also require a Playwright browser installation.

## Install

### Recommended: pipx

Install the published CLI in an isolated environment:

```sh
pipx install projectmind-cli
projectmind --version
```

Upgrade or remove it with `pipx upgrade projectmind-cli` or `pipx uninstall projectmind-cli`.

### Virtual environment

```sh
python3 -m venv .venv
# macOS/Linux
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install projectmind-cli
```

Upgrade with `python -m pip install --upgrade projectmind-cli`; uninstall with `python -m pip uninstall projectmind-cli` while the environment is active. On macOS, Homebrew Python may block global pip installs with `externally-managed-environment` (PEP 668). Use pipx, Homebrew, or a virtual environment; do not bypass that protection.

### Optional extras

Install extras with `pipx inject projectmind-cli 'projectmind-cli[EXTRA]'` or, inside a virtual environment, `python -m pip install 'projectmind-cli[EXTRA]'`.

| Extra | Adds |
| --- | --- |
| `web` | FastAPI and Uvicorn for `projectmind serve` |
| `browser` | Playwright for browser checks and `projectmind probe`; install Chromium with `python -m playwright install chromium` |
| `sheets` | `openpyxl` for `projectmind audit-sheet` |
| `js` | Tree-sitter JavaScript and TypeScript parsers |
| `mcp` | MCP SDK for `projectmind mcp` |
| `all` | All optional Python dependencies |

`projectmind doctor` reports missing optional dependencies and the corresponding installation commands.

### Coding-agent skill

The repository includes a ProjectMind skill at `skills/projectmind/SKILL.md`. Install it with the [Skills CLI](https://github.com/vercel-labs/skills):

```sh
npx skills add Khushi-agarwal1401/ProjectMind --skill projectmind
```

The Skills CLI has its own anonymous telemetry; set `DO_NOT_TRACK=1` before running it to opt out. ProjectMind itself does not send telemetry.

### Other distribution channels

- **Zipapp:** `projectmind.pyz` is attached to GitHub releases. Run it with `python3 projectmind.pyz COMMAND` on Python 3.11 or newer.
- **Install scripts:** release assets provide `install.sh` / `uninstall.sh` for macOS and Linux, and `install.ps1` / `uninstall.ps1` for Windows PowerShell. The scripts use pipx when available or a per-user virtual environment. They do not use `sudo` or edit shell startup files.
- **Homebrew:** no public tap is configured. A formula template and generator are in `packaging/homebrew/` and `scripts/make_formula.py`.

## First run

```sh
projectmind doctor
projectmind demo --scenario strong
```

In a Git repository with at least one commit and a change to inspect:

```sh
projectmind init
projectmind quickstart
projectmind contract check
```

`init` creates local ProjectMind state and adds its trust, run, and evidence paths to `.gitignore`. `quickstart` drafts a contract from the latest change and starts a limited verification run. Review the generated contract and report before relying on them. The first verification asks for acknowledgement before running repository code; `--yes` provides that acknowledgement for automation.

## Typical verification workflow

1. Edit `.projectmind/contract.toml` so it describes the intended change and observable behavior.
2. Check, complete, and approve the contract:
   ```sh
   projectmind contract check
   projectmind contract suggest
   projectmind contract approve
   ```
3. Generate and lock behavior checks from contract steps:
   ```sh
   projectmind checks generate
   projectmind checks lock
   ```
4. Compare a change and inspect the reports:
   ```sh
   projectmind verify --base HEAD~1 --head HEAD
   ```

Reports are written under `.projectmind/runs/`. Use `projectmind verify --help` to see options for app startup, browser replay, mutation limits, and test selection. Trust acknowledgements are stored in the per-user config directory, keyed by the repository's absolute path and first commit. `PROJECTMIND_CONFIG_DIR` overrides that location. A `.projectmind/trusted` file shipped by a repository is ignored and warned about.

## Commands

Run `projectmind --help` or `projectmind COMMAND --help` for full options.

| Command group | Purpose |
| --- | --- |
| `init`, `quickstart`, `demo`, `doctor` | Initialize state, inspect a change, run examples, and check local tools |
| `contract`, `brief`, `plan` | Create, import, review, approve, and summarize contracts and change plans |
| `checks`, `verify`, `ci`, `approve`, `accept`, `explain` | Generate and lock checks, verify changes, enforce gates, and review findings |
| `scan`, `history`, `search`, `calibrate` | Index repository facts and inspect stored runs and measurements |
| `claims`, `ledger`, `loop`, `start` | Compare agent claims and run isolated agent workflows |
| `serve`, `mcp`, `probe`, `audit-sheet` | Start optional integrations or audit a URL/workbook |
| `backup`, `debug-bundle`, `feedback`, `gh-action` | Manage local data, create diagnostic bundles, or generate a workflow |

## Local web application and integrations

`projectmind serve` starts a FastAPI service bound to `127.0.0.1` by default, with a local SQLite database at `.projectmind/projectmind.sqlite3`. It serves a web interface and a versioned API under `/api/v1`. The API covers health, authentication, users, projects, contracts, behaviors, checks, and verification runs.

Local mode is intended for the local machine. `--team-mode` enables workspace accounts, role checks, password hashing, and session protections. Do not expose the service to an untrusted network without reviewing the authentication and deployment configuration. `PROJECTMIND_SESSION_SECRET` can set the session signing secret; otherwise a temporary secret is generated at startup.

`projectmind mcp` starts a read-only stdio MCP server exposing contract and run information. `projectmind probe URL` uses Playwright to test common browser inputs and requires explicit acknowledgement before probing; remote targets require `--allow-remote`. `projectmind audit-sheet FILE` inspects spreadsheet structure and formulas; it does not calculate formulas.

## Development and CI

The project uses Python with a `src/` package layout, Hatchling as its pinned build backend, and the standard-library `unittest` framework. Runtime package data includes SQL migrations, CSS, explanations, and the ProjectMind skill.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
python -m unittest discover -s tests -v
```

The GitHub Actions workflow runs that test suite on Ubuntu, macOS, and Windows with Python 3.11 and 3.15. A dependent artifact job runs `scripts/release.py --dry-run` on Ubuntu with Python 3.14. The tag-triggered release workflow builds and smoke-tests artifacts, publishes to TestPyPI and then PyPI through trusted publishing, and creates a GitHub release after the staged install check succeeds.

## Safety and limitations

ProjectMind is **not a sandbox**. Verification can execute tests, application commands, and modified code from the audited repository with the current user's permissions. Inspect the repository and generated contract before running it. The trust acknowledgement is local to the user and repository identity; it does not grant the repository trust in itself.

ProjectMind makes no telemetry calls. Some explicitly selected functions can use the network, including browser probes, contract import from a URL, and configured webhooks. Verdicts do not call an LLM. Missing optional tools and incomplete or skipped checks are reported as unavailable rather than treated as passing evidence. Results depend on the contract, tests, and heuristics that are present; they do not prove behavior outside those checks.

## Project information

- **License:** MIT (see [`LICENSE`](LICENSE) and package metadata).
- **Repository:** [Khushi-agarwal1401/ProjectMind](https://github.com/Khushi-agarwal1401/ProjectMind).
- **Issues:** [GitHub issue tracker](https://github.com/Khushi-agarwal1401/ProjectMind/issues).
- **Homebrew tap:** none is configured in this repository.
- **Hosted demo:** none is referenced in the repository.

## Information Needed

- A maintained Homebrew tap, if Homebrew installation is to be offered as a supported channel.
- A hosted demo or deployment target, if one is intended.
- A support/contact destination beyond the repository's issue tracker, if one is intended.

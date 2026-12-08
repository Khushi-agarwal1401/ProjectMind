# ProjectMind

Deterministic change verification for software repositories. ProjectMind checks whether a code change is backed by measured evidence against a human-reviewed change contract, rather than relying on an implementing agent's self-report.

- **Core distribution:** `projectmind-cli` (CLI command: `projectmind`, version `0.1.0` in `src/projectmind/_version.py`)
- **Repository:** `https://github.com/Khushi-agarwal1401/ProjectMind`
- **Runtime requirement:** Python 3.11+ (core package uses only the Python standard library)

---

## What It Does

- **Change contracts (`.projectmind/contract.toml`):** Captures change rationale (`why`), `allowed_paths`, `preserve` invariants, `out_of_scope`, `edge` cases, `open_questions`, and observable `criteria` with executable DSL `steps`.
- **Isolated base/head verification:** Archives `base` and `head` commits with `git archive` into temporary directories, runs `pytest` on both snapshots, traces line coverage over changed lines, and injects Python AST mutations on changed non-test lines.
- **Locked behavior checks:** Generates `unittest` checks from approved contract steps, SHA-256 locks them (`checks.lock.json`), and executes CLI, HTTP API (`app.start` / `base_url` / `ready_path`), and optional Playwright browser checks against both `base` and `head`.
- **Integrity & static analysis:** Detects test weakening (decreased assertions, added skips, `assert True`, swallowed exceptions), out-of-scope edits, security patterns, AST/optional tree-sitter symbol impact, duplicate functions, and convention drift.
- **Grades & gates:** Assigns a trust grade (`High`, `Medium`, `Low`, `Broken`, `Unverified`) and gate verdict (`PASS`, `REVIEW`, `BLOCK`). Skipped, flaky, incomplete, or timed-out checks never count as passing evidence.
- **Agent & CI integration:** Compares agent summaries against stored reports (`claims`, `ledger`), runs bounded isolated worktree loops (`loop`), generates GitHub Actions workflows (`gh-action`), enforces CI gates (`ci`), delivers HMAC-signed webhooks, and provides an optional read-only MCP server (`mcp`) and local FastAPI web console (`serve`).

```mermaid
flowchart LR
    A[Human-reviewed contract.toml] --> B[contract approve & checks lock]
    B --> C[git archive base & head snapshots]
    C --> D[pytest + line coverage + AST mutants]
    C --> E[Locked CLI / API / Playwright checks]
    C --> F[Integrity, scope, security & intelligence scans]
    D --> G[Grade & Gate: PASS / REVIEW / BLOCK]
    E --> G
    F --> G
    G --> H[JSON / Markdown / HTML reports & CI gate]
```

---

## Tech Stack

| Layer | Implementation |
| --- | --- |
| Language & runtime | Python `>=3.11` (CI matrix: `3.11`, `3.15`; packaging check: `3.14`) |
| Build backend | `hatchling==1.33.0`, `build==1.5.0` |
| Core dependencies | Python standard library (`sqlite3`, `ast`, `http.server`, `urllib`, `tarfile`, `zipfile`, `tomllib`, `unittest`) |
| Optional Web UI & API (`[web]`) | `fastapi==0.142.2`, `uvicorn==0.54.0`, SQLite (`001.sql`, `002.sql`) |
| Optional Browser checks (`[browser]`) | `playwright>=1.48,<2` + Chromium |
| Optional JS/TS AST (`[js]`) | `tree-sitter>=0.23,<1`, `tree-sitter-javascript>=0.23,<1`, `tree-sitter-typescript>=0.23,<1` (+ external `stryker` CLI if installed) |
| Optional Spreadsheets (`[sheets]`) | `openpyxl==3.1.5` |
| Optional MCP server (`[mcp]`) | `mcp>=1.0,<2` (`FastMCP` over stdio) |

---

## Installation

> **Note:** `docs/install.md` and the current repository state indicate that `projectmind-cli` has not yet been confirmed published on PyPI or a Homebrew tap. For local development and testing, install from the source checkout.

### From Source (Local Development)

```sh
python3 -m venv .venv
# macOS/Linux:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1

python -m pip install '.[dev]'
projectmind --version
projectmind doctor
```

Install optional extras as needed:

```sh
python -m pip install '.[web]'      # Local FastAPI/Uvicorn workspace API & UI
python -m pip install '.[browser]'  # Playwright browser checks (also run: python -m playwright install chromium)
python -m pip install '.[js]'       # Tree-sitter JS/TS static analysis
python -m pip install '.[sheets]'   # Spreadsheet audit (openpyxl)
python -m pip install '.[mcp]'      # Read-only stdio MCP server
python -m pip install '.[all]'      # All optional extras
```

### Intended Release Channels (Post-Publication)

| Channel | Command | Notes |
| --- | --- | --- |
| `pipx` | `pipx install projectmind-cli` | Recommended for CLI isolation; inject extras via `pipx inject projectmind-cli 'projectmind-cli[web]'` |
| `venv` + `pip` | `python -m pip install projectmind-cli` | Avoid global `pip install` on PEP 668 / Homebrew Python environments |
| Zipapp | `python3 projectmind.pyz COMMAND` | Built locally or downloaded from GitHub Releases |
| Install scripts | `sh scripts/install.sh` / `powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1` | Supports `--dry-run` / `-DryRun`; uninstall scripts also provided in `scripts/` |

See [`docs/install.md`](docs/install.md) for platform notes, zipapp PATH setup, and troubleshooting.

---

## Quickstart

```sh
# 1. Initialize .projectmind/ state and update .gitignore
projectmind init

# 2. Generate a draft contract from the latest diff and run safe verification
#    (--yes acknowledges running repo tests; app startup, browser replay, and mutation are disabled in quickstart)
projectmind quickstart --yes

# 3. Inspect contract completeness and warnings
projectmind contract check
```

Or run built-in offline demos without modifying a target repository:

```sh
projectmind demo strong
projectmind demo weak
projectmind demo drift
```

### Standard Verification Workflow

1. Edit `.projectmind/contract.toml` (or create/import one via `contract new` / `contract import`).
2. Validate and approve the contract:
   ```sh
   projectmind contract check
   projectmind contract approve
   ```
3. Generate and lock executable behavior checks from the contract's `steps`:
   ```sh
   projectmind checks generate
   projectmind checks lock
   ```
4. Run full verification across `base` and `head`:
   ```sh
   projectmind verify --base HEAD~1 --head HEAD --yes
   ```
5. Review reports written under `.projectmind/runs/<run_id>/` (`report.json`, `report.md`, `report.html`).

---

## Repository Structure

```text
.
├── .github/workflows/
│   ├── ci.yml                     # Cross-platform test matrix (Ubuntu/macOS/Windows, Python 3.11 & 3.15) + artifact smoke test
│   └── release.yml                # Tag-triggered (v*) build, TestPyPI publish/verify, PyPI publish, GitHub Release
├── action/action.yml              # Composite GitHub Action ("ProjectMind Verify") running `projectmind ci`
├── docs/install.md                # Installation channels, troubleshooting, and maintainer release checklist
├── packaging/homebrew/
│   └── projectmind.rb.tmpl        # Homebrew formula template rendered by scripts/make_formula.py
├── scripts/
│   ├── build_zipapp.py            # Builds deterministic dependency-free projectmind.pyz from a wheel
│   ├── check_name.py              # Checks PyPI project name availability
│   ├── install.sh / install.ps1   # User-level installer scripts (--dry-run / -DryRun supported)
│   ├── make_formula.py            # Renders Homebrew formula with SHA256 and PyPI URL validation
│   ├── release.py                 # Local release verifier (tests, reproducible sdist/wheel/zipapp, isolated smoke tests)
│   └── uninstall.sh / uninstall.ps1
├── skills/projectmind/SKILL.md    # Agent skill definition (packaged into projectmind/assets/SKILL.md)
├── src/projectmind/
│   ├── cli.py                     # Main CLI parser and command dispatcher
│   ├── engine.py                  # Git diff parsing, AST mutation candidates, grading/gating, clean_subprocess_env
│   ├── contracts.py               # TOML contract parsing, completeness checks, deterministic suggestions
│   ├── checks.py                  # Behavior DSL validation, test generation, SHA-256 check locking
│   ├── checks_runtime.py          # Runtime executor for CLI, HTTP API, and Playwright browser steps
│   ├── verification.py            # Isolated git-archive snapshots, managed app lifecycle, pytest tracing, mutation loop
│   ├── intelligence.py            # Repository scanner, AST/tree-sitter facts, impact, duplicates, convention drift
│   ├── integrity.py               # Security regex detectors, scope checks, test-weakening analysis
│   ├── claims.py                  # Agent claim comparison and multi-run reliability ledger
│   ├── review.py                  # Risk-ranked review queue and deterministic JSON/MD/HTML report generation
│   ├── agents.py                  # ManualAdapter, CommandAdapter, isolated worktree verification loop
│   ├── probe.py                   # Optional Playwright adversarial page input/navigation prober
│   ├── web.py                     # Optional FastAPI local/team workspace server and HTML UI
│   ├── mcp_server.py              # Optional read-only FastMCP stdio server
│   ├── spreadsheet.py             # Optional openpyxl workbook audit
│   ├── js_adapters.py             # Optional tree-sitter JS/TS scanner and Stryker runner
│   ├── llm.py                     # Optional FreeOnlyGuard LLM wrapper (Ollama localhost / guarded endpoints; never used for verdicts)
│   ├── webhooks.py                # HMAC-SHA256 webhook delivery with loopback/HTTPS policy
│   ├── trust.py                   # Out-of-repo per-user trust records
│   ├── diagnostics.py             # Source-free, scrubbed debug/feedback bundles and SQLite backup
│   ├── explanations.py            # Catalog of finding explanations and next steps
│   ├── installation.py            # Installation method and optional extras diagnostics (`doctor`)
│   ├── migrations/001.sql, 002.sql
│   └── static/tokens.css
└── tests/                         # stdlib unittest suite (80 test methods across 18 test files)
```

---

## CLI, API, and MCP Reference

<details>
<summary>CLI Commands (from <code>src/projectmind/cli.py</code>)</summary>

| Command | Purpose |
| --- | --- |
| `projectmind doctor [--json]` | Inspect installed tools, installation method, and missing optional extras |
| `projectmind init [--json]` | Initialize `.projectmind/` state and update `.gitignore` |
| `projectmind quickstart [--yes] [--json]` | Create draft contract from latest diff and run safe verification |
| `projectmind demo [weak\|strong\|drift] [--scenario ...] [--json]` | Run deterministic offline verification scenarios |
| `projectmind contract new \| check \| suggest \| approve \| import` | Create, validate, suggest edge cases, approve, or import a contract |
| `projectmind brief \| plan [--file ...] [--base ...] [--head ...]` | Summarize contract or diff plan |
| `projectmind scan [--pin KEY=VALUE] [--json]` | Index repository symbols, conventions, and duplicates into `.projectmind/knowledge.json` |
| `projectmind checks generate \| show \| lock` | Generate, inspect, and SHA-256 lock executable behavior checks |
| `projectmind verify [--base ...] [--head ...] [--yes] [options]` | Run full isolated verification, mutation testing, and behavior checks |
| `projectmind start [--file ...] [--json]` | Create an isolated worktree for an approved contract |
| `projectmind approve [--json]` | Record human approval of a passing verification run |
| `projectmind accept FLAG_ID --reason ... [--expires ...]` | Record reasoned acceptance for a non-high finding |
| `projectmind explain ID [--json]` | Look up explanation details for a grade, flag, or gate reason |
| `projectmind history [--json]` / `projectmind search QUERY` | List or search stored verification runs and contracts |
| `projectmind claims SOURCE [--file] [--run ...]` / `projectmind ledger` | Compare agent claims with measured evidence and summarize trends |
| `projectmind loop [--adapter manual\|command] [--command ...]` | Run an isolated agent implementation + verification feedback loop |
| `projectmind calibrate [--json]` | Summarize stored measurements near grading thresholds |
| `projectmind ci [--base ...] [--head ...] [--min-grade ...]` | Enforce verification gate in CI (non-zero exit on failure) |
| `projectmind gh-action [--out .github/workflows/projectmind.yml]` | Write a GitHub Actions workflow file without committing |
| `projectmind serve [--host 127.0.0.1] [--port 8765] [--team-mode]` | Start local FastAPI/Uvicorn workspace API and UI (loopback only) |
| `projectmind mcp` | Start read-only stdio MCP server |
| `projectmind probe URL [--yes] [--allow-remote]` | Replay browser edge cases using Playwright |
| `projectmind audit-sheet FILE [--source ...] [--out ...]` | Audit spreadsheet formulas/hidden dimensions/source tie-out |
| `projectmind backup --out ...` / `debug-bundle` / `feedback` | SQLite backup and source-free, scrubbed diagnostic bundles |

</details>

<details>
<summary>Web API Endpoints & Auth (from <code>src/projectmind/web.py</code>)</summary>

Binds to loopback (`127.0.0.1`, `localhost`, `::1`) only. Supports two modes:
- **Local mode (default):** Requests without an `Authorization` header act as `Owner` in the `local` workspace.
- **Team mode (`--team-mode`):** Requires setup/login (`scrypt`-hashed passwords, `SameSite=Strict` session cookies with `X-CSRF-Token` on mutating requests) or SHA-256-hashed `Authorization: Bearer` tokens with roles `Owner`, `Admin`, `Member`, `Reviewer`, `Agent`. Includes per-IP in-memory rate limiting (`120` requests/minute default).

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/health` | Health and local SQLite status |
| `POST` | `/api/v1/auth/setup` | Create initial `Owner` account (team mode only) |
| `POST` | `/api/v1/auth/login` / `/api/v1/auth/logout` | Session sign-in (returns `csrf_token`) and sign-out |
| `POST` | `/api/v1/users` | Create workspace user (`Owner`, `Admin`) |
| `GET`, `POST` | `/api/v1/projects` | List or connect local repository path |
| `GET`, `DELETE` | `/api/v1/projects/{project_id}` | Inspect or delete connected project |
| `GET`, `POST` | `/api/v1/contracts` | List or create versioned contract |
| `POST` | `/api/v1/contracts/{contract_id}/approve` | Approve contract version |
| `GET`, `POST` | `/api/v1/behaviors` | List or create behavior record |
| `POST` | `/api/v1/behaviors/{behavior_id}/approve` | Approve behavior record |
| `GET`, `POST` | `/api/v1/checks` | List or store check definition |
| `POST` | `/api/v1/checks/{check_id}/lock` | Lock check definition |
| `GET` | `/api/v1/runs` | List stored verification runs and parsed reports |
| `GET` | `/`, `/login`, `/screens/{screen}` | Server-rendered local UI screens |

</details>

<details>
<summary>MCP Tools (from <code>src/projectmind/mcp_server.py</code>)</summary>

All MCP tools are read-only and read from `.projectmind/contract.toml` and `.projectmind/runs/*/report.json`:
- `get_contract()`
- `list_runs(limit=50)`
- `get_verification_status()`
- `get_failure_details(run_id)`

</details>

---

## Environment Variables

No `.env.example` exists in the repository. The following variables are read directly in source code:

| Variable | Where Used | Purpose | Default / Behavior |
| --- | --- | --- | --- |
| `PROJECTMIND_CONFIG_DIR` | `src/projectmind/trust.py` | Override directory storing per-user repo trust acknowledgments | `APPDATA\ProjectMind` (Windows) or `XDG_CONFIG_HOME/projectmind` (`~/.config/projectmind` on POSIX) |
| `PROJECTMIND_SESSION_SECRET` | `src/projectmind/web.py` | Secret key for `SessionMiddleware` cookies | Generated at startup via `secrets.token_urlsafe(48)` if unset |
| `GITHUB_TOKEN`, `GITHUB_REPOSITORY`, `GITHUB_REF` | `src/projectmind/cli.py` | Used in `projectmind ci` to create/update PR marker comments | Comment posting skipped when unset |
| `PROJECTMIND_BASE_URL`, `PROJECTMIND_EVIDENCE_DIR`, `PROJECTMIND_EVIDENCE_PHASE` | `src/projectmind/verification.py`, `checks_runtime.py` | Injected into locked behavior check subprocesses | Set automatically during `compare_behavior_checks` |
| `PROJECTMIND_TRACE_ROOT`, `PROJECTMIND_TRACE_FILE`, `PYTEST_PLUGINS` | `src/projectmind/verification.py` | Injected when running traced `pytest` coverage | Set automatically during `compare_tests` |
| Contract `app.env` & webhook `secret_env` | `verification.py`, `webhooks.py` | Explicit allowlisted variable names forwarded to managed apps or used for HMAC-SHA256 webhook signing | Disabled unless explicitly configured |

---

## Testing, Packaging & CI/CD

### Run Tests Locally

```sh
python -m unittest discover -s tests -v
```

### Build & Verify Release Artifacts Locally

Requires a clean Git working tree:

```sh
python scripts/release.py --dry-run
```

`scripts/release.py --dry-run` runs the full `unittest` suite, builds the sdist and wheel twice (`build --no-isolation`) and builds `dist/projectmind.pyz` twice (`scripts/build_zipapp.py`) to verify hash reproducibility, verifies required package data (`SKILL.md`, `migrations/*.sql`, `static/tokens.css`), smoke-tests the wheel, sdist-derived wheel, and zipapp from outside the checkout, and writes `dist/SHA256SUMS`.

### Defined Scripts

| Script | Purpose |
| --- | --- |
| `scripts/release.py [--dry-run] [--tag vX.Y.Z]` | Run tests, verify reproducible sdist/wheel/zipapp builds, smoke-test in isolated venvs, generate `SHA256SUMS` |
| `scripts/build_zipapp.py --wheel PATH [--out PATH]` | Build deterministic `projectmind.pyz` zipapp |
| `scripts/check_name.py NAME` | Query PyPI JSON API to check if a package name is free |
| `scripts/make_formula.py --version ... --url ... --sha256 ... --python-formula ... --homepage ...` | Render `packaging/homebrew/projectmind.rb.tmpl` without placeholder values |
| `scripts/install.sh` / `scripts/install.ps1` | Install via `pipx` or user-local venv + command shim (`--dry-run` / `-DryRun`) |
| `scripts/uninstall.sh` / `scripts/uninstall.ps1` | Remove `pipx` or user-local venv install (`--dry-run` / `-DryRun`) |

### GitHub Actions Workflows

- **CI (`.github/workflows/ci.yml`):** Triggered on `push`, `pull_request`, and `workflow_dispatch`.
  - `test`: Matrix across `ubuntu-latest`, `macos-latest`, `windows-latest` with Python `3.11` and `3.15`; installs `.[dev]` and runs `python -m unittest discover -s tests -v`.
  - `artifacts`: Runs after `test` on `ubuntu-latest` (Python `3.14`); installs `.[dev]` and runs `python scripts/release.py --dry-run`.
- **Release (`.github/workflows/release.yml`):** Triggered on `v*` tag pushes.
  - Runs `scripts/release.py --dry-run --tag "$TAG"`, publishes `.whl`/`.tar.gz` to TestPyPI via Trusted Publishing, installs from TestPyPI and verifies `--version`, `doctor`, and `demo strong`, publishes to PyPI, and creates a GitHub Release with all `dist/` artifacts and `SHA256SUMS`.
- **Composite Action (`action/action.yml`):** Installs `projectmind-cli==<version>` on Python `3.11` and runs `projectmind ci --base ... --head ... --min-grade ...`.

---

## Safety & Known Limits

- **Not a sandbox:** Verification executes repository tests, app commands, and modified snapshots as the current OS user. First-run trust acknowledgments are stored outside the repo in the per-user config directory; any `.projectmind/trusted` committed inside a repo is ignored.
- **No default telemetry or LLM verdicts:** No network calls occur by default. Verdicts never call an LLM; `llm.py` guards optional generation (default `"none"`, local Ollama HTTP allowed, remote endpoints require explicit configuration/opt-in).
- **Heuristic & environment bounds:** Checks only cover behavior specified in the contract and encoded detectors. Missing optional dependencies (`pytest`, Playwright/Chromium, `openpyxl`, `tree-sitter`, `fastapi`/`uvicorn`, `mcp`, `stryker`) cause those checks to report `skipped` or `unavailable` rather than passing. Does not detect production-only races, memory leaks, database locking, distributed failures, or performance/scalability issues.

---

## Information Needed

- **License resolution:** The repository contains an MIT [`LICENSE`](LICENSE) file (`Copyright (c) 2026 ProjectMind contributors`) and `license = "MIT"` in [`pyproject.toml`](pyproject.toml), while the existing [`README.md`](README.md) states `License: not yet chosen` and flags this inconsistency for maintainer resolution prior to release.
- **PyPI / GitHub Release availability:** Confirm whether `projectmind-cli` has been registered and published on TestPyPI/PyPI and whether the `v0.1.0` tag/release is live.
- **Homebrew tap repository:** [`docs/install.md`](docs/install.md) uses placeholder `YOURUSER/homebrew-tap`; confirm the actual tap repository owner/URL once created.
- **`.env.example`:** No environment template file exists in the repository; the environment variable table above was derived from `src/` source inspection.
- **Public documentation / demo URL:** No external homepage or live demo URL is present in the repository.

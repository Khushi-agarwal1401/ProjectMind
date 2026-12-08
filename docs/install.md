# Install ProjectMind

ProjectMind needs Python 3.11 or newer. The PyPI distribution is named `projectmind-cli`; the command it installs is `projectmind`. Version 0.1.0 is published on PyPI and TestPyPI. A Homebrew tap is not published yet.

## Install channels

| Channel | Install | Requirements |
| --- | --- | --- |
| pipx | `pipx install projectmind-cli` | Python 3.11+; `projectmind-cli` 0.1.0+ from PyPI; pipx on PATH |
| Homebrew tap | `brew tap YOURUSER/tap` then `brew install YOURUSER/tap/projectmind` | macOS or Linux; maintainer-created `YOURUSER/homebrew-tap` with `Formula/projectmind.rb` |
| zipapp | `python3 projectmind.pyz COMMAND` | Python 3.11+; download `projectmind.pyz` from the release assets |
| Installer scripts | `sh install.sh` or `powershell -ExecutionPolicy Bypass -File .\install.ps1` | Download the matching installer asset from a GitHub Release; Python 3.11+ |

The tap command is `brew install YOURUSER/tap/projectmind` after `brew tap YOURUSER/tap`. Plain `brew install projectmind` is not supported unless the formula is added to Homebrew core. The custom tap repository must be named `homebrew-tap`.

### Homebrew Python and PEP 668

Homebrew Python may reject a global `pip install` with `externally-managed-environment`. Install CLI tools with pipx or Homebrew. Do not bypass the protection with `--break-system-packages`. The macOS/Linux installer stops when Homebrew exists but pipx is missing; install pipx using `brew install pipx`, then rerun the installer.

## First run

```sh
projectmind doctor
projectmind demo strong
projectmind quickstart
```

The CLI currently accepts the demo name positionally (`demo strong`). Quickstart makes a draft contract and runs tests. The first verification asks before running code from the audited repository.

### Optional features

Install an extra into a pipx environment with `pipx inject projectmind-cli 'projectmind-cli[web]'`; replace `web` with `browser`, `sheets`, `js`, `mcp`, or `all`. For a regular virtual environment use `python -m pip install 'projectmind-cli[web]'`. Browser support also needs `python -m playwright install chromium`. `projectmind doctor` prints available extras and install commands. The core package uses only the Python standard library.

## Upgrade and uninstall

| Channel | Upgrade | Uninstall |
| --- | --- | --- |
| pipx | `pipx upgrade projectmind-cli` | `pipx uninstall projectmind-cli` |
| Homebrew tap | `brew upgrade projectmind` | `brew uninstall projectmind` |
| zipapp, macOS/Linux | `install -m 755 ./projectmind.pyz "$HOME/.local/bin/projectmind"` | `rm -- "$HOME/.local/bin/projectmind"` |
| zipapp, Windows | `Copy-Item -Force .\projectmind.pyz (Join-Path $env:LOCALAPPDATA 'ProjectMind\projectmind.pyz')` | `Remove-Item -Force (Join-Path $env:LOCALAPPDATA 'ProjectMind\projectmind.pyz')` |
| Installer scripts | Run `sh install.sh` or `powershell -ExecutionPolicy Bypass -File .\install.ps1` again | Run `sh uninstall.sh` or `powershell -ExecutionPolicy Bypass -File .\uninstall.ps1` |

For a zipapp command on macOS/Linux, install it on PATH with:

```sh
mkdir -p "$HOME/.local/bin"
install -m 755 ./projectmind.pyz "$HOME/.local/bin/projectmind"
```

On Windows, install it and run it from any working directory like this:

```powershell
$target = Join-Path $env:LOCALAPPDATA 'ProjectMind'
New-Item -ItemType Directory -Force $target | Out-Null
Copy-Item -Force .\projectmind.pyz (Join-Path $target 'projectmind.pyz')
py -3 (Join-Path $target 'projectmind.pyz') doctor
```

For a short `projectmind` command on Windows, put a `.cmd` shim that runs `py -3 "$env:LOCALAPPDATA\ProjectMind\projectmind.pyz" %*` in a directory on PATH. The installer script sets up a pipx or virtual-environment command shim and prints PATH advice without editing shell profiles.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `command not found` | Run `pipx ensurepath` and open a new shell, or add `~/.local/bin` to PATH. On Windows, add the installer’s printed bin directory in Windows Settings. |
| `externally-managed-environment` | Use pipx or the Homebrew formula; do not run global pip or disable PEP 668. |
| Python is too old | Check `python3 --version` or `py -3 --version`; install Python 3.11 or newer. |
| Permission error | Do not use `sudo`. Use pipx or the installer’s per-user environment; ensure your data directory is writable. |
| Audited project has no `pytest` | Activate that project’s own virtual environment and install its test requirements; if it uses pytest, run `python -m pip install pytest` there. |
| Browser check says `skipped` | Install `projectmind-cli[browser]`, then run `python -m playwright install chromium`. |

## Safety and privacy

ProjectMind runs tests and app commands from the audited project and may execute modified copies of its code as your user. It is not a sandbox. No telemetry or network requests happen by default. Optional language-model support is local Ollama only; verdicts never call an LLM.

## Supported-platform checks

| Platform/runtime | What was tested here |
| --- | --- |
| macOS, Python 3.14.6 | `projectmind-cli` 0.1.0 installed from PyPI in a fresh venv; wheel and sdist-derived wheel installed in fresh venvs; zipapp ran outside the checkout; installer shell dry run; Ruby/Homebrew formula style check. pipx and Homebrew installation were not run. |
| Linux | Not tested here; configured in CI only. |
| Windows | Not tested here; PowerShell is unavailable in this environment; configured in CI only. |
| Python 3.11 and 3.15 | CI matrix configured, not run here. |

## Maintainer release checklist

1. Confirm `src/projectmind/_version.py` matches the intended `vX.Y.Z` tag.
2. Trusted publishers are registered for `projectmind-cli`, repository `Khushi-agarwal1401/ProjectMind`, workflow `.github/workflows/release.yml`, using the `pypi` and `testpypi` environments. Update them if the repository, workflow path, or environment names change.
3. Push a `vX.Y.Z` tag. The release workflow publishes to TestPyPI first, then PyPI, and checks the install from the generated artifacts before publishing.
4. Test installation from TestPyPI on a clean environment before relying on the PyPI channel.
5. Create the `YOURUSER/homebrew-tap` repository. Generate a formula using the real `--version`, PyPI `--url`, `--sha256`, `--python-formula`, and `--homepage` arguments, then place it at `homebrew-tap/Formula/projectmind.rb`.
6. Test pipx and Homebrew installs on a clean Mac, then test pipx and the PowerShell installer on a clean Windows machine.
7. The release workflow creates a GitHub release and attaches the sdist, wheel, zipapp, installer scripts, and `SHA256SUMS` after successful publishing.

The local preparation command is `python scripts/release.py --dry-run`. It runs tests, builds artifacts twice, compares hashes, checks package contents, and smoke-tests releases without publishing or needing credentials.

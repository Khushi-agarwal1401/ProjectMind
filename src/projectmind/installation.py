"""Local installation and PATH diagnostics; never accesses the network."""
from __future__ import annotations

import os
import shlex
import shutil
import sys
import sysconfig
from pathlib import Path


def _shell_path(path: Path) -> str:
    return shlex.quote(str(path))


def installation_info() -> dict[str, object]:
    invocation = Path(sys.argv[0]).expanduser()
    command = shutil.which("projectmind")
    path_command = Path(command).resolve() if command else None
    module_path = Path(__file__).resolve()
    scripts_dir = Path(sysconfig.get_path("scripts")).resolve()
    script_candidates = (scripts_dir / "projectmind.exe", scripts_dir / "projectmind")
    script_path = next((path.resolve() for path in script_candidates if path.is_file()), None)
    prefixes = [str(path).replace("\\", "/").casefold() for path in (module_path, invocation, script_path) if path]

    if invocation.suffix.casefold() == ".pyz":
        method = "zipapp"
        target = invocation.resolve()
        current_command = target
        upgrade = f"Replace the zipapp at {_shell_path(target)} with a newer projectmind.pyz."
        uninstall = f"rm -- {_shell_path(target)}" if os.name != "nt" else f"Remove-Item -LiteralPath {_shell_path(target)}"
    elif any("/cellar/projectmind/" in value or "/opt/homebrew/opt/projectmind/" in value or
             "/home/linuxbrew/.linuxbrew/opt/projectmind/" in value for value in prefixes):
        method = "homebrew"
        upgrade = "brew upgrade projectmind"
        uninstall = "brew uninstall projectmind"
    elif any("/pipx/venvs/projectmind-cli/" in value for value in prefixes):
        method = "pipx"
        upgrade = "pipx upgrade projectmind-cli"
        uninstall = "pipx uninstall projectmind-cli"
    elif (module_path.parents[2] / ".git").exists():
        method = "source checkout"
        source_root = module_path.parents[2]
        upgrade = f"cd {_shell_path(source_root)} && python -m pip install --upgrade ."
        uninstall = "python -m pip uninstall projectmind-cli"
    elif sys.prefix != sys.base_prefix:
        method = "virtual environment"
        upgrade = "python -m pip install --upgrade projectmind-cli"
        uninstall = "python -m pip uninstall projectmind-cli"
    else:
        method = "system Python environment"
        upgrade = "pipx install projectmind-cli"
        uninstall = "python -m pip uninstall projectmind-cli"

    if invocation.suffix.casefold() != ".pyz":
        current_command = script_path or path_command
    path_visible = bool(path_command and current_command and path_command == current_command)
    if path_visible:
        advice = None
    elif method == "zipapp":
        advice = f"Add {current_command.parent} to PATH or run {sys.executable} {_shell_path(current_command)} directly."
    elif script_path and command:
        advice = f"Add {scripts_dir} to PATH; the current PATH command is {command}, which points to another installation."
    elif script_path:
        advice = f"Add {scripts_dir} to PATH, or run ProjectMind with {sys.executable} -m projectmind."
    else:
        advice = f"Add the zipapp directory to PATH or run {sys.executable} {invocation} directly."
    return {"method": method, "command_path": str(current_command) if current_command else None,
            "python_environment": str(Path(sys.prefix).resolve()), "upgrade": upgrade,
            "uninstall": uninstall, "path_visible": path_visible, "path_advice": advice}

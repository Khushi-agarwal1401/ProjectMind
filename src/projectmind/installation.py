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
    resolved_command = Path(command).resolve() if command else None
    module_path = Path(__file__).resolve()
    prefixes = [str(path).replace("\\", "/").casefold() for path in (module_path, resolved_command) if path]

    if invocation.suffix.casefold() == ".pyz":
        method = "zipapp"
        target = invocation.resolve()
        upgrade = f"Replace the zipapp at {_shell_path(target)} with a newer projectmind.pyz."
        uninstall = f"rm -- {_shell_path(target)}" if os.name != "nt" else f"Remove-Item -LiteralPath {_shell_path(target)}"
    elif any("/cellar/projectmind/" in value or "/opt/homebrew/opt/projectmind/" in value or
             "/home/linuxbrew/.linuxbrew/opt/projectmind/" in value for value in prefixes):
        method = "homebrew"
        upgrade = "brew upgrade projectmind"
        uninstall = "brew uninstall projectmind"
    elif any("/pipx/venvs/projectmind/" in value for value in prefixes):
        method = "pipx"
        upgrade = "pipx upgrade projectmind"
        uninstall = "pipx uninstall projectmind"
    elif (module_path.parents[2] / ".git").exists():
        method = "source checkout"
        source_root = module_path.parents[2]
        upgrade = f"cd {_shell_path(source_root)} && python -m pip install --upgrade ."
        uninstall = "python -m pip uninstall projectmind"
    elif sys.prefix != sys.base_prefix:
        method = "virtual environment"
        upgrade = "python -m pip install --upgrade projectmind"
        uninstall = "python -m pip uninstall projectmind"
    else:
        method = "system Python environment"
        upgrade = "pipx install projectmind"
        uninstall = "python -m pip uninstall projectmind"

    scripts_dir = Path(sysconfig.get_path("scripts"))
    path_visible = command is not None
    advice = None if path_visible else f"Add {scripts_dir} to PATH, or run ProjectMind with {sys.executable} -m projectmind."
    return {"method": method, "command_path": str(resolved_command) if resolved_command else None,
            "python_environment": str(Path(sys.prefix).resolve()), "upgrade": upgrade,
            "uninstall": uninstall, "path_visible": path_visible, "path_advice": advice}

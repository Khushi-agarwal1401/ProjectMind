---
name: projectmind
description: Use ProjectMind to evaluate software changes with human-reviewed contracts and deterministic evidence.
---

# ProjectMind

Use ProjectMind to check whether a software change is supported by evidence. It does not replace human review, prove behavior omitted from the contract, or sandbox repository code.

## Workflow

1. Check availability with `projectmind doctor`. Install the published CLI with `pipx install projectmind-cli`, or use an isolated virtual environment with `python3 -m venv .venv` followed by `python -m pip install projectmind-cli`. The package is published on PyPI as `projectmind-cli` (0.1.0); the installed command is `projectmind`.
2. In the repository being evaluated, run `projectmind init` if it has no ProjectMind state, then run `projectmind quickstart`.
3. Review and complete `.projectmind/contract.toml`. Define the change's purpose, allowed paths, observable criteria, behavior to preserve, and open questions. Treat generated contracts as drafts, not approvals.
4. Use `projectmind contract check` to check the contract. Consult `projectmind --help` for the available approval and verification commands.
5. Only run repository tests, app commands, or modified code when the repository is trusted. ProjectMind executes them as the current user and is not a sandbox.
6. Report the resulting grade and gate, explain important findings, and identify skipped, incomplete, or unavailable checks as missing evidence rather than passes.

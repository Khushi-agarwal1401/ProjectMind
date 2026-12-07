"""Plain-language explanations used by every report surface."""

CATALOG = {
    "High": ("Strong evidence supports this change.", "Checks distinguished old from new code and reached changed lines.", "Review residual risks, then decide whether to merge."),
    "Medium": ("Some checks support this change, but evidence is incomplete.", "Coverage or fault detection missed the strong-evidence threshold.", "Add focused checks for uncovered behavior."),
    "Low": ("Available checks provide weak evidence.", "Checks may pass without detecting a changed-code defect.", "Add a check that fails on the old version and detects a changed-line fault."),
    "Broken": ("A check or regression failed on the new version.", "The change currently breaks an observed behavior.", "Fix the failure and rerun verification."),
    "Unverified": ("The change could not be verified.", "Required checks or measurements were unavailable.", "Add executable checks and rerun with the needed tools."),
    "PASS": ("The configured evidence gate passed.", "The contract is complete and its criteria have strong evidence.", "A human still decides whether to merge."),
    "REVIEW": ("Human review is required.", "Evidence is incomplete or findings remain open.", "Resolve findings or record an explicit acceptance."),
    "BLOCK": ("The change is blocked.", "A failure, regression, high-severity issue or tamper finding exists.", "Resolve the blocking evidence before approval."),
    "non_discriminating": ("This test passes before your change existed.", "It cannot show that the change works.", "Rewrite it to fail on the old code, or add a test that does."),
    "weak_discriminating": ("This test only fails because the new code is missing.", "An import failure does not prove the behavior itself.", "Add a behavioral assertion that fails on the old version."),
    "discriminating": ("This test fails on the old version and passes on the new version.", "It distinguishes the changed implementation from its baseline.", "Confirm it reaches changed lines and detects injected faults."),
    "unproven": ("No executable evidence proves this criterion.", "The requirement may be incomplete or broken.", "Add and run a check tagged for this criterion."),
    "weakly_proven": ("Only weak evidence supports this criterion.", "The available check does not reliably distinguish the new behavior.", "Add a discriminating check."),
    "proven": ("A discriminating check passed consistently.", "The criterion has direct evidence against the baseline.", "Review its linked evidence."),
    "broken": ("A covering check fails on the new version.", "The required behavior currently fails.", "Fix it and rerun the check."),
}

def explain(key: str) -> dict[str, str]:
    meaning, why, next_step = CATALOG.get(key, ("No catalog entry exists for this finding.", "Its meaning has not been specified.", "Inspect the raw evidence and report this missing explanation."))
    return {"meaning": meaning, "why_it_matters": why, "next_step": next_step}

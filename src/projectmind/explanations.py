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
    "scope_drift": ("Changed code is outside the approved paths.", "The contract does not account for this part of the change.", "Approve the path in the contract or remove the out-of-scope edit."),
    "SEC-1": ("Dynamic evaluation is used on a changed line.", "Untrusted input here could be executed as code.", "Remove dynamic evaluation or validate against a narrow, explicit allowlist."),
    "SEC-2": ("A shell command is built or run with shell interpretation.", "Untrusted command text could run additional programs.", "Pass an argv list with shell disabled and validate each argument."),
    "SEC-3": ("An unsafe deserializer is used on a changed line.", "Crafted input may execute code or construct unsafe objects.", "Use a safe deserializer and reject untrusted serialized objects."),
    "SEC-4": ("A credential-like literal appears in changed code.", "A real secret could be exposed in source control.", "Move credentials to an environment variable or secret store and rotate the exposed value."),
    "SEC-5": ("SQL appears to be assembled from formatted input.", "Input may change the meaning of the query.", "Use parameterized SQL placeholders."),
    "SEC-6": ("TLS verification is disabled.", "A connection could accept an impersonated server.", "Enable certificate verification and configure a trusted certificate if needed."),
    "maintainability": ("A changed function is long or complex.", "The number of paths makes defects harder to review.", "Split the function around clear behavior boundaries."),
    "test_weakened": ("A test was weakened or removed in the change.", "The suite may pass because expected behavior is no longer checked.", "Restore the assertion or explain the behavior change in the approved contract."),
    "behavior_changed": ("A base-version test fails against the new code.", "Existing behavior may have changed even if the new test passes.", "Review the failure and explicitly update the contract if the change is intended."),
    "check_tampered": ("A locked behavior check or its contract hash changed.", "The approved evidence definition may no longer match the check being run.", "Restore the locked file or approve the changed contract and create a new lock."),
    "new_dependency": ("A new package dependency is present.", "It may add maintenance, distribution or policy cost that the contract did not approve.", "Add the dependency to allowed_dependencies or remove it."),
    "unrequested_public_api": ("A new public symbol is not named by the contract or selected tests.", "It may broaden the change beyond the requested behavior.", "Remove it or add the symbol to the approved contract and checks."),
    "unused_new_code": ("New code has no detected callers.", "It may be dead code or an unfinished feature.", "Remove it or add a real caller and a check."),
    "overridden_existing_code": ("Existing code outside the approved paths was replaced or removed.", "A behavior the contract may expect to preserve could have been overwritten.", "Compare this location with the preserve list and explicitly approve intended changes."),
    "unknown_criterion_tag": ("A test tag names a criterion missing from the contract.", "The test cannot prove a behavior the approved requirements do not define.", "Correct the tag or add the missing criterion and approve a new contract version."),
    "duplicate_code": ("A changed function closely matches another function.", "Duplicated logic can drift and increase the cost of fixing defects.", "Reuse the existing function or explain why the implementation must differ."),
    "response_format_drift": ("A changed route uses a different response shape from the established pattern.", "Clients may receive inconsistent responses across routes.", "Match the established response envelope or document the intentional change."),
    "error_style_drift": ("A changed module raises a different exception style from the established pattern.", "Callers may need inconsistent error handling.", "Use the established exception style or document the intentional change."),
}

def explain(key: str) -> dict[str, str]:
    meaning, why, next_step = CATALOG.get(key, ("No catalog entry exists for this finding.", "Its meaning has not been specified.", "Inspect the raw evidence and report this missing explanation."))
    return {"meaning": meaning, "why_it_matters": why, "next_step": next_step}

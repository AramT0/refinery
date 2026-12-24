"""Decides the answer from the results alone, and writes it."""

READY = "READY"
NOT_READY = "NOT READY"
# Without tests, a branch is never called ready.
PASSED = "PASSED"
NOT_PASSED = "NOT PASSED"
COULD_NOT_CHECK = "COULD NOT CHECK"

def decide(branch, steps, gate=None, has_tests=True):
    """
    Returns (verdict, reason). steps: what ran on the combined copy.
    gate: SonarQube's answer, None when the project does not use it.
    has_tests: False for an analysis, which SonarQube alone decides.
    """

    bad = NOT_READY if has_tests else NOT_PASSED

    if branch.tree is None:
        return bad, f"The branch conflicts with {branch.main_name} in: {', '.join(branch.conflicts)}"

    # Never READY without a test that passed.
    failed = next((step for step in steps if not step.passed), None)

    if failed is None:
        if has_tests and not any(step.name == "test" for step in steps):
            return COULD_NOT_CHECK, "The tests did not run."

        if not has_tests and not gate:
            return COULD_NOT_CHECK, "SonarQube did not judge the code."

        if gate and not gate.passed:
            return bad, f"SonarQube's quality gate failed: {'; '.join(gate.problems)}."

        if not has_tests:
            return PASSED, (
                "SonarQube's quality gate passed for the new code. No tests ran, so this does not mean that the "
                "branch is ready to merge."
            )

        return READY, f"It merges with {branch.main_name} without conflicts, and every step passed."

    if failed.exit_code is None:
        return bad, f"The {failed.name} step was stopped after {failed.seconds} seconds."

    return bad, f"The {failed.name} step failed with exit code {failed.exit_code}."

def compare_with_main(main_name, steps, main_steps):
    """Whether main has the problem too. It never changes the verdict."""

    failed = steps[-1].name
    on_main = next((step for step in main_steps if not step.passed), None)

    if on_main is None:
        return f"The {failed} step passes on {main_name} alone, so the problem comes with this branch."

    if on_main.name == failed:
        return f"The {failed} step fails on {main_name} alone too. Compare both outputs: it may be the same problem."

    return f"{main_name} alone fails as well, at the {on_main.name} step."

def describe_step(step, title):
    result = "passed" if step.passed else "FAILED"

    return f"{title}{step.name}: {result} in {step.seconds} s: {step.command}"

def write_answer(verdict, reason, branch=None, steps=(), main_steps=(), notes=(), gate=None):
    lines = [verdict, reason]

    if steps:
        lines += ["", *(describe_step(step, "- ") for step in steps)]

    if gate:
        lines += [f"- SonarQube's quality gate: {'passed' if gate.passed else 'FAILED'}"]
        lines += [f"  - {issue}" for issue in gate.issues]
        notes = [*notes, *gate.notes]

    if notes:
        lines += ["", *(f"Note: {note}" for note in notes)]

    if branch:
        lines += ["", f"Checked: {branch.head[:12]} merged into {branch.main_name} ({branch.main[:12]})"]

    # The output of the tests is shown also when they passed: it says how
    # many there were.
    shown = [(step, "") for step in steps if step.name == "test" or not step.passed]
    shown += [(step, "main, ") for step in main_steps if not step.passed]

    for step, title in shown:
        lines += ["", f"--- {title}{step.name}: end of the output ---", step.output or "(no output)"]

    return "\n".join(lines)

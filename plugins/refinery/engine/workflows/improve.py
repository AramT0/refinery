"""
Improves a project: tests, analysis, fixes and checks, attempt by attempt.
improve_code runs the same workflow for a single file of the project.
"""

import logging
from pathlib import Path
from core.config import get_config
from core.parallel import run_parallel
from core.progress import report_progress
from services.file_manager import create_manifest, find_changed_files
from languages import get_language_by_key
from project.scanner import scan_files
from project.test_runs import explain_failure, prepare_sandbox, run_project_baseline, with_known_failures
from workflows.analyze import NOT_ANALYZED, run_project_analysis, scan_project, without_file_limit
from workflows.apply_changes import apply_project_changes
from workflows.candidates import create_candidate, select_passing_candidates
from workflows.feedback import get_retry_feedback
from workflows.results import create_project_result, create_review_payload, get_review_reason
from workflows.targets import choose_attempt_targets, choose_target

logger = logging.getLogger(__name__)

def check_files_analyzed(report, only):
    """
    Stops the run when SonarQube did not analyze the files it is about:
    without their issues there is nothing to fix or to compare with.
    """

    if report["coverage_problem"]:
        raise ValueError(report["coverage_problem"])

    missing = [path for path in only or () if path not in report["files"]]

    if missing:
        raise ValueError(f"{', '.join(missing)} cannot be improved. {NOT_ANALYZED}")

def check_named_files(only, project_files):
    not_source = [path for path in only if path not in project_files.source_files]

    if not_source:
        raise ValueError(
            "Not a source file of the project (a test file, excluded by the exclude setting, "
            f"or part of a folder with a project of its own): {', '.join(not_source)}"
        )

def improve_project(project_root, project_key, services, only=None, language=None):
    """
    Improves every failing source file of a project, or with only (a
    list of relative paths) just those files. Nothing is written: the
    tested changes are returned for the user's approval, as one set.
    When the user turned review_all_changes off, changes to files that
    existing tests cover are applied right away, those of one attempt
    together or not at all. Changes that rely on generated tests, and
    those of some languages (see Language.always_review), always wait.
    services: see core.services.Services.
    language: the key of a language; None chooses by the files.
    """

    logger.info("Starting project improvement workflow.")

    # Setup problems are reported before any test or scan runs.
    services.assistant.check_available()
    report_progress("Preparing the test sandbox.")
    config = get_config(project_root)
    scan = scan_files(project_root, config.get("exclude", []))
    target, other_files = choose_target(scan, only, language)
    config = prepare_sandbox(project_root, {**config, "target": target}, services.containers)

    if only is not None:
        # The file limit keeps whole-project runs affordable; a run on
        # named files only changes those, so it works in any repository.
        config = without_file_limit(config)

    project_files, graph = scan_project(project_root, config, scan)

    if only is not None:
        check_named_files(only, project_files)

    report_progress("Running the project's tests on the current code.")
    baseline = run_project_baseline(
        project_root,
        project_files,
        {},
        config["project_test_timeout"],
        config["sandbox"],
        config.get("allow_known_test_failures", True),
        services.containers
    )

    if not baseline["ok"]:
        logger.warning("Workflow stopped because baseline tests failed.")
        result = create_project_result("baseline_failed", config)
        result["failed_tests"] = baseline["failed_tests"]
        result["test_output"] = baseline["output"]
        result["hint"] = explain_failure(project_root, baseline["output"], target)
        result["other_language_files"] = other_files
        return result

    config = with_known_failures(
        config, baseline["known_failures"], baseline["passed_tests"], baseline.get("type_errors")
    )

    # Files that cannot be read are never targets (see select_target_files)
    # and are left out, so one of them does not stop the run (BUG-09).
    start_manifest = create_manifest(
        project_root,
        [path for path in project_files.source_files if path not in graph.unreadable_files]
    )

    report_progress("Analyzing the project with SonarQube.")
    initial_report = run_project_analysis(
        project_root,
        project_key,
        services.analyzer,
        config,
        project_files,
        graph
    )

    if not get_language_by_key(target).knows_syntax_errors:
        check_files_analyzed(initial_report, only)

    return ImprovementRun(
        project_root, project_key, services, config, only, other_files,
        project_files, graph, start_manifest, initial_report
    ).improve()

class ImprovementRun:
    """
    The attempts of one improvement, on a project whose tests pass and
    that was analyzed. Remembers what earlier attempts tried.
    """

    def __init__(
        self, project_root, project_key, services, config, only, other_files,
        project_files, graph, start_manifest, initial_report
    ):
        self.project_root = project_root
        self.project_key = project_key
        self.services = services
        self.config = config
        self.only = only
        self.other_files = other_files
        self.project_files = project_files
        self.graph = graph
        self.start_manifest = start_manifest
        self.initial_report = initial_report
        # The latest analysis; an applied change replaces it.
        self.report = initial_report

        self.details = {
            "attempt": 0,
            "rollbacks": 0,
            "rejected": [],
            "skipped": {},
            "test_origins": {},
            "backup_paths": []
        }
        # source path → (test path, test code), or None when generation failed
        self.generated_tests = {}
        # How many candidates were rejected before the previous attempt.
        self.rejected_before = 0
        # path -> issues sent with a change that was applied in this run
        self.attempted_issues = {}
        # path -> the end of the test output when its candidate failed alone
        self.test_outputs = {}
        # Tested changes that wait for the user's approval: path → code, and
        # the hashes of the files they were made from.
        self.proposed = {}
        self.proposed_from = {}

    def improve(self):
        """Returns the result of the whole run (see create_project_result)."""

        try:
            return self.run_attempts()
        except Exception as error:
            # Other errors are bugs; their details are only for the log.
            is_for_user = isinstance(error, (RuntimeError, ValueError, OSError))

            # Changes that are ready are not lost because a retry of another file failed.
            if self.proposed and is_for_user:
                logger.warning("The run stopped early: %s", error)
                return {**self.ask_for_review(), "stopped_early": str(error)}

            message = self.describe_changes_so_far()

            if message is None:
                raise

            reason = str(error) if is_for_user else f"Unexpected error ({type(error).__name__})."

            raise RuntimeError(f"{reason}\n{message}") from error

    def describe_changes_so_far(self):
        """What a run that fails now leaves behind, or None when no file is changed."""

        if not self.details["backup_paths"]:
            return None

        changed_files = find_changed_files(self.project_root, self.start_manifest)

        if not changed_files:
            return None

        backups = [Path(path).name for path in reversed(self.details["backup_paths"])]

        return (
            f"The run stopped, but these files were already changed and stay changed: {', '.join(changed_files)}. "
            f"To undo that, restore these backups in this order: {', '.join(backups)}."
        )

    def run_attempts(self):
        while not self.is_done() and self.details["attempt"] < self.config["max_attempts"]:
            result = self.run_attempt()

            if result is not None:
                return result

        if self.proposed:
            return self.ask_for_review()

        if not self.is_done():
            return self.finish("max_attempts_reached")

        return self.finish("already_passed" if self.details["attempt"] == 0 else "completed")

    def is_done(self):
        if self.only is None:
            return self.report["passed"]

        return all(self.report["files"][path]["passed"] for path in self.only)

    def finish(self, status):
        self.details["changed_files"] = find_changed_files(self.project_root, self.start_manifest)

        logger.info(
            "Project workflow finished. Status: %s | Score: %s -> %s | Attempts: %s/%s",
            status,
            self.initial_report["project_score"],
            self.report["project_score"],
            self.details["attempt"],
            self.config["max_attempts"]
        )

        result = create_project_result(status, self.config, self.initial_report, self.report, self.details)
        result["passed"] = self.is_done()
        result["other_language_files"] = self.other_files

        # None: nothing checks the types of this project, or the check failed.
        known_errors = self.config["sandbox"].get("known_type_errors")
        result["known_type_errors"] = None if known_errors is None else len(known_errors)

        return result

    def choose_targets(self):
        """
        The files of the next attempt. Once changes wait for approval, only
        the files whose fix was just refused: the user is asked once, about
        one set of changes that does not keep growing.
        """

        only = self.only
        skipped = {}

        if self.proposed:
            refused = {item["path"] for item in self.details["rejected"][self.rejected_before:]}
            only = refused - self.proposed.keys()
            # Choosing fills this in again, but only for these files.
            skipped = self.details["skipped"]

        targets = choose_attempt_targets(
            self.project_root, self.project_files, self.report, self.graph, self.config, self.services,
            self.details, self.generated_tests, only, self.attempted_issues
        )
        self.details["skipped"] = {**skipped, **self.details["skipped"]}

        return targets

    def run_attempt(self):
        """One round of fixes. Returns the run's result when it ends here, otherwise None."""

        targets = self.choose_targets()

        if not targets and self.proposed:
            return self.ask_for_review()

        if not targets:
            logger.warning("No failing file can be improved.")
            return self.finish("no_eligible_files")

        self.details["attempt"] += 1

        logger.info(
            "Starting project correction attempt %s/%s. Files: %s",
            self.details["attempt"],
            self.config["max_attempts"],
            targets
        )

        manifest = create_manifest(self.project_root, targets)
        candidates = self.test(self.propose(targets))

        if not candidates:
            logger.warning("No candidate passed validation in this attempt.")
            return None

        if self.proposed or get_review_reason(self.config, self.details, candidates) is not None:
            # A refused fix gets its next try before the user is asked.
            self.proposed.update(candidates)
            self.proposed_from.update({path: manifest[path] for path in candidates})
            return None

        return self.apply(candidates, manifest)

    def propose(self, targets):
        """Asks Claude to fix the targets. Returns {path: code} of the usable answers."""

        feedback = self.get_feedback(targets)

        report_progress(
            f"Attempt {self.details['attempt']}/{self.config['max_attempts']}: "
            f"asking Claude to fix {len(targets)} file(s)."
        )

        proposals = run_parallel(
            lambda path: create_candidate(
                self.project_root, path, self.report, self.graph, self.config,
                self.services.assistant, feedback[path]
            ),
            targets,
            self.config.get("max_parallel_llm_calls", 1)
        )
        candidates = {}

        for path, (candidate_code, reason) in zip(targets, proposals):
            if reason is not None:
                self.details["rejected"].append({"path": path, "reason": reason})
            else:
                candidates[path] = candidate_code

            # Claude kept the file as it is: its issues cannot be fixed
            # without changing behavior, so the file is not asked again.
            if reason == "unchanged":
                self.attempted_issues[path] = self.report["files"][path]["issues"]

        return candidates

    def get_feedback(self, targets):
        """
        {path: what Claude is told about its previous try, or None}. A
        file rejected in the previous attempt is told why.
        """

        rejected = self.details["rejected"]
        last_rejected = {item["path"] for item in rejected[self.rejected_before:]}
        self.rejected_before = len(rejected)

        return {
            path: get_retry_feedback(path, rejected, self.test_outputs) if path in last_rejected else None
            for path in targets
        }

    def get_generated_test_code(self):
        """{test path: code} of the tests generated in this run."""

        return dict(test for test in self.generated_tests.values() if test is not None)

    def test(self, candidates):
        """The candidates that pass the project's and the generated tests together, with the proposed changes."""

        if not candidates:
            return candidates

        report_progress(f"Testing {len(candidates)} proposed change(s) in the sandbox.")

        return select_passing_candidates(
            self.project_root,
            self.project_files,
            candidates,
            self.config,
            self.services.containers,
            self.details["rejected"],
            {**self.get_generated_test_code(), **self.proposed},
            self.test_outputs
        )

    def ask_for_review(self):
        reason = get_review_reason(self.config, self.details, self.proposed)
        logger.info("User review required: %s", reason)

        return {
            **self.finish("review_required"),
            "review_reason": reason,
            **create_review_payload(
                self.project_root, self.project_key, self.proposed, self.proposed_from, self.generated_tests
            )
        }

    def apply(self, candidates, manifest):
        """Applies the candidates. Returns the run's result when it has to stop, otherwise None."""

        issues_sent = {path: self.report["files"][path]["issues"] for path in candidates}

        status, self.report, backup_path = apply_project_changes(
            self.project_root,
            self.project_key,
            candidates,
            manifest,
            self.report,
            self.services.analyzer,
            self.config
        )

        if backup_path is not None:
            self.details["backup_paths"].append(backup_path)

        if status == "source_changed":
            return self.finish("source_changed")

        if status == "rolled_back":
            self.details["rollbacks"] += 1
            # The next attempt tells Claude why its change was undone.
            self.details["rejected"] += [{"path": path, "reason": "score_worse"} for path in sorted(candidates)]
        else:
            self.attempted_issues.update(issues_sent)

        self.project_files, self.graph = scan_project(self.project_root, self.config)

        return None

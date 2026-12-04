import os
import logging
import tempfile
from pathlib import Path
from config import get_config, get_sonar_properties
from validation import validate_test_code
from file_manager import (
    read_source_code,
    write_source_code,
    calculate_code_hash
)
from analysis import run_analysis
from improvement import (
    run_baseline_tests,
    validate_candidate,
    apply_and_analyze
)

logger = logging.getLogger(__name__)

def apply_approved_code(
    proposed_code,
    generated_tests,
    original_code_hash,
    source_file_path,
    project_key,
    project_root
):
    logger.info("Starting approved code application.")

    config = get_config()
    properties = get_sonar_properties()

    source_code = read_source_code(source_file_path)

    if calculate_code_hash(source_code) != original_code_hash:
        logger.warning("Source code has changed since review.")

        return {
            "status": "source_changed",
            "applied": False
        }

    module_name = Path(source_file_path).stem

    if not validate_test_code(generated_tests, module_name):
        return {
            "status": "invalid_tests",
            "applied": False
        }

    with tempfile.TemporaryDirectory() as temp_dir:

        test_file_path = os.path.join(
            temp_dir,
            "test_approved.py"
        )

        write_source_code(test_file_path, generated_tests)

        if not run_baseline_tests(
            source_code,
            source_file_path,
            test_file_path,
            config
        ):
            return {
                "status": "baseline_failed",
                "applied": False
            }

        validation_status = validate_candidate(
            proposed_code,
            source_file_path,
            test_file_path,
            config
        )

        if validation_status != "validated":
            return {
                "status": validation_status,
                "applied": False
            }

        report = run_analysis(
            source_file_path,
            project_key,
            project_root,
            properties,
            config
        )

        initial_score = report["score"]

        status, final_report = apply_and_analyze(
            proposed_code,
            original_code_hash,
            report,
            source_file_path,
            project_key,
            project_root,
            properties,
            config
        )

        if status == "source_changed":
            return {
                "status": status,
                "applied": False
            }

        return {
            "status": status,
            "applied": status == "completed",
            "initial_score": initial_score,
            "final_score": final_report["score"],
            "passed": final_report["passed"],
            "report": final_report
        }
import json
import logging
from pathlib import Path
from datetime import datetime
from config import ENGINE_ROOT

logger = logging.getLogger(__name__)

def create_report(issues, score, total_penalty, severity_counts, issue_reports, threshold):
    final_report = {
        "total_issues": len(issues),
        "score": score,
        "threshold": threshold,
        "passed": score >= threshold,
        "total_penalty": total_penalty,
        "severity_counts": severity_counts,
        "issues": issue_reports
    } 
    return final_report

def save_report(
    final_report,
    project_key,
    project_root,
    source_file_path,
    report_dir
):

    root_path = Path(project_root).resolve()
    source_path = Path(source_file_path).resolve()

    if not source_path.is_relative_to(root_path):
        raise ValueError("Source file is outside the project directory.")

    relative_path = source_path.relative_to(root_path)

    project_folder = get_project_folder_name(project_key)

    target_dir = (
        ENGINE_ROOT
        / report_dir
        / project_folder
        / relative_path
    )

    target_dir.mkdir(parents=True, exist_ok=True)

    report_content = json.dumps(
        final_report,
        indent=4,
        sort_keys=True,
        ensure_ascii=False
    )

    for existing_report in sorted(target_dir.glob("*.json")):

        if not existing_report.is_file():
            continue

        existing_content = existing_report.read_text(
            encoding="utf-8"
        )

        if existing_content == report_content:

            logger.info(
                "Existing report reused: %s",
                existing_report
            )

            return str(existing_report)

    score = final_report["score"]

    timestamp = datetime.now().strftime("%Y%m%d_%H%M")

    report_name = f"score_{score}.{timestamp}"

    report_path = target_dir / f"{report_name}.json"

    counter = 1

    while report_path.exists():

        report_path = target_dir / f"{report_name}_{counter}.json"

        counter += 1

    report_path.write_text(
        report_content,
        encoding="utf-8"
    )

    logger.info("Analysis report saved to: %s", report_path)

    return str(report_path)

def get_project_folder_name(project_key: str) -> str:

    safe_characters = "abcdefghijklmnopqrstuvwxyz0123456789_-"

    folder_name = ""

    for character in project_key:

        if character in safe_characters:
            folder_name += character

        else:
            folder_name += f"%{ord(character):02X}"

    reserved_names = {
        "con", "prn", "aux", "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10))
    }

    if folder_name.lower() in reserved_names:
        folder_name = f"%{ord(folder_name[0]):02X}" + folder_name[1:]

    if not folder_name or len(folder_name) > 255:
        raise ValueError("Invalid project folder name length.")

    return folder_name
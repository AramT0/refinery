"""
Proposals waiting for the user's approval.

improve_code and improve_project save every review_required proposal in
<data folder>/reviews/<review_id>.json. The apply tools take only the
review_id and read the proposal from there, so the code that is applied
is exactly the code the engine proposed: it never travels back through
the conversation, where it could be changed or mixed up.

This is not a defense against someone who can already write files in
the data folder.
"""

import json
import os
import re
import secrets
from pathlib import Path
from core.config import get_data_dir

REVIEW_DIR = "reviews"
REVIEW_ID_PATTERN = re.compile(r"[0-9a-f]{32}")

def normalize_path(path):
    return os.path.normcase(str(Path(path).resolve()))

def get_review_path(review_id):
    return get_data_dir() / REVIEW_DIR / f"{review_id}.json"

def save_review(kind, project_root, proposal):
    """Stores a proposal and returns its review_id."""

    review_id = secrets.token_hex(16)
    review_path = get_review_path(review_id)
    review_path.parent.mkdir(parents=True, exist_ok=True)

    content = {**proposal, "kind": kind, "project_root": normalize_path(project_root)}
    review_path.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")

    return review_id

def load_review(review_id, kind, project_root):
    """
    The saved proposal, or None when review_id is unknown or belongs to
    another kind of review or another project.
    """

    # review_id comes from the MCP client and becomes part of a file name.
    if not isinstance(review_id, str) or not REVIEW_ID_PATTERN.fullmatch(review_id):
        return None

    try:
        proposal = json.loads(get_review_path(review_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

    if proposal.get("kind") != kind or proposal.get("project_root") != normalize_path(project_root):
        return None

    return proposal

def delete_review(review_id):
    # shortcut: reviews that are never applied stay in the data folder; add
    # an expiry if the folder grows noticeably.
    get_review_path(review_id).unlink(missing_ok=True)

def mark_review_applied(review_id, result):
    """
    Remembers that a review's changes were written, with their result,
    before anything optional runs after them (TX-04). Applying the same
    review_id again then returns this result instead of writing again.
    """

    review_path = get_review_path(review_id)
    content = json.loads(review_path.read_text(encoding="utf-8"))
    content["applied_result"] = result

    temporary_path = review_path.with_name(f".{review_path.name}.{secrets.token_hex(8)}.tmp")

    try:
        temporary_path.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary_path, review_path)
    finally:
        temporary_path.unlink(missing_ok=True)

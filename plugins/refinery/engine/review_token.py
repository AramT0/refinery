"""
Review ids bind an approval to the exact proposal the user reviewed.

improve_code and improve_project return a review_id with every
review_required result: an HMAC of the proposal, made with a key that
only this machine has (<data folder>/review.key). The apply tools only
accept a payload whose review_id matches it, so a proposal that was
changed, mixed up with another one or written by hand on the way back
is refused instead of applied.

This protects the payload in transit through the conversation. It is
not a defense against someone who can already read files in the data
folder.
"""

import hashlib
import hmac
import json
import logging
import os
import secrets
from pathlib import Path
from config import get_data_dir

logger = logging.getLogger(__name__)

KEY_FILE_NAME = "review.key"
KEY_BYTES = 32

def get_review_key():
    key_path = get_data_dir() / KEY_FILE_NAME

    if key_path.is_file():
        key = key_path.read_bytes()

        if len(key) >= KEY_BYTES:
            return key

        logger.warning("Review key is too short; creating a new one.")

    key_path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(KEY_BYTES)

    # Readable by the owner only; on Windows the user profile folder
    # already restricts access.
    descriptor = os.open(key_path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)

    with os.fdopen(descriptor, "wb") as file:
        file.write(key)

    return key

def normalize_path(path):
    return os.path.normcase(str(Path(path).resolve()))

def canonical_bytes(content):
    return json.dumps(
        content,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":")
    ).encode("utf-8")

def sign(content):
    return hmac.new(get_review_key(), canonical_bytes(content), hashlib.sha256).hexdigest()

def file_review_content(proposed_code, generated_tests, original_code_hash, source_file_path, project_key, project_root):
    return {
        "kind": "file",
        "proposed_code": proposed_code,
        "generated_tests": generated_tests,
        "original_code_hash": original_code_hash,
        "source_file_path": normalize_path(source_file_path),
        "project_key": project_key,
        "project_root": normalize_path(project_root)
    }

def project_review_content(changes, generated_tests, project_key, project_root):
    # Sorted, so the order Claude passes the lists back in does not matter.
    return {
        "kind": "project",
        "changes": sorted(
            [change.get("path"), change.get("proposed_code"), change.get("original_hash")]
            for change in changes
        ),
        "generated_tests": sorted(
            [test.get("path"), test.get("code")]
            for test in generated_tests
        ),
        "project_key": project_key,
        "project_root": normalize_path(project_root)
    }

def create_file_review_id(*args):
    return sign(file_review_content(*args))

def create_project_review_id(*args):
    return sign(project_review_content(*args))

def is_valid_review_id(review_id, content):
    if not isinstance(review_id, str) or not review_id:
        return False

    return hmac.compare_digest(review_id, sign(content))

def is_valid_file_review(review_id, *args):
    return is_valid_review_id(review_id, file_review_content(*args))

def is_valid_project_review(review_id, changes, generated_tests, project_key, project_root):
    try:
        content = project_review_content(changes, generated_tests, project_key, project_root)
    except (AttributeError, TypeError):
        # Malformed entries are reported by the payload check.
        return False

    return is_valid_review_id(review_id, content)

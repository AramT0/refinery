from datetime import datetime
from unittest.mock import patch
import os
from pathlib import Path
import pytest

def write_files(project_root, contents):
    """Writes changes the way an improvement run does."""

    from services.file_manager import prepare_project_files, write_prepared_files

    return write_prepared_files(project_root, prepare_project_files(project_root, contents))


def test_line_endings_preserved_on_write(tmp_path):

    from services.file_manager import read_source_code, write_source_code

    source = tmp_path / "example.py"

    write_source_code(str(source), "x = 1\ny = 2\n")

    assert source.read_bytes() == b"x = 1\ny = 2\n"
    assert read_source_code(str(source)) == "x = 1\ny = 2\n"


def test_match_crlf_line_endings():

    from services.file_manager import match_line_endings

    assert match_line_endings("x = 1\ny = 2\n", "a = 1\r\n") == "x = 1\r\ny = 2\r\n"
    assert match_line_endings("x = 1\r\ny = 2\r\n", "a = 1\n") == "x = 1\ny = 2\n"


def create_project_files(root):
    from services.file_manager import write_source_code

    files = {
        "shop/cart.py": "def total():\n    return 1\n",
        "shop/pricing.py": "RATE = 0.2\r\n"
    }

    for relative_path, content in files.items():
        file_path = root / relative_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        write_source_code(str(file_path), content)

    return sorted(files)


def test_manifest_detects_changes(tmp_path):
    from services.file_manager import create_manifest, find_changed_files

    paths = create_project_files(tmp_path)
    manifest = create_manifest(tmp_path, paths)

    assert find_changed_files(tmp_path, manifest) == []

    (tmp_path / "shop/cart.py").write_text("changed\n", encoding="utf-8")
    (tmp_path / "shop/pricing.py").unlink()

    assert find_changed_files(tmp_path, manifest) == ["shop/cart.py", "shop/pricing.py"]


def test_paths_outside_project_rejected(tmp_path):
    from services.file_manager import resolve_project_path

    with pytest.raises(ValueError, match="outside the project"):
        resolve_project_path(tmp_path, "../outside.py")

    with pytest.raises(ValueError, match="outside the project"):
        resolve_project_path(tmp_path, str(tmp_path.parent / "outside.py"))


def test_backup_set_and_restore(tmp_path):
    from services.file_manager import (
        create_backup_set,
        restore_backup_set
    )

    project_root = tmp_path / "project"
    paths = create_project_files(project_root)
    original_bytes = {path: (project_root / path).read_bytes() for path in paths}

    backup_set = Path(create_backup_set(project_root, paths, 85))

    assert backup_set.parent == project_root.resolve() / ".refinery" / "backups"
    assert backup_set.name.startswith("score_85.")
    assert (backup_set / "manifest.json").is_file()
    assert (backup_set / "shop/cart.py").read_bytes() == original_bytes["shop/cart.py"]

    write_files(project_root, {
        "shop/cart.py": "def total():\n    return 2\n",
        "shop/pricing.py": "RATE = 0.3\n"
    })

    # The CRLF file keeps its line endings.
    assert (project_root / "shop/pricing.py").read_bytes() == b"RATE = 0.3\r\n"

    restore_backup_set(backup_set, project_root)

    for path in paths:
        assert (project_root / path).read_bytes() == original_bytes[path]

    # No temporary files are left behind.
    assert sorted(p.name for p in (project_root / "shop").iterdir()) == ["cart.py", "pricing.py"]


def test_backup_set_name_collision(tmp_path):
    from services.file_manager import create_backup_set

    project_root = tmp_path / "project"
    paths = create_project_files(project_root)

    # A fixed time: the real clock could move to the next second in between.
    with patch("services.file_manager.datetime") as clock:
        clock.now.return_value = datetime(2026, 1, 1, 12, 0, 0)
        first = create_backup_set(project_root, paths, 85)
        second = create_backup_set(project_root, paths, 85)

    assert first != second
    assert second.endswith("_1")


def test_writing_requires_existing_files(tmp_path):
    create_project_files(tmp_path)

    with pytest.raises(FileNotFoundError, match="shop/new.py"):
        write_files(tmp_path, {
            "shop/cart.py": "x = 1\n",
            "shop/new.py": "x = 2\n"
        })

    # Nothing is written when one of the files is missing.
    assert (tmp_path / "shop/cart.py").read_text(encoding="utf-8") == "def total():\n    return 1\n"


# ---------------------------------------------------------------------
# Encodings
# ---------------------------------------------------------------------

def test_bom_file_keeps_its_bom(tmp_path):
    from services.file_manager import read_source_code

    path = tmp_path / "bom.py"
    path.write_bytes(b"\xef\xbb\xbfx = '\xc3\xa7'\r\n")

    assert read_source_code(path) == "x = '\u00e7'\r\n"

    write_files(tmp_path, {path.name: "y = '\u00e7'\r\n"})

    assert path.read_bytes() == b"\xef\xbb\xbfy = '\xc3\xa7'\r\n"

def test_coding_declaration_is_used(tmp_path):
    from services.file_manager import read_source_code

    path = tmp_path / "latin.py"
    path.write_bytes(b"# -*- coding: latin-1 -*-\nname = '\xe7'\n")

    assert read_source_code(path) == "# -*- coding: latin-1 -*-\nname = '\u00e7'\n"

    write_files(tmp_path, {path.name: "# -*- coding: latin-1 -*-\nname = '\u00e7a'\n"})

    assert path.read_bytes() == b"# -*- coding: latin-1 -*-\nname = '\xe7a'\n"

def test_undecodable_file_raises_clear_error(tmp_path):
    from services.file_manager import read_source_code, SourceEncodingError

    path = tmp_path / "broken.py"
    path.write_bytes(b"name = '\xe7'\n")

    with pytest.raises(SourceEncodingError, match="Save it as UTF-8"):
        read_source_code(path)

def test_unencodable_change_writes_nothing(tmp_path):
    from services.file_manager import SourceEncodingError

    (tmp_path / "a.py").write_text("a = 1\n", encoding="utf-8")
    latin = tmp_path / "b.py"
    latin.write_bytes(b"# coding: latin-1\nb = 1\n")

    with pytest.raises(SourceEncodingError):
        write_files(tmp_path, {
            "a.py": "a = 2\n",
            "b.py": "# coding: latin-1\nb = '\u4e2d'\n"
        })

    # The first file is not written either.
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "a = 1\n"

@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_writing_keeps_mode(tmp_path):
    path = tmp_path / "script.py"
    path.write_text("x = 1\n", encoding="utf-8")
    os.chmod(path, 0o755)

    write_files(tmp_path, {path.name: "x = 2\n"})

    assert os.stat(path).st_mode & 0o777 == 0o755

@pytest.mark.parametrize("reference, expected", [
    ("a\r\nb\nc\n", "x\ny\n"),
    ("a\nb\r\nc\r\n", "x\r\ny\r\n"),
    ("a\r\nb\n", "x\r\ny\r\n"),
    ("a", "x\ny\n"),
])
def test_mixed_line_endings_follow_the_majority(reference, expected):
    from services.file_manager import match_line_endings

    assert match_line_endings("x\ny\n", reference) == expected

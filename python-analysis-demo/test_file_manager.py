import os
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
import pytest

from file_manager import create_backup_file, restore_backup


def single_file_backups(project_root):
    # v1.0 backups live in the data folder (see conftest.py), under the
    # project folder name when no project key is given.
    return project_root / "data" / "backups" / project_root.name / "files"


def test_create_backup(tmp_path):

    source = tmp_path / "example.py"

    source.write_text("x = 10", encoding="utf-8")

    backup = Path(
        create_backup_file(str(source), str(tmp_path), 98)
    )

    assert backup.exists()
    assert backup.parent == single_file_backups(tmp_path)
    assert backup.read_bytes() == source.read_bytes()
    assert ".score_98." in backup.name


def test_duplicate_backup(tmp_path):

    source = tmp_path / "example.py"

    source.write_text("x = 10", encoding="utf-8")

    first_backup = create_backup_file(
        str(source), str(tmp_path), 98
    )

    second_backup = create_backup_file(
        str(source), str(tmp_path), 98
    )

    assert first_backup == second_backup

    backups = list((single_file_backups(tmp_path)).glob("*.bak"))

    assert len(backups) == 1


def test_different_content_backup(tmp_path):

    source = tmp_path / "example.py"

    source.write_text("x = 10", encoding="utf-8")

    first_backup = create_backup_file(
        str(source), str(tmp_path), 98
    )

    source.write_text("x = 20", encoding="utf-8")

    second_backup = create_backup_file(
        str(source), str(tmp_path), 98
    )

    assert first_backup != second_backup

    backups = list((single_file_backups(tmp_path)).glob("*.bak"))

    assert len(backups) == 2


def test_backup_name_collision(tmp_path):

    source = tmp_path / "example.py"

    with patch("file_manager.datetime") as mock_datetime:

        mock_datetime.now.return_value = datetime(
            2026, 12, 2, 10, 30
        )

        source.write_text("x = 10", encoding="utf-8")

        first_backup = Path(
            create_backup_file(str(source), str(tmp_path), 98)
        )

        source.write_text("x = 20", encoding="utf-8")

        second_backup = Path(
            create_backup_file(str(source), str(tmp_path), 98)
        )

    assert first_backup.name == (
        "example.py.score_98.20261202_1030.bak"
    )

    assert second_backup.name == (
        "example.py.score_98.20261202_1030_1.bak"
    )


def test_restore_backup(tmp_path):

    source = tmp_path / "example.py"

    original_content = "x = 10"

    source.write_text(original_content, encoding="utf-8")

    backup = create_backup_file(
        str(source), str(tmp_path), 98
    )

    source.write_text("x = 20", encoding="utf-8")

    restore_backup(backup, str(source))

    assert source.read_text(encoding="utf-8") == original_content

def test_nested_source_backup(tmp_path):

    source_dir = tmp_path / "utils"
    source_dir.mkdir()

    source = source_dir / "helper.py"
    source.write_text("x = 10", encoding="utf-8")

    backup = Path(
        create_backup_file(str(source), str(tmp_path), 98)
    )

    assert backup.exists()
    assert backup.parent == single_file_backups(tmp_path) / "utils"
    assert backup.read_bytes() == source.read_bytes()

def test_source_outside_project(tmp_path):

    project_root = tmp_path / "project"
    project_root.mkdir()

    source = tmp_path / "outside.py"
    source.write_text("x = 10", encoding="utf-8")

    with pytest.raises(
        ValueError,
        match="Source file is outside the project directory."
    ):
        create_backup_file(
            str(source), str(project_root), 98
        )

    assert not (project_root / "backups").exists()
    assert not single_file_backups(tmp_path).exists()

def test_same_filename_backup(tmp_path):

    frontend = tmp_path / "frontend"
    backend = tmp_path / "backend"

    frontend.mkdir()
    backend.mkdir()

    first_source = frontend / "utils.py"
    second_source = backend / "utils.py"

    first_source.write_text("x = 10", encoding="utf-8")
    second_source.write_text("x = 10", encoding="utf-8")

    first_backup = Path(
        create_backup_file(
            str(first_source), str(tmp_path), 98
        )
    )

    second_backup = Path(
        create_backup_file(
            str(second_source), str(tmp_path), 98
        )
    )

    assert first_backup.exists()
    assert second_backup.exists()

    assert first_backup != second_backup

    assert first_backup.parent == (
        single_file_backups(tmp_path) / "frontend"
    )

    assert second_backup.parent == (
        single_file_backups(tmp_path) / "backend"
    )

    assert first_backup.read_bytes() == second_backup.read_bytes()

    backups = list(
        (single_file_backups(tmp_path)).rglob("*.bak")
    )

    assert len(backups) == 2

def test_line_endings_preserved_on_write(tmp_path):

    from file_manager import read_source_code, write_source_code

    source = tmp_path / "example.py"

    write_source_code(str(source), "x = 1\ny = 2\n")

    assert source.read_bytes() == b"x = 1\ny = 2\n"
    assert read_source_code(str(source)) == "x = 1\ny = 2\n"


def test_match_crlf_line_endings():

    from file_manager import match_line_endings

    assert match_line_endings("x = 1\ny = 2\n", "a = 1\r\n") == "x = 1\r\ny = 2\r\n"
    assert match_line_endings("x = 1\r\ny = 2\r\n", "a = 1\n") == "x = 1\ny = 2\n"


# ---------------------------------------------------------------------
# Project files (v2.0)
# ---------------------------------------------------------------------

def create_project_files(root):
    from file_manager import write_source_code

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
    from file_manager import create_manifest, find_changed_files

    paths = create_project_files(tmp_path)
    manifest = create_manifest(tmp_path, paths)

    assert find_changed_files(tmp_path, manifest) == []

    (tmp_path / "shop/cart.py").write_text("changed\n", encoding="utf-8")
    (tmp_path / "shop/pricing.py").unlink()

    assert find_changed_files(tmp_path, manifest) == ["shop/cart.py", "shop/pricing.py"]


def test_paths_outside_project_rejected(tmp_path):
    from file_manager import resolve_project_path

    with pytest.raises(ValueError, match="outside the project"):
        resolve_project_path(tmp_path, "../outside.py")

    with pytest.raises(ValueError, match="outside the project"):
        resolve_project_path(tmp_path, str(tmp_path.parent / "outside.py"))


def test_backup_set_and_restore(tmp_path):
    from file_manager import (
        create_backup_set,
        restore_backup_set,
        write_project_files
    )

    project_root = tmp_path / "project"
    paths = create_project_files(project_root)
    original_bytes = {path: (project_root / path).read_bytes() for path in paths}

    with patch("file_manager.get_data_dir", return_value=tmp_path / "engine"):
        backup_set = Path(create_backup_set(project_root, "shop", paths, 85))

        assert backup_set.parent == tmp_path / "engine" / "backups" / "shop"
        assert backup_set.name.startswith("score_85.")
        assert (backup_set / "manifest.json").is_file()
        assert (backup_set / "shop/cart.py").read_bytes() == original_bytes["shop/cart.py"]

        write_project_files(project_root, {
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
    from file_manager import create_backup_set

    project_root = tmp_path / "project"
    paths = create_project_files(project_root)

    with patch("file_manager.get_data_dir", return_value=tmp_path / "engine"):
        first = create_backup_set(project_root, "shop", paths, 85)
        second = create_backup_set(project_root, "shop", paths, 85)

    assert first != second
    assert second.endswith("_1")


def test_write_project_files_requires_existing_files(tmp_path):
    from file_manager import write_project_files

    create_project_files(tmp_path)

    with pytest.raises(FileNotFoundError, match="shop/new.py"):
        write_project_files(tmp_path, {
            "shop/cart.py": "x = 1\n",
            "shop/new.py": "x = 2\n"
        })

    # Nothing is written when one of the files is missing.
    assert (tmp_path / "shop/cart.py").read_text(encoding="utf-8") == "def total():\n    return 1\n"


# ---------------------------------------------------------------------
# Encodings
# ---------------------------------------------------------------------

def test_bom_file_keeps_its_bom(tmp_path):
    from file_manager import read_source_code, replace_file

    path = tmp_path / "bom.py"
    path.write_bytes(b"\xef\xbb\xbfx = '\xc3\xa7'\r\n")

    assert read_source_code(path) == "x = '\u00e7'\r\n"

    replace_file(path, content="y = '\u00e7'\r\n")

    assert path.read_bytes() == b"\xef\xbb\xbfy = '\xc3\xa7'\r\n"

def test_coding_declaration_is_used(tmp_path):
    from file_manager import read_source_code, replace_file

    path = tmp_path / "latin.py"
    path.write_bytes(b"# -*- coding: latin-1 -*-\nname = '\xe7'\n")

    assert read_source_code(path) == "# -*- coding: latin-1 -*-\nname = '\u00e7'\n"

    replace_file(path, content="# -*- coding: latin-1 -*-\nname = '\u00e7a'\n")

    assert path.read_bytes() == b"# -*- coding: latin-1 -*-\nname = '\xe7a'\n"

def test_undecodable_file_raises_clear_error(tmp_path):
    from file_manager import read_source_code, SourceEncodingError

    path = tmp_path / "broken.py"
    path.write_bytes(b"name = '\xe7'\n")

    with pytest.raises(SourceEncodingError, match="Save it as UTF-8"):
        read_source_code(path)

def test_unencodable_change_writes_nothing(tmp_path):
    from file_manager import write_project_files, SourceEncodingError

    (tmp_path / "a.py").write_text("a = 1\n", encoding="utf-8")
    latin = tmp_path / "b.py"
    latin.write_bytes(b"# coding: latin-1\nb = 1\n")

    with pytest.raises(SourceEncodingError):
        write_project_files(tmp_path, {
            "a.py": "a = 2\n",
            "b.py": "# coding: latin-1\nb = '\u4e2d'\n"
        })

    # The first file is not written either.
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "a = 1\n"

@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_replace_file_keeps_mode(tmp_path):
    from file_manager import replace_file

    path = tmp_path / "script.py"
    path.write_text("x = 1\n", encoding="utf-8")
    os.chmod(path, 0o755)

    replace_file(path, content="x = 2\n")

    assert os.stat(path).st_mode & 0o777 == 0o755

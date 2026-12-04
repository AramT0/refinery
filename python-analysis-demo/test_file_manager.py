from datetime import datetime
from pathlib import Path
from unittest.mock import patch
import pytest

from file_manager import create_backup_file, restore_backup


def test_create_backup(tmp_path):

    source = tmp_path / "example.py"

    source.write_text("x = 10", encoding="utf-8")

    backup = Path(
        create_backup_file(str(source), str(tmp_path), 98)
    )

    assert backup.exists()
    assert backup.parent == tmp_path / "backups"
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

    backups = list((tmp_path / "backups").glob("*.bak"))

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

    backups = list((tmp_path / "backups").glob("*.bak"))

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
    assert backup.parent == tmp_path / "backups" / "utils"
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
        tmp_path / "backups" / "frontend"
    )

    assert second_backup.parent == (
        tmp_path / "backups" / "backend"
    )

    assert first_backup.read_bytes() == second_backup.read_bytes()

    backups = list(
        (tmp_path / "backups").rglob("*.bak")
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

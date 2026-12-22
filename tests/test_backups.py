import pytest
from workflows.backups import BackupError, list_backups, restore_backup
from services.file_manager import create_backup_set

def write(root, relative_path, content):
    path = root / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="")
    return path

@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    write(root, "shop/cart.py", "original cart\n")
    write(root, "shop/pricing.py", "original pricing\n")
    return root

def test_project_backup_round_trip(project):
    backup = create_backup_set(project, ["shop/cart.py", "shop/pricing.py"], score=80)
    write(project, "shop/cart.py", "changed cart\n")
    write(project, "shop/pricing.py", "changed pricing\n")

    backups = list_backups(project)

    assert len(backups) == 1
    assert backups[0]["score"] == 80
    assert backups[0]["files"] == ["shop/cart.py", "shop/pricing.py"]

    result = restore_backup(str(project), backups[0]["backup_id"])

    assert result["status"] == "restored"
    assert (project / "shop/cart.py").read_text(encoding="utf-8") == "original cart\n"

    # The restore can be undone with the safety backup.
    undo = restore_backup(str(project), result["safety_backup_id"])

    assert undo["status"] == "restored"
    assert (project / "shop/cart.py").read_text(encoding="utf-8") == "changed cart\n"
    assert backup

def test_backups_live_in_the_project_and_stay_out_of_git(project):
    create_backup_set(project, ["shop/cart.py"], score=80)

    data_dir = project / ".refinery"

    assert (data_dir / "backups").is_dir()
    assert (data_dir / ".gitignore").read_text(encoding="utf-8").splitlines()[-1] == "*"

def test_no_backups(project):
    assert list_backups(project) == []

@pytest.mark.parametrize("backup_id", ["../other", "..", "", "C:/Windows", "/etc/passwd", "missing"])
def test_backup_id_must_stay_inside_project_backups(project, backup_id):
    create_backup_set(project, ["shop/cart.py"], score=80)

    with pytest.raises(BackupError):
        restore_backup(str(project), backup_id)

def test_other_project_has_its_own_backups(project, tmp_path):
    create_backup_set(project, ["shop/cart.py"], score=80)
    other = tmp_path / "other"
    write(other, "shop/cart.py", "other cart\n")

    backup_id = list_backups(project)[0]["backup_id"]

    assert list_backups(other) == []

    with pytest.raises(BackupError, match="not found"):
        restore_backup(str(other), backup_id)

    assert (other / "shop/cart.py").read_text(encoding="utf-8") == "other cart\n"


# ---------------------------------------------------------------------
# A damaged backup changes nothing (TX-03)
# ---------------------------------------------------------------------

from pathlib import Path
from unittest.mock import patch
from services.file_manager import BackupIntegrityError

@pytest.mark.parametrize("damage", [
    lambda backup: (backup / "shop/pricing.py").unlink(),
    lambda backup: (backup / "shop/pricing.py").write_text("x = 9\n", encoding="utf-8", newline=""),
    lambda backup: (backup / "shop/pricing.py").write_bytes(b"\xef\xbb\xbfx = 1\n"),
    lambda backup: (backup / "manifest.json").write_text("not json", encoding="utf-8"),
])
def test_damaged_backup_restores_nothing(project, damage):
    write(project, "shop/cart.py", "x = 1\n")
    write(project, "shop/pricing.py", "x = 1\n")
    backup = Path(create_backup_set(project, ["shop/cart.py", "shop/pricing.py"]))
    write(project, "shop/cart.py", "x = 2\n")
    write(project, "shop/pricing.py", "x = 2\n")

    damage(backup)

    with pytest.raises(BackupIntegrityError, match="Nothing was restored|nothing was restored"):
        restore_backup(str(project), backup.name)

    assert (project / "shop/cart.py").read_text(encoding="utf-8") == "x = 2\n"
    assert (project / "shop/pricing.py").read_text(encoding="utf-8") == "x = 2\n"

def test_failed_write_puts_back_the_files_already_written(project):
    from services import file_manager

    backup = Path(create_backup_set(project, ["shop/cart.py", "shop/pricing.py"]))
    write(project, "shop/cart.py", "changed cart\n")
    write(project, "shop/pricing.py", "changed pricing\n")
    real_replace = file_manager.replace_file
    calls = []

    def fail_second(file_path, content=None, source_path=None):
        calls.append(file_path)
        if len(calls) == 2:
            raise OSError("disk full")
        return real_replace(file_path, content=content, source_path=source_path)

    with patch("services.file_manager.replace_file", side_effect=fail_second), pytest.raises(OSError):
        file_manager.restore_backup_set(backup, project)

    assert (project / "shop/cart.py").read_text(encoding="utf-8") == "changed cart\n"
    assert (project / "shop/pricing.py").read_text(encoding="utf-8") == "changed pricing\n"

def test_version_1_backup_still_restores(project):
    import json

    backup = Path(create_backup_set(project, ["shop/cart.py"]))
    manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    (backup / "manifest.json").write_text(
        json.dumps({"score": manifest["score"], "files": manifest["files"]}), encoding="utf-8"
    )
    write(project, "shop/cart.py", "changed cart\n")

    restore_backup(str(project), backup.name)

    assert (project / "shop/cart.py").read_text(encoding="utf-8") == "original cart\n"


# ---------------------------------------------------------------------
# Undo removes files that did not exist before (TX-07)
# ---------------------------------------------------------------------

def test_undoing_a_restore_removes_the_files_it_created(project):
    backup = create_backup_set(project, ["shop/cart.py", "shop/pricing.py"])
    write(project, "shop/cart.py", "changed cart\n")
    (project / "shop/pricing.py").unlink()

    result = restore_backup(str(project), Path(backup).name)
    assert (project / "shop/pricing.py").read_text(encoding="utf-8") == "original pricing\n"

    undo = restore_backup(str(project), result["safety_backup_id"])

    assert undo["removed_files"] == ["shop/pricing.py"]
    assert not (project / "shop/pricing.py").exists()
    assert (project / "shop/cart.py").read_text(encoding="utf-8") == "changed cart\n"

def test_restore_with_every_file_missing_can_be_undone(project):
    backup = create_backup_set(project, ["shop/cart.py", "shop/pricing.py"])
    (project / "shop/cart.py").unlink()
    (project / "shop/pricing.py").unlink()

    result = restore_backup(str(project), Path(backup).name)

    assert result["safety_backup_id"] is not None

    restore_backup(str(project), result["safety_backup_id"])

    assert not (project / "shop/cart.py").exists()
    assert not (project / "shop/pricing.py").exists()

def test_created_file_edited_since_is_kept(project):
    from services.file_manager import record_created_files, calculate_file_hash

    backup = create_backup_set(project, ["shop/cart.py"])
    created = write(project, "tests/test_new.py", "def test_x():\n    pass\n")
    record_created_files(backup, {"tests/test_new.py": calculate_file_hash(created)})
    write(project, "tests/test_new.py", "def test_x():\n    assert True  # mine\n")

    result = restore_backup(str(project), Path(backup).name)

    assert result["kept_files"] == ["tests/test_new.py"]
    assert result["removed_files"] == []
    assert "# mine" in (project / "tests/test_new.py").read_text(encoding="utf-8")

    # Undoing that restore brings back nothing it did not touch.
    restore_backup(str(project), result["safety_backup_id"])
    assert "# mine" in (project / "tests/test_new.py").read_text(encoding="utf-8")

@pytest.mark.parametrize("manifest", ["", "not json", "[]", '{"files": 1}'])
def test_damaged_backup_does_not_hide_the_others(project, manifest):
    good = Path(create_backup_set(project, ["shop/cart.py"], score=80))
    damaged = Path(create_backup_set(project, ["shop/pricing.py"], score=90))
    (damaged / "manifest.json").write_text(manifest, encoding="utf-8")

    backups = {backup["backup_id"]: backup for backup in list_backups(project)}

    assert backups[good.name]["files"] == ["shop/cart.py"]
    assert backups[good.name]["damaged"] is False
    assert backups[damaged.name]["files"] == []
    assert backups[damaged.name]["damaged"] is True

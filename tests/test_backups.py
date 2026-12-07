import pytest
from backups import BackupError, list_backups, restore_backup
from file_manager import create_backup_set, get_backup_root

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
    backup = create_backup_set(project, "shop", ["shop/cart.py", "shop/pricing.py"], score=80)
    write(project, "shop/cart.py", "changed cart\n")
    write(project, "shop/pricing.py", "changed pricing\n")

    backups = list_backups("shop")

    assert len(backups) == 1
    assert backups[0]["kind"] == "project"
    assert backups[0]["score"] == 80
    assert backups[0]["files"] == ["shop/cart.py", "shop/pricing.py"]

    result = restore_backup(str(project), "shop", backups[0]["backup_id"])

    assert result["status"] == "restored"
    assert (project / "shop/cart.py").read_text(encoding="utf-8") == "original cart\n"

    # The restore can be undone with the safety backup.
    undo = restore_backup(str(project), "shop", result["safety_backup_id"])

    assert undo["status"] == "restored"
    assert (project / "shop/cart.py").read_text(encoding="utf-8") == "changed cart\n"
    assert backup

def test_file_backup_round_trip(project):
    # Single file backups were made before 3.0; they can still be restored.
    write(get_backup_root("shop"), "files/shop/cart.py.score_90.20261201_1200.bak", "original cart\n")
    write(project, "shop/cart.py", "changed cart\n")

    backups = list_backups("shop")

    assert backups[0]["kind"] == "file"
    assert backups[0]["files"] == ["shop/cart.py"]
    assert backups[0]["score"] == 90

    result = restore_backup(str(project), "shop", backups[0]["backup_id"])

    assert result["restored_files"] == ["shop/cart.py"]
    assert (project / "shop/cart.py").read_text(encoding="utf-8") == "original cart\n"
    # The state before the restore is kept as a backup set.
    assert result["safety_backup_id"].startswith("score_")

def test_no_backups():
    assert list_backups("nothing-here") == []

@pytest.mark.parametrize("backup_id", ["../other", "..", "", "C:/Windows", "/etc/passwd", "missing"])
def test_backup_id_must_stay_inside_project_backups(project, backup_id):
    create_backup_set(project, "shop", ["shop/cart.py"], score=80)

    with pytest.raises(BackupError):
        restore_backup(str(project), "shop", backup_id)

def test_backup_of_other_project_refused(project, tmp_path):
    create_backup_set(project, "shop", ["shop/cart.py"], score=80)
    other = tmp_path / "other"
    write(other, "shop/cart.py", "other cart\n")

    backup_id = list_backups("shop")[0]["backup_id"]

    with pytest.raises(BackupError, match="was made for"):
        restore_backup(str(other), "shop", backup_id)

    assert (other / "shop/cart.py").read_text(encoding="utf-8") == "other cart\n"

import pytest
from backups import BackupError, list_backups, restore_backup
from file_manager import create_backup_set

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

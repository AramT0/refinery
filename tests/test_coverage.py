import os
import time
import xml.etree.ElementTree as ET
import pytest
from core.config import SetupError, get_config
from project.coverage import NOT_SET, read_coverage
from test_config import write_json

SETTING = "sonar.python.coverage.reportPaths"
SOURCES = ["shop/cart.py", "shop/pricing.py"]
LINES = '<line number="1" hits="1"/><line number="2" hits="0"/>'

def coverage_xml(classes, sources=("{root}",), timestamp=None):
    """classes: {name: lines}."""

    written = int((time.time() + 60) * 1000) if timestamp is None else timestamp
    source_list = "".join(f"<source>{source}</source>" for source in sources)
    class_list = "".join(f'<class filename="{name}"><methods/><lines>{lines}</lines></class>' for name, lines in classes.items())

    return (
        f'<?xml version="1.0" ?><coverage timestamp="{written}"><sources>{source_list}</sources>'
        f"<packages><package><classes>{class_list}</classes></package></packages></coverage>"
    )

@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"

    for path in [*SOURCES, "tests/test_cart.py", "web/app.js"]:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text("a = 1\nb = 2\n", encoding="utf-8")

    return root

def read(project, content=None, sources=SOURCES, report="coverage.xml"):
    if content is not None:
        (project / "coverage.xml").write_text(content.replace("{root}", str(project)), encoding="utf-8")

    return read_coverage(str(project), report, sources, ["tests/test_cart.py"])

def sent_lines(coverage):
    return {
        item.get("filename"): [dict(line.attrib) for line in item.iter("line")]
        for item in ET.fromstring(coverage[SETTING]).iter("class")
    }

def test_lines_are_sent_with_paths_of_the_scanned_copy(project):
    coverage, summary = read(project, coverage_xml({"shop/cart.py": LINES}))

    assert sent_lines(coverage) == {"shop/cart.py": [{"number": "1", "hits": "1"}, {"number": "2", "hits": "0"}]}
    assert str(project) not in coverage[SETTING]
    assert summary == {"report": "coverage.xml", "file_count": 1, "problem": None}

@pytest.mark.parametrize("sources, name", [
    (["{root}/shop"], "cart.py"),
    (["shop"], "cart.py"),
    ([], "shop/cart.py"),
    # The tests ran in a container.
    (["/app"], "shop/cart.py"),
    (["/app"], "{root}/shop/cart.py")
])
def test_source_folders(project, sources, name):
    coverage, _ = read(project, coverage_xml({name: LINES}, sources))

    assert list(sent_lines(coverage)) == ["shop/cart.py"]

def test_unclear_and_unknown_files_are_left_out(project):
    (project / "lib").mkdir()
    (project / "lib/cart.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
    content = coverage_xml(
        {"cart.py": LINES, "pricing.py": LINES, "../../secret.py": LINES, "tests/test_cart.py": LINES},
        ["{root}/shop", "{root}/lib"]
    )
    coverage, summary = read(project, content, [*SOURCES, "lib/cart.py"])

    assert list(sent_lines(coverage)) == ["shop/pricing.py"]
    assert summary["file_count"] == 1

def test_branches_and_repeated_lines(project):
    lines = (
        '<line number="1" hits="0"/><line number="1" hits="3" branch="true" condition-coverage="50% (1/2)"/>'
        '<line number="2" hits="1" branch="true" condition-coverage="x"/>'
    )
    coverage, _ = read(project, coverage_xml({"shop/cart.py": lines}))

    assert sent_lines(coverage)["shop/cart.py"] == [
        {"number": "1", "hits": "3", "branch": "true", "condition-coverage": "50% (1/2)"}, {"number": "2", "hits": "1"}
    ]

@pytest.mark.parametrize("path", ["shop/pricing.py", "tests/test_cart.py"])
def test_file_older_than_the_code_is_left_out(project, path):
    content = coverage_xml({"shop/cart.py": LINES})
    later = time.time() + 3600
    os.utime(project / path, (later, later))
    coverage, summary = read(project, content)

    assert coverage == {}
    assert f"older than the code (changed since: {path})" in summary["problem"]

def test_time_of_the_file_itself_and_in_seconds(project):
    # Without a time inside, the file's own counts.
    assert read(project, coverage_xml({"shop/cart.py": LINES}, timestamp=""))[0]
    assert read(project, coverage_xml({"shop/cart.py": LINES}, timestamp=int(time.time() + 60)))[0]
    assert not read(project, coverage_xml({"shop/cart.py": LINES}, timestamp=1000000000))[0]

@pytest.mark.parametrize("content, problem", [
    (None, "does not exist"),
    ("not xml", "cannot be read"),
    ("<report/>", "cannot be read"),
    ('<!DOCTYPE c [<!ENTITY a "b">]><coverage/>', "defines entities"),
    (coverage_xml({"shop/cart.py": '<line number="x" hits="1"/>'}), "cannot be read"),
    (coverage_xml({"shop/cart.py": '<line number="3" hits="1"/>'}), "does not match the code"),
    (coverage_xml({"shop/cart.py": '<line number="0" hits="1"/>'}), "does not match the code"),
    (coverage_xml({"other.py": LINES}), "names none of the analyzed files")
])
def test_unusable_file_says_why(project, content, problem):
    coverage, summary = read(project, content)

    assert coverage == {}
    assert problem in summary["problem"]

def test_file_outside_the_project_is_never_read(project):
    (project.parent / "coverage.xml").write_text(coverage_xml({"shop/cart.py": LINES}), encoding="utf-8")

    assert "outside the project" in read(project, report="../coverage.xml")[1]["problem"]

def test_nothing_to_send(project):
    assert read(project, report=None) == ({}, {"report": None, "file_count": 0, "problem": NOT_SET})
    assert "only for Python" in read(project, sources=["web/app.js"])[1]["problem"]

def test_setting(tmp_path, data_dir):
    assert get_config(tmp_path)["coverage_report"] is None

    write_json(tmp_path / ".refinery.json", {"coverage_report": "build/coverage.xml"})
    assert get_config(tmp_path)["coverage_report"] == "build/coverage.xml"

@pytest.mark.parametrize("value", ["", "../coverage.xml", "/coverage.xml", "C:/coverage.xml", 1, True])
def test_invalid_setting(tmp_path, data_dir, value):
    write_json(tmp_path / ".refinery.json", {"coverage_report": value})

    with pytest.raises(SetupError, match="coverage_report"):
        get_config(tmp_path)

    (tmp_path / ".refinery.json").unlink()
    write_json(data_dir / "config.json", {"coverage_report": value})

    with pytest.raises(SetupError, match="coverage_report"):
        get_config(tmp_path)

def test_src_folder_of_tests_that_ran_in_a_container(project):
    (project / "src/shop").mkdir(parents=True)
    (project / "src/shop/cart.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
    report = coverage_xml({"shop/cart.py": LINES}, sources=("/app/src",))

    coverage, summary = read(project, report, sources=["src/shop/cart.py"])

    assert summary["problem"] is None
    assert set(sent_lines(coverage)) == {"src/shop/cart.py"}

def test_unknown_encoding_does_not_stop_the_analysis(project):
    report = coverage_xml({"shop/cart.py": LINES}).replace('version="1.0"', 'version="1.0" encoding="foo"')

    assert "cannot be read as Cobertura XML" in read(project, report)[1]["problem"]

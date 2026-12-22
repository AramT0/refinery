"""
A new language is one file or folder in languages/. This one is made up:
its files end with ".toy", hold lines such as "use other", and are tests
when their name starts with "check_".
"""

import ast
import posixpath
import re
from pathlib import Path
import pytest
import languages
from core.graph import DependencyGraph
from improvement import improve_project
from languages.base import Language
from project_files import find_files
from test_languages import analyze, analyzed, create
from validation import validate_file_path

ENGINE = Path(languages.__file__).resolve().parent.parent

class Toy(Language):
    key = "toy"
    names = {"toy": "Toy"}
    extensions = {".toy": "toy"}

    def is_test_file(self, path):
        return posixpath.basename(path).startswith("check_")

class ToyWithImports(Toy):
    def read_graph(self, project_root, files):
        graph = DependencyGraph.for_files(files.source_files)

        for path in files.all_files:
            for name in re.findall(r"use (\w+)", (Path(project_root) / path).read_text(encoding="utf-8")):
                used = posixpath.join(posixpath.dirname(path), f"{name}.toy")

                if path in files.test_files:
                    graph.tests_for[used].add(path)
                else:
                    graph.imports[path].add(used)
                    graph.dependents[used].add(path)

        return graph

@pytest.fixture
def add_language(monkeypatch):
    monkeypatch.setattr(languages, "LANGUAGES", languages.LANGUAGES)
    known = list(languages.LANGUAGES)

    yield lambda language: languages.register([*known, language])

    languages.register(known)

def create_project(root):
    create(root, "app.py", "lib/c.toy")
    create(root, "lib/a.toy", content="use b\n")
    create(root, "lib/b.toy", content="use a\n")
    create(root, "lib/check_a.toy", content="use a\n")

def test_new_language_is_scanned_linked_and_reported(tmp_path, add_language):
    add_language(ToyWithImports())
    create_project(tmp_path)

    report, text, scan = analyze(tmp_path, analyzed("app.py", "lib/a.toy", "lib/b.toy", "lib/c.toy"))

    assert scan.call_args.args[0] == ["app.py", "lib/a.toy", "lib/b.toy", "lib/c.toy"]
    assert scan.call_args.kwargs["tests"] == ["lib/check_a.toy"]
    assert report["languages"]["toy"]["display_name"] == "Toy"
    assert report["languages"]["toy"]["file_count"] == 3
    assert report["files"]["lib/a.toy"]["imports"] == ["lib/b.toy"]
    assert report["files"]["lib/a.toy"]["tests"] == ["lib/check_a.toy"]
    assert report["dependency_graph"]["cycles"] == [["lib/a.toy", "lib/b.toy"]]
    assert report["dependency_graph"]["untested_files"] == ["app.py", "lib/b.toy", "lib/c.toy"]
    assert "| Toy | 3 |" in text

def test_language_without_an_import_reader_says_so(tmp_path, add_language):
    add_language(Toy())
    create_project(tmp_path)

    report, text, _ = analyze(tmp_path, analyzed("app.py", "lib/a.toy", "lib/b.toy", "lib/c.toy"))

    assert report["project_score"] == 100
    assert report["files"]["lib/a.toy"]["imports"] is None
    assert report["dependency_graph"]["unknown_links"] == ["lib/a.toy", "lib/b.toy", "lib/c.toy"]
    assert report["dependency_graph"]["untested_files"] == ["app.py"]
    assert "imports could not be read" in text

def test_file_sonarqube_cannot_analyze_is_named(tmp_path, add_language):
    add_language(Toy())
    create_project(tmp_path)

    report, _, _ = analyze(tmp_path, analyzed("app.py", "lib/a.toy", "lib/b.toy"))

    assert report["project_score"] is None
    assert report["languages"]["toy"]["not_analyzed"][0]["files"] == ["lib/c.toy"]

def test_analyze_only_language_is_not_improved(tmp_path, add_language, monkeypatch):
    add_language(Toy())
    create_project(tmp_path)
    monkeypatch.setattr("improvement.get_config", lambda root: {"exclude": []})

    assert validate_file_path(str(tmp_path / "lib/a.toy"), tmp_path.resolve()).name == "a.toy"

    with pytest.raises(ValueError, match="Toy files can be analyzed, but not improved yet"):
        improve_project(str(tmp_path), "key", only=["lib/a.toy"])

def test_file_limit_counts_each_language(tmp_path, add_language):
    add_language(Toy())
    create_project(tmp_path)
    found = find_files(tmp_path, max_files=3)

    assert found.collect("source_files") == ["app.py"]
    assert "4 Toy files" in found.not_analyzed["lib/a.toy"]

def test_two_languages_cannot_claim_the_same_files(add_language):
    class Other(Toy):
        key = "other"

    with pytest.raises(ValueError, match="name toy, extension .toy|extension .toy, name toy"):
        languages.register([Toy(), Other()])

def test_language_files_are_found_by_themselves(tmp_path, monkeypatch):
    (tmp_path / "toy.py").write_text(
        "from languages.base import Language\n\n"
        "class Toy(Language):\n"
        "    key, names, extensions = 'toy', {'toy': 'Toy'}, {'.toy': 'toy'}\n\n"
        "    def is_test_file(self, path):\n        return False\n\n"
        "LANGUAGE = Toy()\n", encoding="utf-8"
    )
    monkeypatch.setattr(languages, "__path__", [*languages.__path__, str(tmp_path)])

    assert [language.key for language in languages.load_languages()] == ["javascript_typescript", "python", "toy"]

# ---------------------------------------------------------------------
# Every real language keeps the promises of languages/base.py
# ---------------------------------------------------------------------

@pytest.mark.parametrize("language", languages.LANGUAGES, ids=lambda language: language.key)
def test_language_contract(tmp_path, language):
    extension = next(iter(language.extensions))
    create(tmp_path, f"a{extension}", f"b{extension}", content="")
    files = find_files(tmp_path).by_language[language.key]
    graph = language.read_graph(str(tmp_path), files)

    assert set(language.extensions.values()) == set(language.names)
    assert all(suffix.startswith(".") for suffix in language.extensions)
    assert graph.files == {f"a{extension}", f"b{extension}"}

    for links in (graph.imports, graph.dependents, graph.tests_for, graph.used_names):
        assert links == {path: set() for path in graph.files}

# The files that must work for any language. Improving still knows its
# languages; docs/ARCHITECTURE.md, step 3 changes that.
SHARED = [
    *ENGINE.glob("core/*.py"), *ENGINE.glob("project/*.py"), ENGINE / "languages/__init__.py",
    ENGINE / "languages/base.py", ENGINE / "analysis.py", ENGINE / "reporting.py", ENGINE / "report_details.py",
    ENGINE / "validation.py"
]
LANGUAGE_NAME = re.compile("|".join([
    *(name for language in languages.LANGUAGES for name in language.names), "script_", r"\.pyw?$", r"\.[jt]sx?$"
]), re.IGNORECASE)

@pytest.mark.parametrize("path", SHARED, ids=lambda path: path.relative_to(ENGINE).as_posix())
def test_shared_code_names_no_language(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    texts = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    found = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in texts:
            found.add(node.value)
        elif isinstance(node, ast.ImportFrom):
            found.update([node.module or "", *(alias.name for alias in node.names)])
        elif isinstance(node, (ast.Name, ast.FunctionDef)):
            found.add(node.id if isinstance(node, ast.Name) else node.name)

    assert [text for text in found if LANGUAGE_NAME.search(text)] == []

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
from workflows.approve import apply_approved_changes
from core.graph import DependencyGraph
from workflows.improve import improve_project
from languages.base import FixChecker, Language, TestRunner, TestWriter
from project_files import find_files
from services.sandbox import TestRun
from stand_ins import fake_claude, fake_services, fake_sonar
from test_script_improvement import CONFIG
from test_languages import analyze, analyzed, create
from workflows.validation import validate_file_path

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

    assert scan.call_args.args[2] == ["app.py", "lib/a.toy", "lib/b.toy", "lib/c.toy"]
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
    monkeypatch.setattr("workflows.improve.get_config", lambda root: {"exclude": []})

    assert validate_file_path(str(tmp_path / "lib/a.toy"), tmp_path.resolve()).name == "a.toy"

    with pytest.raises(ValueError, match="Toy files can be analyzed, but not improved yet"):
        improve_project(str(tmp_path), "key", fake_services(), only=["lib/a.toy"])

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

    assert [language.key for language in languages.load_languages()] == [
        "go", "javascript_typescript", "java_kotlin", "php", "python", "toy"
    ]

# ---------------------------------------------------------------------
# Improving a made-up language: a bad line is "bad", a comment starts
# with "--", and a file must keep its "export" lines
# ---------------------------------------------------------------------

class ToyChecker(FixChecker):
    empty_values = "nothing"
    prompt_rules = "Speak Toy.\n"

    def is_valid_code(self, source_code, path):
        return "???" not in source_code

    def find_problem(self, source_code, candidate_code, path, graph):
        lost = [line for line in source_code.splitlines() if "export" in line and line not in candidate_code]

        return f"api_break: {lost[0]}" if lost else None

    def describe_context(self, project_root, path, graph):
        return f"Toy files that use it: {sorted(graph.dependents[path])}"

    def get_comments(self, source_code, path):
        return [(n, line) for n, line in enumerate(source_code.splitlines(), 1) if line.startswith("--")]

    def get_header_end(self, source_code, path):
        return 1

    def get_comment_block(self, source_code, line, path):
        return {line}

class ToyRunner(TestRunner):
    """Its suite passes unless a file says "broken"."""

    def prepare(self, project_root, config, containers):
        return config

    def run(self, project_root, project_files, overrides, test_timeout, sandbox_config, known_failures, containers):
        broken = any("broken" in code for code in overrides.values())
        passed = frozenset(f"{path}::works" for path in project_files.test_files)
        run = TestRun(int(broken), "It is broken." if broken else "", ok=not broken, passed_count=1,
                      report_complete=True, passed_tests=passed)

        return run.ok, run, None

class ToyWriter(TestWriter):
    def get_import_name(self, graph, path):
        return posixpath.basename(path).removesuffix(".toy")

    def get_file_name(self, graph, path):
        return f"check_{self.get_import_name(graph, path)}.toy"

    def create_prompt(self, source_code, import_name, feedback):
        return f"Write a check of {import_name}.\n{source_code}"

    def describe_valid_test(self, import_name):
        return f"it must use {import_name}."

    def is_valid_test(self, test_code, import_name=None):
        return f"use {import_name or ''}" in test_code

    def find_collected_tests(self, project_root, project_files, test_timeout, sandbox_config, containers):
        return set(project_files.test_files)

class ImprovableToy(ToyWithImports):
    fix_checker = ToyChecker()
    test_runner = ToyRunner()

TOY_FIX = "<edit>\n<search>\nbad\n</search>\n<replace>\ngood\n</replace>\n</edit>\n"
TOY_CONFIG = {**CONFIG, "sandbox": {}, "max_attempts": 1}

@pytest.fixture
def improve(tmp_path, add_language, monkeypatch):
    """improve(language, answers) runs an improvement; every "bad" line is a SonarQube issue."""

    def write(path, content):
        create(tmp_path, path, content=content)

    write("lib/a.toy", "-- why\nexport a\nbad\n")
    write("lib/b.toy", "use a\nbad\n")
    write("lib/check_a.toy", "use a\n")
    sources = []

    def find_issues(project_root, project_key, paths, tests=None, coverage=None):
        sources[:] = paths

        return [
            {"rule": "toy:S1", "message": "Bad.", "line": n, "status": "OPEN", "key": f"{path}:{n}",
             "component": f"key:{path}", "impacts": [{"softwareQuality": "MAINTAINABILITY", "severity": "HIGH"}]}
            for path in sources
            for n, line in enumerate((tmp_path / path).read_text(encoding="utf-8").splitlines(), 1) if line == "bad"
        ]

    def get_details(*args):
        files = {path: {"sonar_ratings": None, "measures": {"lines_of_code": 1}} for path in sources}
        return {"project": None, "files": files, "quality_gate": None, "quality_gate_problems": [], "rules": {}, "ratings_problem": None}

    sonar = fake_sonar()
    sonar.find_issues.side_effect = find_issues
    sonar.get_details.side_effect = get_details

    def run(language, answer=TOY_FIX):
        add_language(language)

        run.services = fake_services(sonar, fake_claude(answer))

        return improve_project(str(tmp_path), "key", run.services, language="toy")

    # The sandbox config is prepared as in a real run.
    from project.test_runs import prepare_sandbox

    for module in ("workflows.improve", "workflows.approve"):
        monkeypatch.setattr(f"{module}.prepare_sandbox", prepare_sandbox)
        monkeypatch.setattr(f"{module}.get_config", lambda *args: TOY_CONFIG)

    run.root = tmp_path

    return run

def test_new_language_is_improved_after_approval(improve):
    result = improve(ImprovableToy())

    assert result["status"] == "review_required", result
    # Without other settings, a new language never changes a file by itself.
    assert result["review_reason"] == "toy"
    assert [change["path"] for change in result["changes"]] == ["lib/a.toy"]
    assert {file["path"]: file["skipped_reason"] for file in result["files"]}["lib/b.toy"] == "no_tests"

    prompt, system_prompt = improve.services.assistant.ask.call_args_list[0].args
    assert "Speak Toy." in prompt and "empty or nothing values" in prompt
    assert "Toy files that use it: ['lib/b.toy']" in prompt
    assert "a Toy code editor" in system_prompt

    applied = apply_approved_changes(str(improve.root), result["review_id"], improve.services)

    assert applied["status"] == "completed", applied
    assert (improve.root / "lib/a.toy").read_text(encoding="utf-8") == "-- why\nexport a\ngood\n"

@pytest.mark.parametrize("change, reason", [
    (("bad", "???"), "invalid_syntax"),
    (("bad", "broken"), "tests_failed"),
    (("export a", "a"), "api_break: export a"),
    (("-- why", "good"), "comments_removed: -- why")
])
def test_bad_fix_in_a_new_language_is_rejected(improve, change, reason):
    result = improve(ImprovableToy(), TOY_FIX.replace("\nbad\n", f"\n{change[0]}\n").replace("good", change[1]))

    assert [item["reason"] for item in result["rejected_candidates"]] == [reason]

def test_new_language_can_change_tested_files_by_itself(improve):
    class Automatic(ImprovableToy):
        always_review = False

    result = improve(Automatic())

    assert result["final_project_score"] > result["initial_project_score"]
    assert (improve.root / "lib/a.toy").read_text(encoding="utf-8").endswith("good\n")
    assert (improve.root / "lib/b.toy").read_text(encoding="utf-8").endswith("bad\n")

def test_new_language_can_get_generated_tests(improve):
    class Writing(ImprovableToy):
        always_review = False
        test_writer = ToyWriter()

    result = improve(Writing(), lambda prompt, _: "use b\n" if prompt.startswith("Write a check") else TOY_FIX)

    assert result["review_reason"] == "generated_tests"
    assert [test["path"] for test in result["generated_tests"]] == ["tests_generated/check_b.toy"]

    applied = apply_approved_changes(str(improve.root), result["review_id"], improve.services)

    assert applied["status"] == "completed", applied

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

# Everything outside the languages' own files must work for any language,
# except what is about the Python that runs the engine itself.
OWN_PYTHON = {"bootstrap", "launcher", "setup_check", "sonarqube"}
SHARED = [
    *(path for folder in ("", "core", "project", "services", "workflows") for path in (ENGINE / folder).glob("*.py")
      if path.stem not in OWN_PYTHON), ENGINE / "languages/__init__.py", ENGINE / "languages/base.py"
]
# "go" is left out: it is also an ordinary word, as in "may_go".
LANGUAGE_NAME = re.compile("|".join([
    *(name for language in languages.LANGUAGES for name in language.names if name != "go"), "script_", r"\.pyw?$", r"\.[jt]sx?$"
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

@pytest.mark.parametrize("language", [
    language for language in languages.LANGUAGES if language.can_improve
], ids=lambda language: language.key)
def test_improvable_language_contract(tmp_path, language):
    extension = next(iter(language.extensions))
    create(tmp_path, f"a{extension}", content="")
    graph = language.read_graph(str(tmp_path), find_files(tmp_path).by_language[language.key])
    checker = language.fix_checker
    path = f"a{extension}"

    assert checker.is_valid_code("", path)
    assert not checker.is_valid_code("(", path)
    assert checker.find_problem("", "", path, graph) is None
    assert isinstance(checker.describe_context(str(tmp_path), path, graph), str)
    assert checker.get_comments("", path) == []
    assert checker.get_header_end("", path) >= 1
    assert checker.get_comment_block("", 1, path) == set()

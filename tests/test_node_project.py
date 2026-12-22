import json
import pytest
from core.config import SetupError
from languages.javascript.node_project import (
    REPORT_FILE,
    create_node_dockerfile,
    create_run_script,
    find_new_type_errors,
    parse_node_output,
    read_node_project
)
from languages.javascript.node_runner import build_node_command

TAG = "@@t@@"
LOCK = {"lockfileVersion": 3, "packages": {
    "": {}, "node_modules/vitest": {"resolved": "https://registry.npmjs.org/vitest/-/vitest-4.0.0.tgz"},
    "node_modules/jest": {}, "node_modules/typescript": {}
}}

def create(root, package, lock=LOCK, **files):
    (root / "package.json").write_text(json.dumps(package), encoding="utf-8")

    if lock is not None:
        (root / "package-lock.json").write_text(json.dumps(lock), encoding="utf-8")

    for name, content in files.items():
        (root / name.replace("__", ".")).write_text(content, encoding="utf-8")

    return str(root)

def with_package(path, **package):
    return {"packages": {**LOCK["packages"], path: package}}

@pytest.mark.parametrize("package, tool", [
    ({"devDependencies": {"vitest": "4"}}, "vitest"),
    ({"dependencies": {"jest": "30"}}, "jest"),
    ({"devDependencies": {"jest": "30", "vitest": "4"}, "scripts": {"test": "jest --coverage"}}, "jest")
])
def test_test_tool(tmp_path, package, tool):
    project = read_node_project(create(tmp_path, package))

    assert project.test_tool == tool
    assert project.test_command[:2] == ["node", {"vitest": "node_modules/vitest/vitest.mjs", "jest": "node_modules/jest/bin/jest.js"}[tool]]

def test_only_loading_options_of_the_test_script_are_used(tmp_path):
    script = "NODE_OPTIONS=--experimental-vm-modules jest --config jest.unit.js && rm -rf /"
    root = create(tmp_path, {"devDependencies": {"jest": "30"}, "scripts": {"test": script}}, jest__unit__js="")
    command = read_node_project(root).test_command

    assert command[1] == "--experimental-vm-modules"
    assert command[-1] == "--config=jest.unit.js"
    assert "rm" not in " ".join(command)

def test_config_outside_the_project_is_ignored(tmp_path):
    root = create(tmp_path, {"devDependencies": {"vitest": "4"}, "scripts": {"test": "vitest -c ../x.ts"}})

    assert not any("--config" in part for part in read_node_project(root).test_command)

@pytest.mark.parametrize("package, lock, message", [
    ({"devDependencies": {"mocha": "1"}}, LOCK, "does not use Vitest or Jest"),
    ({"devDependencies": {"vitest": "4"}}, None, "no package-lock.json"),
    ({"devDependencies": {"vitest": "4"}}, {"packages": {"": {}}}, "does not contain vitest"),
    ({"devDependencies": {"vitest": "4"}}, {"dependencies": {}}, "old format"),
    ({"devDependencies": {"vitest": "4"}}, with_package("node_modules/x", link=True, resolved="packages/x"), "local package"),
    ({"devDependencies": {"vitest": "4"}}, with_package("packages/x"), "local package"),
    ({"devDependencies": {"vitest": "4"}}, with_package("node_modules/x", resolved="git+ssh://git@github.com/a/b.git"), "from github.com"),
    ({"devDependencies": {"vitest": "4"}}, with_package("node_modules/x", resolved="http://registry.npmjs.org/x"), "Only packages"),
    ({"devDependencies": {"vitest": "4"}}, with_package("node_modules/x", resolved="https://evil.example/x.tgz"), "evil.example")
])
def test_unsupported_projects_say_why(tmp_path, package, lock, message):
    with pytest.raises(SetupError, match=message):
        read_node_project(create(tmp_path, package, lock))

def test_folder_without_package_json(tmp_path):
    with pytest.raises(SetupError, match="no package.json"):
        read_node_project(str(tmp_path))

def test_image_ignores_scripts_and_secrets(tmp_path):
    package = {"devDependencies": {"vitest": "4"}, "scripts": {"test": "vitest", "postinstall": "evil"}}
    root = create(tmp_path, package, __npmrc="//registry.npmjs.org/:_authToken=secret\nlegacy-peer-deps = true\n")
    project = read_node_project(root)
    dockerfile = create_node_dockerfile("node:22-slim", project.install_options)

    assert "--ignore-scripts" in dockerfile and "--legacy-peer-deps" in dockerfile
    assert dockerfile.rstrip().endswith("USER 10001:10001")
    assert json.loads(project.package_files["package.json"]) == {"devDependencies": {"vitest": "4"}}
    assert "secret" not in str(project)

def test_type_configs(tmp_path):
    package = {"devDependencies": {"vitest": "4"}}
    assert read_node_project(create(tmp_path, package)).type_configs == []

    root = create(tmp_path, package, tsconfig__json='{"files": [], "references": [{"path": "./app.json"}, {"path": "../out"}]}', app__json="{}")
    assert read_node_project(root).type_configs == ["tsconfig.json", "app.json"]

    lock = {"packages": {"node_modules/vitest": {}}}
    assert read_node_project(create(tmp_path, package, lock)).type_configs == []

def test_run_script_quotes_names():
    script = create_run_script(["node", "a b"], ["x y.json"], TAG)

    assert "node 'a b'" in script
    assert "-p 'x y.json'" in script

def test_report_is_written_to_a_private_folder():
    limits = {"image": "img", "memory": "2g", "cpus": "2", "pids_limit": 256, "tmpfs_size": "512m"}
    command = build_node_command("name", "/project", "/script", limits)
    mounts = [value for option, value in zip(command, command[1:]) if option == "--tmpfs"]
    folder = REPORT_FILE.rsplit("/", 1)[0]

    assert [mount.endswith("uid=10001,gid=10001,mode=0700") for mount in mounts if mount.startswith(folder + ":")] == [True]

# ---------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------

def report(*files):
    return TAG + "report " + json.dumps({"testResults": list(files)})

def file_result(name, status, **tests):
    return {
        "name": f"/app/{name}", "status": status,
        "assertionResults": [{"fullName": test, "status": result} for test, result in tests.items()]
    }

def test_results():
    output = "\n".join([
        "\x1b[31mhuman\x1b[0m", f"{TAG}exit 1",
        report(file_result("a.test.ts", "failed", good="passed", bad="failed", later="todo"), file_result("b.test.ts", "failed")),
        f"{TAG}types tsconfig.json", "src/a.ts(1,2): error TS1: Bad.", "  more", "error TS2: Global.", f"{TAG}types-exit 2"
    ])
    result = parse_node_output(output, TAG)

    assert result.exit_code == 1
    assert result.output == "human"
    assert result.outcomes == {"a.test.ts::good": "passed", "a.test.ts::bad": "failed", "a.test.ts::later": "skipped"}
    assert result.collect_errors == {"b.test.ts"}
    assert result.type_errors == ["src/a.ts: TS1 Bad.", "project: TS2 Global."]

def test_tests_with_the_same_name_stay_apart():
    entry = file_result("a.test.ts", "failed")
    entry["assertionResults"] = [{"fullName": "same", "status": status} for status in ("passed", "failed")]

    assert parse_node_output(report(entry), TAG).outcomes == {"a.test.ts::same": "passed", "a.test.ts::same (2)": "failed"}

@pytest.mark.parametrize("line", ["", f"{TAG}report {{", f"{TAG}report []", f'{TAG}report {{"testResults": [1]}}'])
def test_unusable_report(line):
    assert parse_node_output(f"{TAG}exit 1\n{line}", TAG).outcomes is None

def test_crashed_compiler_is_no_clean_type_check():
    output = f"{TAG}types tsconfig.json\nout of memory\n{TAG}types-exit 134"

    assert parse_node_output(output, TAG).type_errors is None

def test_new_type_errors():
    assert find_new_type_errors(None, ["a"]) == []
    assert find_new_type_errors(["a"], ["a"]) == []
    assert find_new_type_errors(["a"], ["a", "a", "b"]) == ["a", "b"]
    assert find_new_type_errors([], None) == ["The TypeScript compiler did not finish."]

@pytest.mark.parametrize("character", ["\u2028", "\u2029", "\x85"])
def test_report_with_a_rare_line_separator_is_read(character):
    # JSON leaves these characters as they are; only "\n" ends a line of the report.
    report = {"testResults": [{
        "name": "/app/a.test.ts", "status": "passed", "message": "",
        "assertionResults": [{"fullName": f"adds{character}one", "status": "passed"}]
    }]}
    output = f"{TAG}exit 0\n{TAG}report {json.dumps(report, ensure_ascii=False)}\n"

    result = parse_node_output(output, TAG)

    assert list(result.outcomes.values()) == ["passed"]

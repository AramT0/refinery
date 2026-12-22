"""
How a JavaScript or TypeScript project's tests run in the sandbox: which
test tool it uses, which packages its image needs, and what the tools
reported. This module starts nothing itself (see node_runner.py).
"""

import json
import logging
import re
import shlex
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
from core.config import SetupError
from services.file_manager import resolve_project_path
from languages.javascript.imports import find_type_config, read_json_with_comments

logger = logging.getLogger(__name__)

# The packages may only come from npm itself; Yarn's address is an alias of it.
REGISTRY_HOSTS = {"registry.npmjs.org", "registry.yarnpkg.com"}
DEPENDENCY_GROUPS = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")

# A mount of its own that only the sandbox user can open (see node_runner.py).
REPORT_DIR = "/report"
REPORT_FILE = f"{REPORT_DIR}/refinery-report.json"

# "node" runs these files itself, so no script of the project is started.
TEST_TOOLS = {
    "vitest": (
        "node_modules/vitest/vitest.mjs",
        ["run", "--reporter=default", "--reporter=json", f"--outputFile.json={REPORT_FILE}", "--coverage.enabled=false"]
    ),
    "jest": (
        "node_modules/jest/bin/jest.js",
        ["--ci", "--json", f"--outputFile={REPORT_FILE}", "--coverage=false", "--maxWorkers=2",
         "--cacheDirectory=/tmp/jest", "--watchman=false"]
    )
}
CONFIG_OPTION = re.compile(r"(?:^|\s)(?:--config|-c)[ =]([\w./@-]+)")
EXPERIMENTAL_MODULES = "--experimental-vm-modules"

# Some tools color their output whatever NO_COLOR says.
COLOR_CODE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
TYPE_ERROR = re.compile(r"^(?:(?P<file>[^\s(][^(]*)\(\d+,\d+\): )?error (?P<code>TS\d+): (?P<message>.*)$")

@dataclass
class NodeProject:
    test_tool: str
    test_command: list[str]
    # The tsconfig files to check, empty without TypeScript.
    type_configs: list[str] = field(default_factory=list)
    # What the image is built from: file name → content.
    package_files: dict[str, str] = field(default_factory=dict)
    install_options: list[str] = field(default_factory=list)

# ---------------------------------------------------------------------
# Reading the project
# ---------------------------------------------------------------------

def read_json(project_root, name):
    try:
        data = json.loads(resolve_project_path(project_root, name).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise SetupError(f"{name} cannot be read: {error}") from error

    if not isinstance(data, dict):
        raise SetupError(f"{name} must contain a JSON object.")

    return data

def read_node_project(project_root):
    """Raises SetupError with what is missing when the tests cannot run."""

    root = Path(project_root)

    if not (root / "package.json").is_file():
        raise SetupError(
            f"{root} has no package.json. To improve JavaScript or TypeScript, use the folder "
            "that holds the package.json as the project."
        )

    package = read_json(project_root, "package.json")
    tool = find_test_tool(package)

    if not (root / "package-lock.json").is_file():
        raise SetupError(
            "The project has no package-lock.json. Improving JavaScript and TypeScript needs it to install exactly "
            "the project's packages in the test sandbox; pnpm and Yarn are not supported yet. "
            "'npm install' creates the file."
        )

    lock = read_json(project_root, "package-lock.json")
    packages = check_lock_file(lock)

    if f"node_modules/{tool}" not in packages:
        raise SetupError(f"package-lock.json does not contain {tool}. Run 'npm install' to update it.")

    return NodeProject(
        test_tool=tool,
        test_command=get_test_command(package, tool, root),
        type_configs=find_type_configs(project_root) if "node_modules/typescript" in packages else [],
        package_files={
            "package.json": json.dumps(get_install_package(package), indent=2, sort_keys=True),
            "package-lock.json": json.dumps(lock, indent=2, sort_keys=True)
        },
        install_options=get_install_options(root)
    )

def get_dependencies(package):
    return {
        name for group in DEPENDENCY_GROUPS
        if isinstance(package.get(group), dict) for name in package[group]
    }

def get_test_script(package):
    scripts = package.get("scripts")
    script = scripts.get("test") if isinstance(scripts, dict) else None

    return script if isinstance(script, str) else ""

def find_test_tool(package):
    installed = [tool for tool in TEST_TOOLS if tool in get_dependencies(package)]

    if not installed:
        raise SetupError(
            "The project does not use Vitest or Jest (neither is listed in package.json). "
            "Other test tools are not supported yet, so its files can only be analyzed."
        )

    # A project moving from one to the other has both.
    named = [tool for tool in installed if re.search(rf"\b{tool}\b", get_test_script(package))]

    return (named or installed)[0]

def get_test_command(package, tool, root):
    """
    The command for the project's tests. The "test" script itself is not
    run, since it may do anything; only the options that decide how the
    tests load are taken from it.
    """

    script = get_test_script(package)
    program, options = TEST_TOOLS[tool]
    command = ["node"]

    if tool == "jest" and EXPERIMENTAL_MODULES in script:
        command.append(EXPERIMENTAL_MODULES)

    command += [program, *options]
    config = CONFIG_OPTION.search(script)

    if config and ".." not in config.group(1) and (root / config.group(1)).is_file():
        command.append(f"--config={config.group(1)}")

    return command

def check_lock_file(lock):
    """The lock file's packages; refuses any that does not come from npm."""

    packages = lock.get("packages")

    if not isinstance(packages, dict):
        raise SetupError("package-lock.json has an old format. Run 'npm install' with npm 7 or later to update it.")

    for path, package in packages.items():
        if not path or not isinstance(package, dict):
            continue

        if package.get("link") or "node_modules/" not in path:
            raise SetupError(
                f"package-lock.json uses a local package ({path}). Workspaces and local packages "
                "are not supported yet, so the project's files can only be analyzed."
            )

        resolved = package.get("resolved")
        address = urlsplit(resolved) if isinstance(resolved, str) else None

        if address is not None and (address.scheme != "https" or address.hostname not in REGISTRY_HOSTS):
            raise SetupError(
                f"package-lock.json installs {path.rpartition('node_modules/')[2]} from {address.hostname or 'elsewhere'}. "
                "Only packages from registry.npmjs.org are installed in the test sandbox."
            )

    return packages

def get_install_package(package):
    """package.json with only what npm needs to install the lock file, so other edits build no new image."""

    kept = ("name", "version", *DEPENDENCY_GROUPS, "peerDependenciesMeta", "bundleDependencies", "overrides")

    return {key: package[key] for key in kept if key in package}

def get_install_options(root):
    # The only line of .npmrc that decides whether the lock file installs.
    # The file itself may hold a token and is never copied.
    try:
        lines = (root / ".npmrc").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []

    return ["--legacy-peer-deps"] if "legacy-peer-deps=true" in ("".join(line.split()) for line in lines) else []

def find_type_configs(project_root):
    """
    tsconfig.json and the configs it refers to. A config that only
    refers to others checks no file itself.
    """

    if not (Path(project_root) / "tsconfig.json").is_file():
        return []

    try:
        config = read_json_with_comments(Path(project_root) / "tsconfig.json")
    except (OSError, ValueError):
        # tsc reports what is wrong with it.
        return ["tsconfig.json"]

    references = config.get("references")
    paths = [
        find_type_config(project_root, "", reference.get("path"))
        for reference in (references if isinstance(references, list) else []) if isinstance(reference, dict)
    ]

    return ["tsconfig.json", *dict.fromkeys(path for path in paths if path and path != "tsconfig.json")]

# ---------------------------------------------------------------------
# Image and container script
# ---------------------------------------------------------------------

def create_node_dockerfile(base_image, install_options):
    # --ignore-scripts: no package may run code of its own while network
    # access is open.
    options = " ".join(["--ignore-scripts", "--no-audit", "--no-fund", *install_options])

    return (
        f"FROM {base_image}\n"
        "WORKDIR /deps\n"
        "COPY package.json package-lock.json ./\n"
        f"RUN npm ci {options} && npm cache clean --force\n"
        "WORKDIR /app\n"
        "USER 10001:10001\n"
    )

def create_run_script(test_command, type_configs, tag):
    """
    The shell script the container runs. The tools write next to the
    project's files, so they work on a copy in memory; the packages are
    linked one by one, because node_modules must be writable too.
    """

    lines = [
        "cp -R /src/. /app/ && mkdir -p /app/node_modules && cd /app || exit 90",
        'for entry in /deps/node_modules/* /deps/node_modules/.bin; do ln -s "$entry" node_modules/ || exit 90; done',
        f"{shlex.join(test_command)} 2>&1",
        f"printf '\\n%s%s\\n' {shlex.quote(tag)} \"exit $?\"",
        f"if [ -f {REPORT_FILE} ]; then printf '%s' {shlex.quote(tag + 'report ')}; "
        f"tr -d '\\r\\n' < {REPORT_FILE}; echo; fi"
    ]

    for config in type_configs:
        lines += [
            f"echo {shlex.quote(tag + 'types ' + config)}",
            f"node node_modules/typescript/bin/tsc --noEmit --pretty false -p {shlex.quote(config)} 2>&1",
            f"printf '%s%s\\n' {shlex.quote(tag)} \"types-exit $?\""
        ]

    return "\n".join([*lines, "exit 0", ""])

# ---------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------

@dataclass
class NodeResult:
    # None: the test tool never finished.
    exit_code: int | None = None
    output: str = ""
    # Test id ("src/cart.test.ts::Cart adds") → passed, failed or skipped;
    # None: no readable report.
    outcomes: dict[str, str] | None = None
    # Test files that could not be loaded.
    collect_errors: frozenset = frozenset()
    # Type errors without their line, which moves with every edit.
    # None: the type check did not run.
    type_errors: list[str] | None = None

def parse_node_output(output, tag):
    result = NodeResult()
    human = []
    types = None
    types_ok = True

    # Not splitlines(): it also splits at characters such as U+2028, which
    # the JSON report may hold in a test name or an error message.
    for line in output.split("\n"):
        if not line.startswith(tag):
            if types is None:
                human.append(line)
            else:
                types.append(line)
            continue

        kind, _, value = line[len(tag):].partition(" ")

        if kind == "exit" and value.isdigit():
            result.exit_code = int(value)
        elif kind == "report":
            result.outcomes, result.collect_errors = parse_test_report(value)
        elif kind == "types":
            types = []
        elif kind == "types-exit" and types is not None:
            errors = parse_type_errors(types)
            types_ok = types_ok and (value == "0" or bool(errors))
            result.type_errors = (result.type_errors or []) + errors
            types = []

    if not types_ok:
        # The compiler itself failed, so nothing is known about the types.
        logger.warning("The TypeScript compiler failed without naming an error.")
        result.type_errors = None

    result.output = COLOR_CODE.sub("", "\n".join(human)).strip()

    return result

def parse_test_report(text):
    """Reads the JSON report, which has the same shape in Jest and Vitest."""

    try:
        files = json.loads(text)["testResults"]
        outcomes = {}
        collect_errors = set()

        for file in files:
            path = file["name"].removeprefix("/app/")
            tests = file["assertionResults"]

            if file["status"] == "failed" and not any(test["status"] == "failed" for test in tests):
                collect_errors.add(path)

            for test in tests:
                add_outcome(outcomes, f"{path}::{test['fullName'].strip()}", test["status"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return None, frozenset()

    return outcomes, frozenset(collect_errors)

def add_outcome(outcomes, test_id, status):
    # Tests may share a name; each keeps its own result.
    name = test_id
    number = 2

    while name in outcomes:
        name = f"{test_id} ({number})"
        number += 1

    # "pending", "todo", "skipped" and "disabled" did not run.
    outcomes[name] = status if status in ("passed", "failed") else "skipped"

def parse_type_errors(lines):
    errors = []

    for line in lines:
        match = TYPE_ERROR.match(line)

        if match:
            errors.append(f"{match['file'] or 'project'}: {match['code']} {match['message']}")

    return errors

def find_new_type_errors(known, current):
    """The type errors in current that were not there before; None: not checked."""

    if known is None:
        return []

    if current is None:
        return ["The TypeScript compiler did not finish."]

    return sorted((Counter(current) - Counter(known)).elements())

# Multi-language support: design proposal

> Version numbers in this document are from before the change to `0.x`: 4.3.2 is now 0.43.2, and 2.7 is 0.27 (see the [changelog](../CHANGELOG.md)).

**Status:** agreed on 22 December 2026, in this order. Where the text below differs, this list counts.

1. **4.0: analysis of JavaScript and TypeScript, nothing else.** Improvement refuses these files.
2. **Mixed projects are analyzed in one run,** with a score per language and one for the project (instead of the `language` argument in 4.3).
3. **No overall score when a file could not be analyzed.** The report names the missing files and the reason.
4. **The refactor (stage 1) waits** until improvement for JavaScript and TypeScript needs it. 4.0 only adds `languages.py`; the Python code stays where it is.
5. **4.1: improvement for JavaScript and TypeScript files that have tests** (stage 3). Every change needs approval. How it was built, and where it differs from this proposal, is in [DESIGN.md](DESIGN.md), section 10.
6. **Later: generated Jest and Vitest tests** for files without tests, after the rework in [ARCHITECTURE.md](ARCHITECTURE.md). Since 4.2 a language is one file or folder in `languages/`.
7. **Other languages after that,** one at a time.

**Original proposal:** not started at the time. **Basis:** release 2.7.0 (tag `v0.27.0`). **Written:** 6 December 2026.

Refinery analyzes and improves Python code only. This document describes how it could support other languages, what would change in the engine, and in which order to do it. Nothing here is built yet.

## 1. Goal

- Analyze and improve projects written in other languages, starting with **one**: JavaScript/TypeScript (see 8.1).
- Keep everything that makes Refinery safe: tests in an isolated sandbox, the public API check, all-or-nothing changes, review ids, backups.
- Keep Python working exactly as it does today. Python becomes the first language, not a special case.

**The engine itself stays in Python.** Users still need Python 3.12 to run Refinery, also for JavaScript projects. The languages being *analyzed* change, not the engine's own language. Each language's toolchain (Node.js, a JDK, Go) runs only inside the sandbox containers, never on the user's machine.

## 2. What is already language-neutral

These parts work on any code and do not change:

| Part | Why it is neutral |
|---|---|
| SonarQube analysis | SonarQube analyzes many languages. The scanner (`pysonar`) detects the language of each file by its extension, so a scan copy with `.js` files is analyzed as JavaScript. |
| `scoring.py`, `reporting.py` | Work on SonarQube issues, which look the same in every language |
| `backups.py`, `file_manager.py` (backups, manifests, atomic writes), `pending_reviews.py`, `run_lock.py`, `progress.py`, `config.py` | File and workflow handling only |
| The approval flow (`approval.py`) | Works on file paths and contents |
| `launcher.py`, `bootstrap.py` | Start the engine itself, which stays Python |
| Claude | Writes fixes and tests in any language |

## 3. What is Python-specific today

| Module | Python-specific parts |
|---|---|
| `project_scanner.py` | Only `.py` files are found (`discover_project_files`). Tests are `test_*.py`, `*_test.py`, `conftest.py` or files in `tests/` (`is_test_file`). |
| `dependency_graph.py` | Module names from paths (`shop/cart.py` → `shop.cart`), `src/` and pytest `pythonpath` roots, imports read with `ast`, `__init__.py` packages, the public API (`extract_public_api`) and the API check (`find_api_breaks`). The data model (`DependencyGraph`: modules, imports, dependents, tests, used names) and the cycle search are neutral. |
| `validation.py` | `validate_code` and `validate_test_code` parse with `ast`. `validate_file_path` accepts only `.py`. |
| `sandbox.py` | Runs pytest, reads pytest's exit codes and its `FAILED`/`passed` lines, builds `PYTHONPATH`, names generated tests `tests_generated/test_*.py`. |
| `sandbox_image.py`, `Dockerfile.test` | A Python base image with pytest. Dependencies from `requirements*.txt` and `pyproject.toml`. |
| `llm.py` | Prompts say "Python" and ask for pytest tests. |
| `improvement.py` | `get_generated_test_path` builds Python file names. Everything else goes through the modules above. |
| `file_manager.py` | `detect_encoding` follows Python's rules (BOM, `# coding:` declaration). Other languages use UTF-8 with an optional BOM. |
| `mcp_server.py`, the two Skills | Tool descriptions and Skill rules say "Python". |

## 4. Design: one interface, one implementation per language

All language-specific behavior moves behind one interface. The rest of the engine asks the file's language instead of assuming Python.

```python
class Language:
    name = "python"                     # used in settings and reports
    display_name = "Python"             # used in prompts
    source_extensions = (".py",)

    # Files
    def is_test_file(self, relative_path): ...
    def detect_encoding(self, raw_bytes): ...

    # Code checks
    def check_syntax(self, code): ...                  # → bool
    def check_test_code(self, code, module): ...       # → reason or None

    # Import graph and API
    def build_graph(self, project_root, project_files, graph): ...
    def extract_public_api(self, code): ...
    def find_api_breaks(self, original, candidate, used_names): ...

    # Sandbox
    def dependency_files(self, project_root): ...      # what the image installs
    def sandbox_dockerfile(self, base_image, dependencies): ...
    def test_command(self, test_files, options): ...
    def parse_test_results(self, output, report): ...  # → TestRun

    # Claude
    def test_framework(self): ...                      # "pytest", "Jest"
    def generated_test_path(self, module, project_files): ...
```

### 4.1 Layout

```text
engine/
  languages/
    __init__.py        Registry: extension → Language, get_language(path)
    base.py            The Language interface and shared helpers
    python/
      graph.py         Today's Python parts of dependency_graph.py
      tests.py         pytest command and result parsing
      dependencies.py  Today's requirements/pyproject reading
    javascript/
      graph.py
      tests.py
      dependencies.py
  dependency_graph.py  Neutral parts: DependencyGraph, cycles, merging per language
  sandbox.py           Neutral parts: container, copy, judge_run; asks the language for the rest
  ...
```

### 4.2 How the engine finds a file's language

By extension, through the registry: `.py` → Python, `.js`/`.mjs`/`.cjs`/`.ts`/`.tsx`/`.jsx` → JavaScript/TypeScript. `discover_project_files` collects every file whose extension a registered language knows, and records the language of each file in `ProjectFiles`.

Languages that are installed but not wanted can be turned off with a new setting `languages` (default: all registered). A project's `.refinery.json` may only narrow this list, in line with the rule that a project may lower limits but never widen them.

### 4.3 Mixed projects

A repository can hold Python and JavaScript together. Each language builds its part of the graph separately; imports never cross languages. One SonarQube scan covers all files. The sandbox runs each language's tests in that language's image, and a change set passes only when every affected language's tests pass.

Mixed projects come last (stage 4). Until then, a project with several languages is handled one language at a time: the tools get an optional `language` argument, and the engine refuses a mixed project without it.

## 5. Key decisions

### 5.1 Reading imports: tree-sitter

Every language needs an import graph and a public API check. Two ways:

| | Each language's own tools | tree-sitter |
|---|---|---|
| What it is | Node.js for JavaScript, a JDK for Java, … inside the engine | One Python package with parsers for about 40 languages |
| Precision | Exact, including type information | Syntax only; enough for imports and exported names |
| Cost for users | A Node.js, JDK, … install next to Python | None beyond `pip install`; wheels for Windows, Linux and macOS |
| Engine stays pure Python | No | Yes |

**Proposal: tree-sitter** (`tree-sitter` plus `tree-sitter-language-pack`). The engine stays a Python program, the launcher installs it like the other requirements, and the same code handles many languages. Python keeps using `ast`, which is exact and already tested.

### 5.2 Test results: JUnit XML

Reading each test runner's console output is fragile, as the pytest parsing in `sandbox.py` shows. Almost every runner can write a **JUnit XML** report: pytest (`--junitxml`), Jest (`jest-junit`), Vitest (`--reporter=junit`), Maven Surefire, Gradle, `gotestsum` for Go. One neutral parser then reads all languages, and each language only names its command and report path.

The sandbox file system is read-only except `/tmp`. The report is written to `/tmp` and copied out with `docker cp` before the container is removed (today it runs with `--rm`; that changes to an explicit `docker rm` after the copy, which `execute_container` already does as a fallback). Python moves to JUnit XML too, so both languages share one path. The console parser stays as a fallback.

### 5.3 Dependencies in the sandbox image

Today the image build is the only step with network access, and it installs the project's Python requirements. Other ecosystems run code from the internet during install: npm runs `postinstall` scripts of every package. The rules:

- Install only from the lock file (`npm ci`, `pnpm install --frozen-lockfile`); no lock file, no dependencies, the same as a project without `requirements.txt` today.
- `npm ci --ignore-scripts`: no install scripts. Packages that need them (native addons) fail to build; the error says so.
- Network stays off when the tests run, as today.
- The image tag is a hash of the lock file, like today's hash of the requirements.

### 5.4 Settings

| Setting | Change |
|---|---|
| `languages` | New. Which languages are enabled. |
| `sandbox.image` | Stays the Python base image, so existing settings keep working. |
| `sandbox.images` | New. Base image per language, e.g. `{"javascript": "refinery-sandbox-node"}`. |
| `test_timeout`, `project_test_timeout`, limits | Unchanged, shared by all languages |

### 5.5 What a new language must provide before it may change code

Analysis needs only file discovery. **Improvement** needs all of the following, or the engine refuses to change that language's files and says why:

1. A syntax check for candidates.
2. A test runner in the sandbox with readable results.
3. Test detection, so existing tests guard changes.
4. The public API check, or else every change to that language needs review (`review_required`), as an untested change does today.

## 6. Stages

Each stage is its own release and leaves Refinery working.

| Stage | What | Users notice | Size |
|---|---|---|---|
| 1 | **Refactor.** Move all Python-specific code behind `Language`. No new language. | Nothing. All existing tests pass unchanged. | Large |
| 2 | **JavaScript/TypeScript analysis.** File discovery, test detection, SonarQube. No import graph yet. | `/refinery:analyze` works on JS/TS projects. | Small |
| 3 | **JavaScript/TypeScript improvement.** Syntax check, Node.js sandbox image, test runner, JUnit results, Jest/Vitest test generation, and the import graph and public API check with tree-sitter (ES modules and CommonJS, `tsconfig` paths). All of it comes at once: since 3.0, `improve_code` runs the project workflow limited to one file, which finds a file's tests through the import graph. | `/refinery:improve` works on JS/TS files and projects, with the same safety as Python. | Large |
| 4 | **Mixed projects.** Several languages in one run. | One run covers a repository with Python and JS. | Medium |

Versions: stage 1 is a minor version such as 3.3 (no visible change). Stage 2 is 4.0, because Refinery is no longer Python-only.

### 6.1 Stage 1 in detail (the refactor)

1. Add `languages/base.py` with the interface and `languages/python/` with today's code, moved, not rewritten.
2. Change callers one module at a time: `project_scanner`, `validation`, `dependency_graph`, `sandbox`, `sandbox_image`, `llm`, `improvement`, `file_manager`. Each step is one commit and the full suite passes after each.
3. Keep the old function names as thin wrappers until all callers are moved, then remove them.
4. Add a **contract test suite**: the same tests run against every registered language (finds its files, rejects invalid syntax, reads a passing and a failing test report, names generated tests). A new language passes it before it is registered.

Done when: the suite passes on Windows, Linux and macOS, the sample project analyzes and improves exactly as before (score 85 → 100 end to end), and a whole-repository analysis still scores every engine file 100.

## 7. Testing

- **Unit tests per language:** the contract suite (6.1) plus language-specific cases (CommonJS and ES module imports, TypeScript path aliases, Jest and Vitest reports).
- **A JavaScript sample project:** `examples/shop-project-js/`, the same shop with the same deliberate issues and one untested module, so the integration scripts can run against both samples.
- **Integration scripts:** the existing scripts in `tests/integration/` gain a language parameter.
- **CI:** unchanged; the unit tests mock Docker and SonarQube, so no Node.js is needed in CI.

## 8. Choices to confirm before starting

### 8.1 Which language first

| Language | For | Against |
|---|---|---|
| **JavaScript/TypeScript** | Very widely used; SonarQube supports it well; tests run fast in a container; tree-sitter grammars are mature | Many module systems (ESM, CommonJS, TS paths) and test runners (Jest, Vitest, Mocha) |
| Java | Strict structure makes the import graph and API check reliable | Slow builds (Maven/Gradle) in the sandbox; large images |
| Go | One test runner, one module system, fast | Smaller audience among Claude Code users |

**Proposal: JavaScript/TypeScript**, supporting Jest and Vitest first.

### 8.2 Open questions

- Which SonarQube edition does the user have? Language coverage differs between editions; `check_setup` should report which enabled languages the server can analyze.
- TypeScript type checking (`tsc --noEmit`) as part of the syntax check: more safety, but slower and needs the project's `tsconfig`. Proposal: run it in the sandbox when the project has a `tsconfig.json`.
- Monorepos with several `package.json` files: treat each as a nested project, like nested Python projects today.
- Should a language without a public API check be allowed in project mode at all, with every change reviewed? Proposal: yes (5.5, point 4).

## 9. Risks

| Risk | Mitigation |
|---|---|
| The refactor breaks Python behavior | Stage 1 moves code without rewriting it, one module per commit, with the full suite after each |
| tree-sitter misses dynamic imports (`require(variable)`) | Report them as dynamic imports, as the Python graph does today |
| Install scripts in other ecosystems run untrusted code | Lock-file-only installs, `--ignore-scripts`, network only during the image build (5.3) |
| Large sandbox images per language | Built once and cached per lock file, as today |
| More code to maintain | The contract suite keeps every language to the same rules |

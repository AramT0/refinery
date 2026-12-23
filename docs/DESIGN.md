# Refinery design notes

> Version numbers in this document are from before the change to `0.x`: 4.3.2 is now 0.43.2, and 2.7 is 0.27 (see the [changelog](../CHANGELOG.md)).

These notes record how the engine grew from single-file analysis (v1.0) into project mode (v2.x) and a Claude Code plugin (2.7), and why. Sections 1–8 are the v2.0 design and the notes written while building it. Points that later releases changed are marked **Later:**. Section 9 covers release 2.7. The full list of changes is in [`CHANGELOG.md`](../CHANGELOG.md).

**Basis:** v1.0 (commit `2db0061`). **First written:** 4 December 2026.

## 1. Goal

v1.0 analyzes and improves a single Python file. v2.0 treats all Python files in a project folder as **linked** to each other:

- All source and test files in the project folder are found automatically.
- The `import` relations between files become a dependency graph.
- When a file is improved, Claude also sees the files it uses and the files that use it.
- The signatures of public functions and classes, and of private ones that other files use, are kept. The engine checks this with Python's `ast` module.
- Changes are applied **all or nothing**. The whole project's test suite runs on them together. If anything goes wrong, every file is restored.

The v1.0 tools (`analyze_code`, `improve_code`, `apply_approved_code`) stay as they are. v2.0 adds three project tools next to them. **Later:** `improve_code` runs the project workflow limited to one file, and `apply_approved_code` is gone; one code path instead of two, and a single file is checked against the project's whole test suite (3.0).

## 2. Decisions

| Topic | Decision |
|---|---|
| Scope | Every `.py` file under `project_root`, except excluded folders. Since 4.0 the analysis also covers JavaScript and TypeScript, and since 4.1 improvements too (section 10); everything else in this document is about Python. |
| Applying | All or nothing: one hash manifest, one backup set, one rollback for everything |
| Pace | Stage by stage; each stage is its own commit and is approved separately |

## 3. Flow

```text
improve_project(project_root, project_key)
│
├─ 1. Discovery    project_scanner     → source files, test files
├─ 2. Graph        dependency_graph    → import relations, public API
├─ 3. Baseline     sandbox (project)   → the whole test suite must pass on the original code
├─ 4. Analysis     sonar + scoring     → score per file, project score
│
├─ 5. Attempt loop (max_attempts)
│   ├─ Pick the files below the threshold (at most max_files_per_run)
│   ├─ For each file: prompt with context → Claude → syntax → API compatibility
│   ├─ Test all candidates together in the sandbox
│   │   └─ If that fails: test each candidate alone, drop the breaking ones, test the rest again
│   ├─ An untested module changed → review_required (needs approval)
│   └─ Otherwise → manifest check → backup set → write → analyze again
│       └─ Total penalty went up, or an error → restore everything (rolled_back)
│
└─ 6. Result       project report + summary per file
```

## 4. Components

**Module layout (after the v2.2 merge).** Since 4.3.2 these files are in `workflows/`, one per job, with `scoring.py` in `project/` and `config.py` in `core/`. [ARCHITECTURE.md](ARCHITECTURE.md), section 9, shows where each one went.

| Module | Responsibility |
|---|---|
| `analysis.py` | SonarQube analysis of a single file and of a project (formerly `workflow.run_analysis` and `project_workflow`). Never changes files. |
| `improvement.py` | The improvement flow: preparing tests, Claude attempts, checking candidates, applying and rolling back (formerly `main.py` and steps from `workflow`). Project improvement lives here too. |
| `approval.py` | Applying approved proposals. |
| `validation.py` | All checks: MCP arguments (paths, keys) and Claude's code and tests (including the validators that used to be in `config`). Since 4.2.0 the checks of code and tests are in `languages/python/syntax.py`. |
| `config.py` | Loading the environment and the settings files only. |

### 4.1 Project discovery: `project_scanner.py` (new)

**Later:** this is `project/scanner.py` since the rework in [ARCHITECTURE.md](ARCHITECTURE.md), and finds the files of every language.

```python
discover_project_files(project_root) -> ProjectFiles
# ProjectFiles: source_files, test_files (lists of Paths relative to project_root)
```

- **Excluded folders:** every Python environment (a folder with `pyvenv.cfg` or `conda-meta`), `.git`, `__pycache__`, `.scannerwork`, `backups`, `reports`, `build`, `dist`, `node_modules`, `site-packages`, and every folder whose name starts with `.`.
- **Test files:** `test_*.py`, `*_test.py`, `conftest.py`, and every file under a `tests/` or `test/` folder.
- **Limits:**
  - `max_project_files` (default 200). Above it, a `project_too_large` error is returned.
  - Symbolic links (symlinks, junctions) are not followed, so the scan cannot leave the project root.

**Later:** the `exclude` setting (2.7) keeps chosen files out of scanning, scoring and changes.

### 4.2 Dependency graph: `dependency_graph.py` (new)

Since 4.2.0 this is `languages/python/modules.py` (`build_module_graph`) and the public API is in `languages/python/api.py`.

```python
build_dependency_graph(project_root, project_files) -> DependencyGraph
# graph.imports[module]    → project modules this module imports
# graph.dependents[module] → project modules that import this module
# graph.tests_for[module]  → test files that import this module directly

extract_public_api(source_code) -> dict[str, str]
# top-level public function or class name → signature text, e.g. "calculate_total(prices)"

find_api_breaks(original_code, candidate_code, used_names) -> list[str]
```

- **Module names** come from the file path, for example `shop/cart.py` → `shop.cart`. The search roots are `project_root` and, if it exists, `project_root/src`.
- **Supported imports:** `import a.b`, `from a.b import c`, and relative imports (`from . import x`, `from ..pkg import y`).
- **External libraries:** modules outside the project (the standard library, `requests` and so on) are not part of the graph.
- **Dynamic imports:** `importlib` and `__import__` are not resolved. They are reported as warnings.
- **Import cycles** are not errors; they are reported for information.
- **Used names** (`used_names`) are the names that dependent modules import from a module, or reach as `module.name`. Import aliases are resolved per function and class, so two functions can use the same alias for different modules; when it is unclear which module an alias means, all of them are protected.
- **Other import names** (`import_names`, from 2.7). A module is named by its path from the project root (or `src/`), but tests often import it by a shorter name. These folders are also searched: the `pythonpath` setting of pytest (`pytest.ini`, `pyproject.toml`, `tox.ini`, `setup.cfg`); nested projects, meaning folders with one of those files or `setup.py`, together with their `src/`; and the first folder above each test file that is not a package, which pytest puts on `sys.path`. A name that two files could have is ignored. Paths outside the project are ignored too.

**Known limits (2.1 review):**

- **Signature comparison is strict.** Changing only a type annotation or a default value counts as "changed". This errs on the safe side.
- **Members are matched by name, not by type** (LAN-01). Nobody can tell whose `total` a file calls without type information, so a method, property or attribute of a class counts as used when any other file uses that name on any object. This only makes the protection stricter. A name built at run time (`getattr(cart, name)`) and users outside the project are not seen.
- **Local variables can match by mistake.** If a local variable has the same name as an imported module (`cart = Cart()`, then `cart.total`), `total` may be counted as a used name. This only makes the protection stricter.
- **Clashing module names are reported.** When two files get the same module name, such as `app.py` and `src/app.py`, the first is kept and the other is listed in `duplicate_modules`. Files without an import name, such as an `__init__.py` in the root, are listed in `unnamed_files`.
- **An original file with a syntax error** cannot be parsed, so `extract_public_api` raises `SyntaxError`. The caller (stage 2.4) leaves such files out of improvement; they are listed in `parse_errors`.

**API compatibility rule:** if a name that another project file uses is removed from a candidate, or its signature changes, that candidate is rejected. `async`, `@staticmethod`, `@classmethod`, `@contextmanager` and the fields of a dataclass are part of the signature. The same rule covers the members of the module's classes, and a class that other files use also keeps its special methods (`__len__`) and base classes. A method may move into a base class of the same file. Every public name of a module is kept, whether a project file uses it or not (`get_public_names`): a library's users and the commands in `pyproject.toml` are not in the graph. Imports only count in an `__init__.py` or `__all__`, and names from loops or under `if __name__ == "__main__"` do not count. Members of classes that nothing uses may still change.

**Later:** a test that imports a package also covers the modules its `__init__.py` imports (2.7, found on python-attrs/attrs).

### 4.3 SonarQube: `services/sonarqube.py` (extended)

- `run_sonar_scan` takes a new `test_paths` parameter. Sources go to `--sonar-sources` and tests to `--sonar-tests` (comma-separated relative paths), so test files are not judged by the rules for source code.
- `get_sonar_issues` pages through the results (`ps=500`, `p=1..n`) and collects every issue.
- Each issue's `component` (`project_key:shop/cart.py`) is turned into a file path.
- The v1.0 single-file call uses the same functions unchanged (`tests=None`).
- **Caution:** if the same `project_key` is used first for a project and then for a single file, SonarQube replaces the project's contents with the last scan. The results stay correct, but the history in the SonarQube interface looks mixed. Use different keys for project and single-file analysis.
- SonarQube cannot analyze files with syntax errors, so they show no issues. Their score may be 100, but they are marked `passed: false` and `parse_error: true`.

**Later:** the scanner runs on a temporary copy of the Python files only, so a project cannot configure it (2.7, section 9).

### 4.4 Scoring: `scoring.py` (extended)

- **File score:** the v1.0 formula, `100 - penalty` (at least 0). If an issue has several impacts (for example HIGH reliability and HIGH maintainability), it is penalized once, at its most severe impact. **Later:** up to 3.4.0, each impact was penalized, so such an issue counted twice.
- **Threshold: 96** (previously 99). It means: no MEDIUM or worse issue, and at most two LOW issues. At 99, a single LOW issue started a Claude call; in project mode that would mean many calls for trivial issues.
- **Project score:** the mean of the source file scores, rounded down. So the project never shows 100 while any file has an issue (100, 100, 100, 98 → 99.5 → 99).
- **Project passes** only if every source file reaches the threshold. The mean alone could hide one bad file.
- **Rollback rule:** if the project's **total penalty** goes up, everything is restored. This is the project version of v1.0's "the score went down" rule.

### 4.5 Sandbox: `services/sandbox.py` (extended)

Since 4.3.1 `services/sandbox.py` holds the limits, the project copy and the verdict, and `services/docker.py` runs the container. Running pytest is in `languages/python/pytest_runner.py`, and comparing runs in `project/test_runs.py`.

```python
run_project_tests(project_root, project_files, overrides, test_timeout, sandbox_config) -> bool
# overrides: {relative_path: code}, the candidate code and generated tests
```

- Source and test files are copied to a temporary folder, keeping the folder structure. Files in `overrides` are written with the candidate content.
- The container runs `python -m pytest` with `PYTHONPATH=/app`.
- The existing safety settings stay: no network, read-only file system, dropped capabilities, a non-root user.
- Exit codes are read as in the v1.0 fix.
- New setting `project_test_timeout` (default 120 seconds).

**Implementation notes (2.3):**

- Only `.py` files and the pytest settings files in the root (`pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`) are copied. Data files that tests read, such as JSON or CSV, are not copied, so such projects fail the baseline. **Later:** data files up to 1 MB each are copied (2.7).
- Paths in `overrides` cannot leave the sandbox folder (`../` is refused).
- A full test run of the sample project takes about one second.

**Known limit:** the sandbox has only the standard library and pytest. Projects with third-party dependencies fail the baseline, and `baseline_failed` says so. Users can set `sandbox.image` to an image of their own with the dependencies. Automatic `pip install` needs the network and is out of scope. **Later:** dependencies are installed into a cached image automatically; only that build has network access (2.7). **Now:** see "Dependency images" in section 9.

### 4.6 Claude prompts: `services/prompts.py` (extended)

```python
create_project_fix_prompt(file_path, source_code, issues, context) -> str
```

The prompt contains:

1. The file to fix and its issues.
2. **Modules it uses:** the public API signatures of the project modules it imports. Signatures only, not the full source, to save tokens.
3. **Files that use it:** the names that dependent files use from this module, as a list of "these signatures must not change".
4. The context text is limited by `max_context_chars` (default 8000).

Each file gets its own Claude call. The isolation settings of v1.0 are kept.

**Later (edits):** Claude no longer returns the whole file. It answers with `<edit>` blocks (`<search>` lines copied exactly from the source, `<replace>` lines), or `NO_CHANGES`. `edits.apply_edits` builds the complete candidate from them: each search must match whole lines exactly once, the edits apply in order, and the candidate keeps the source's line endings. Every later check still runs on the whole candidate. Why: the answer used to cost as many output tokens as the file had, whatever the size of the fix. On xmltodict (714 lines) one renamed loop variable took 9,423 output tokens and 46 seconds, and at that speed a file over about 70 KB could not be returned within `llm_timeout`. Fixes have their own system prompt (`FIX_SYSTEM_PROMPT`); generated tests are still whole files.

### 4.7 File handling: `services/file_manager.py` (extended)

```python
create_manifest(project_root, relative_paths) -> dict[str, str]   # path → sha256
find_changed_files(project_root, manifest) -> list[str]
create_backup_set(project_root, project_key, relative_paths, score) -> str
restore_backup_set(backup_set_path, project_root) -> None
```

- **Backup sets** are kept under `ENGINE_ROOT/backups/<project_folder>/score_<n>.<timestamp>/`, with the folder structure and a `manifest.json`. v2.0 backups are never written into the user's project; v1.0 behaviour is unchanged. **Later:** backups and reports moved to the per-user data folder (2.7).
- **Restoring:** each file is first written under a temporary name and then moved into place (`os.replace`), so an interrupted write is unlikely to leave a broken file.
- After a restore, every file's hash is compared with the manifest. On a mismatch an error is raised, and the backup set stays on disk.
- `prepare_project_files` only accepts existing files. It never creates new ones, because a backup set cannot undo a file that did not exist before.
- Manifest and payload paths cannot leave the project root (`resolve_project_path`).

### 4.8 Reporting: `reporting.py` (extended)

The project report is written to `reports/<project_folder>/_project/score_<n>.<timestamp>.json`. It holds:

- the project score, the threshold, whether it passed, and the total penalty;
- the score, penalty and issues of each file;
- a graph summary: number of modules, import edges, cycles, untested modules, dynamic import warnings.

The v1.0 reuse rule (same content → same report) is kept. **Later:** every run writes its own report (2.7).

### 4.9 Where tests come from, and the approval rule

The test source is decided for each changed module:

- An existing test imports the module directly → `existing`.
- Otherwise Claude generates tests for the module → `generated`. They live in the sandbox as `tests_generated/test_<module>.py`.

The rule for applying:

- If **every** changed file is `existing`, the changes are applied automatically once they pass all checks (as in v1.0).
- If **at least one** file is `generated`, the result is `review_required` and no file is written. Because changes are all or nothing, the approval covers the whole change set.

### 4.9.1 Stage 2.4 (with existing tests)

- **Choosing files:** each attempt takes only failing files, lowest score first, at most `max_files_per_run`.
- **Skipped files:** files with syntax errors (`parse_error`) and files without an import name (`no_module_name`). (In 2.4 untested files were skipped too, as `untested_file`; from 2.5 on, tests are generated for them.)
- **New status `no_eligible_files`:** returned when none of the remaining failing files can be improved automatically. Changes applied until then are kept and shown in `files[].changed`.
- **Reasons a candidate is rejected:** `llm_failed`, `invalid_syntax`, `unchanged`, `api_break: ...`, `tests_failed`, `tests_failed_in_combination`. **Later:** `comments_removed: ...` when a candidate drops a comment that is not within one line of a reported issue (rule S125 exempt), so a fix cannot delete a license header. **Later:** `invalid_edits` (the answer is neither edit blocks nor `NO_CHANGES`), `edit_not_found: ...` and `edit_ambiguous: ...` (a search matches no place or several places). All three are retried with a note saying what was wrong.
- **The project is scanned again** after each apply, because a removed import can change the graph.
- **Real end-to-end result:** on the sample project (now `examples/shop-project`), 85 → 100. Four files were changed together in one attempt, with no rollback. It took about 71 seconds: about 27 for four Claude calls in a row, about 40 for two SonarQube analyses, and about 2 for the sandbox.

### 4.9.2 Stage 2.5 (generated tests and approval)

- **Generating tests:** for a target file without tests, Claude writes tests that import the module by its package path (`shop.receipt`). They are checked with `validate_test_code` and then run on the current code in the sandbox (baseline). A test that fails is regenerated up to `test_generation_max_attempts` times.
- **Import name of a nested project:** a path that is no valid import, such as `apps/order-service/src/shop/price.py`, is imported by its shorter name (`shop.price`). Only the run of the generated tests gets that folder on `sys.path`, after the project root. Without a name that is sure to load the file, it is skipped as `no_import_name` before any Claude call.
- **One try per run:** if generation fails, the file is skipped for the rest of the run with `test_generation_failed`.
- **Tests are not written to the project:** generated tests are only used as overrides in the sandbox. No `tests_generated/` folder appears in the project.
  - Since 3.3, the user setting `save_generated_tests` saves the tests of an approved change set after the changes are applied: as new files (never over an existing one) in the folder that holds most of the test files pytest collects (`--collect-only` in the sandbox, so `testpaths` counts); files pytest still does not collect are removed again. The project's suite then runs once with them, under the project's own pytest settings; if it fails, the saved files are removed again, so a saved test can never break a later baseline. It is a user setting only, because it writes new files into the project.
- **Approval:** if even one candidate is `generated`, the result is `review_required` and no file is written. The response carries `changes`, `generated_tests`, `project_key` and `project_root`.
- **The `apply_approved_changes` input is untrusted:** the payload passes through Claude, so its paths, field types and duplicates are checked. Generated test paths can only be `tests_generated/test_*.py`. Changed paths must be source files of the project.
- **New statuses:** `invalid_payload`, `invalid_tests`, `invalid_proposal` (for example an API break), `candidate_failed`. In all of them, no file is written.
- **Real end-to-end result:** an untested `shop/receipt.py` was added to the sample project. `improve_project` → `review_required` (5 files, 1 generated test file) → `apply_approved_changes` → `completed`, project score 85 → 100. About 2 minutes in total. The diffs were small and correct.

**Later:** approvals carry a `review_id` that binds them to the exact proposal (2.7). Since 2.8 the engine keeps the proposal itself under that id, and the apply tools take only the id.

### 4.10 New MCP tools: `mcp_server.py`

```python
analyze_project(project_root, project_key) -> dict

improve_project(project_root, project_key) -> dict

apply_approved_changes(
    changes,            # [{"path", "proposed_code", "original_hash"}]
    generated_tests,    # [{"path", "code"}]
    project_key,
    project_root
) -> dict
```

**`improve_project` response:**

```json
{
    "status": "completed | already_passed | review_required | max_attempts_reached | no_eligible_files | source_changed | baseline_failed",
    "initial_project_score": 92,
    "final_project_score": 100,
    "passed": true,
    "attempts": 1,
    "max_attempts": 3,
    "rollbacks": 0,
    "files": [
        {"path": "shop/cart.py", "initial_score": 96, "final_score": 100, "changed": true, "test_origin": "existing"}
    ],
    "rejected_candidates": [
        {"path": "shop/pricing.py", "reason": "api_break: apply_discount(price, rate)"}
    ],
    "report_path": "...",
    "backup_path": "..."
}
```

With `review_required`, the response also carries `changes` and `generated_tests`. Claude passes this payload to `apply_approved_changes` unchanged.

**`apply_approved_changes` works in this order:**

1. Payload check → `invalid_payload`.
2. Manifest check. If any file changed meanwhile → `source_changed`.
3. Checking the generated tests → `invalid_tests`.
4. Baseline tests (with the generated tests) → `baseline_failed`.
5. Checking the candidates (syntax, API breaks) → `invalid_proposal`.
6. Candidate tests → `candidate_failed`.
7. Current analysis, backup set, writing the files.
8. Analysis again. If the penalty went up, everything is restored → `rolled_back`.

### 4.11 New settings: `config.json`

```json
"max_project_files": 200,
"max_files_per_run": 10,
"max_context_chars": 8000,
"project_test_timeout": 120
```

## 5. Out of scope for v2.0

- Files that are not Python.
- Installing dependencies inside the sandbox automatically. **Later:** done through cached dependency images (2.7).
- Resolving dynamic imports.
- Rewriting several files in one Claude call. Each file is handled on its own and sees the others as context.
- A lasting mapping of project keys. Left as separate work.
- A lock against two `improve_project` calls at the same time; recorded as a risk. **Later:** one run per project, with a lock file (2.7).

## 6. Stages

Each stage is its own commit, and the unit tests run at the end of each stage.

| Stage | Content | Verification |
|---|---|---|
| 2.1 | `project_scanner`, `dependency_graph` | Unit tests (pure Python, no external services) |
| 2.2 | Multi-file SonarQube scans with paging, scores per file, project report, `analyze_project` | Unit tests + a real SonarQube analysis of a multi-file sample |
| 2.3 | Project sandbox, manifest, backup set | Unit tests + a real Docker run |
| 2.4 | `improve_project` (existing tests, automatic apply, rollback of everything) | Unit tests + a real end-to-end run |
| 2.5 | Generated tests, `review_required`, `apply_approved_changes` | Unit tests + a real approval run |
| 2.6 | Skill updates, sample project, README | Behaviour tests in Claude Code |

**Sample project:** a small package of three or four modules that import each other, for example `shop/pricing.py` ← `shop/cart.py` ← `shop/checkout.py`, with deliberate SonarQube issues and one module without tests. It is `examples/shop-project` today.

## 7. Decisions on the former open questions

1. **Project score:** the mean of the file scores, rounded down (`math.floor`). The project passes only if every file reaches the threshold, so a mean of 99.5 never shows as 100 while a file fails.
2. **Skills:** no separate Skills were written. The existing `analyze` and `improve` Skills choose between file mode and project mode. The Skills are versioned in the repository.
3. **v1.0 tools:** kept as they are. `tests/integration/integration_external_project.py` checks them for real with a temporary sample project.

## 8. Stage 2.6 notes

- `analyze` Skill: `analyze_project` when the request is about a project, a folder or dependencies; `analyze_code` for a single file. Project output shows failing files, import relations, untested files and cycles.
- `improve` Skill: every status of project mode, why candidates were rejected, and rollbacks. In the `review_required` flow the change set is approved as a whole; there is no partial approval, and the payload goes to `apply_approved_changes` unchanged.
- A `README.md` in the root, and the requirements files.
- **Behaviour tests in Claude Code:** each prompt ran in a fresh `claude -p` process with only this MCP server loaded, on the sample project.
  1. "Analyze this project" → `analyze` Skill, `analyze_project`. Project score 85, a table of files, import relations, untested files. About 40 seconds.
  2. "Analyze cart.py" → `analyze_code`, the same project key, no change to the file.
  3. "Improve this project" → `improve_project` → `review_required`. The diffs of 5 files were shown, no file was written, and approval was asked for the whole set. The model pointed out on its own that changing `rate == 0.0` to `not rate` changes the behaviour for `None`. About 2 minutes.
  4. "Yes, I approve" (same session) → one `apply_approved_changes` call, `completed`, 85 → 100. The payload sent was exactly what `improve_project` returned.
- **Skill wording fixed after these tests:**
  - Project root: the folder nearest to the code with a project marker (`pyproject.toml`, `setup.py`, `setup.cfg`, `sonar-project.properties`), not the git root. One repository can hold several projects.
  - Generated tests: the model had summarized long tests instead of showing the code. The rule is now explicit: the full code is shown, and a summary may only come before it. Test 3 was run again, and all 26 tests were shown.
- **Small engine notes left for later** (both fixed in 2.7):
  - Empty `__init__.py` files appeared in the "untested" list.
  - A report with the same content was not written again, so the returned report path could carry an old timestamp.

## 9. Release 2.7 (release preparation)

- **Data folder instead of the engine folder.** An installed engine may live in a read-only place, and several checkouts may share one user. Everything the engine writes goes to `REFINERY_HOME` or the OS data folder. Old `backups/` and `reports/` in the engine folder are not migrated. **Later:** the engine no longer picks an OS folder. A project's reports, backups and run lock live in `<project>/.refinery/`, which ignores itself in git and is never written through a link. What belongs to the user (`config.json`, reviews, scanner work files) lives in the plugin's data folder, `CLAUDE_PLUGIN_DATA`, which the launcher passes on. Reviews stay out of the project on purpose: a cloned repository could otherwise ship a ready-made review.
- **Settings trust levels.** Engine defaults < user files in the data folder < the project's `.refinery.json`. A project is untrusted input (it may be a cloned repository), so it can only set scoring keys and lower limits. Anything that runs or installs code stays with the user.
- **Scanner isolation.** pysonar reads `pyproject.toml [tool.sonar]`, `sonar-project.properties` and `.coveragerc` from its base folder, including the Java path. The scan therefore runs on a temporary copy that holds only the `.py` files, with `--toml-path` pointing at an empty `pyproject.toml`. With `coverage_report` set, the copy also holds a coverage file that `project/coverage.py` writes from the project's own: only line numbers of scanned files, with paths that fit the copy.
- **Dependency images.** The sandbox has no network, so project dependencies are installed while building an image, the only step with network access. `services/project_image.py` does this for every language: a language gives an `ImageRecipe` (base image, Dockerfile, files), and the image's name holds a fingerprint of the recipe, the project and Refinery's version. A new release or changed packages therefore lead to a new image from a freshly pulled base, and the project's previous one is removed; labels say which project an image belongs to. Images of other projects are never removed unasked, also when an update made them useless: `clean_up_docker` lists them and removes what the user chose, and `describe_outdated_images` makes Claude mention them after a build and in `check_setup`. When a build fails and an image with the same recipe is there (no internet, for example), that one is used and `sandbox_notes` says so. The project is part of the name so that cleaning up after one never removes another's image; Docker shares the layers anyway. For Python, the version comes from `requires-python`, and packages that only exist for Windows are left out. Nothing is stopped because a package list could not be read: the tests run first, and only when a module is missing does `TestRunner.explain_failure` say what to do.
- **Two test runs per check.** The project's suite runs as configured (its `testpaths` and `addopts` are respected). Generated tests run separately with `addopts` cleared and explicit paths, and must collect at least one test (exit code 5 fails). Without this, a project's `testpaths` could silently skip the generated tests.
- **One workflow.** `improve_code` is `improve_project` with `only=[file]`. The single-file path had its own test runner, backups, reports and approval tool, and had drifted (it wrote files non-atomically). Running one file through the project workflow checks it with the whole test suite; the price is a slower run on a large project. The file limit does not apply to such a run, or to applying its change set.
- **Review ids.** A proposal waiting for approval is saved as `<data>/reviews/<review_id>.json`, and the apply tools take only `project_root` and `review_id`. Claude never has to pass the code back, so a long change set cannot drift on the way, and it costs its tokens once instead of twice. (2.7 sent the whole payload back with an HMAC over it.) A review is deleted once it is applied, rolled back or out of date. This protects the proposal in the conversation, not against someone who can write the data folder.
- **Errors for the user.** The MCP library only passes `ToolError` messages to the client. Setup, validation, lock and backup errors are converted to `ToolError`; any other exception stays generic, so internals do not leak.
- **Long runs.** Claude Code stops a tool call after 30 minutes without a response or progress notification. The workflows report their steps, and a heartbeat repeats the last step every 5 minutes.
- **Encodings.** Python's own rules (`tokenize.detect_encoding`) decide how a file is read; it is written back in the same encoding, keeping a BOM. Changes are encoded before any file is written, so an encoding problem in one file stops the run before the first write.
- **Claude Code plugin.** The engine ships as a plugin from a marketplace in the same repository, so one install brings the server, the Skills and the settings. Claude Code installs no Python dependencies for plugins, so `engine/bootstrap.py` (standard library only) creates a venv in `CLAUDE_PLUGIN_DATA`, keyed by a hash of `requirements.txt`. On Windows `bin\python.exe` is a copy of `Scripts\python.exe`, and the scanner is looked up through `sysconfig` instead of next to the executable. The token is a `sensitive` user setting passed to the server as `SONAR_TOKEN`; unset settings arrive empty or as an unreplaced `${...}` and are treated as missing.
- **Launcher instead of a SessionStart hook.** The first version installed the venv from a SessionStart hook. Claude Code starts plugin MCP servers in parallel with that hook, gives them 30 s and does not retry a failed stdio server for 15 minutes, so the first session never had the tools. Now `.mcp.json` starts `bin/refinery-server` (a shell script, or the `.cmd` next to it, which Windows picks for the extensionless command). It finds Python 3.12+ and runs `engine/launcher.py`, passing the data folder as an argument (a `CLAUDE_PLUGIN_DATA` entry in `env` arrives unreplaced; arguments are replaced). With a ready venv the launcher runs the server directly. Otherwise it answers `initialize` itself at once, with `tools.listChanged`, lists only a `check_setup` that reports the progress or the failure, installs in a thread, initializes the real server with the client's own parameters, and then passes every line through after sending `notifications/tools/list_changed`. Claude Code then loads the real tools in the same session. The handshake uses the client's protocol version, so a first session runs on the older protocol Claude Code falls back to; later sessions talk to the server directly.
- **Name and layout.** The project is called Refinery. The plugin folder `plugins/refinery` holds only what runs; unit tests are in `tests/`, the integration scripts in `tests/integration/`, and the sample project in `examples/shop-project/`, so installing the plugin downloads no tests.
- **Verification.** The unit tests run on Windows and on Linux (Python 3.12 container, non-root user); `.github/workflows/tests.yml` runs them on Windows, Linux and macOS. End-to-end runs with SonarQube, Docker and Claude were done on Windows.

## 10. JavaScript and TypeScript improvements (4.1)

- **One workflow, two readers.** Improvement, approval, rollback and backups are the same code for every language. The run's `target` in the config decides what `scan_project` returns and which sandbox is prepared; checks on one file go by its extension. Since 4.2 the readers are files or folders in `languages/` behind one interface (`languages/base.py`), and the dependency graph knows every file by its path; see [ARCHITECTURE.md](ARCHITECTURE.md). Since 4.3 the fix checks, the test runs and the generated tests are parts of a language too.
- **One run, one target.** JavaScript and TypeScript count as one, because they import each other and share their tests. Python never does.
- **A module is its path.** There are no module names to work out. Imports are followed through index files (`export * from`), so a test that imports `../src` covers the file that defines the name. Aliases come from `tsconfig.json` or `jsconfig.json`; those that only a Vite or Jest config knows are not seen, and such an import counts as a package. The file is then at worst skipped for having no tests.
- **What counts as a test of a file.** It imports the file for more than its types, does not replace it by a mock, and had a test that passed on the original code.
- **Every export is protected,** unlike in Python. Frameworks load files by the names they export, and nothing in the project shows it. `readonly` and `Readonly<...>` may be added to a parameter, and a missing type may be filled in.
- **tree-sitter reads the syntax only.** The type check in the sandbox covers the rest. Errors the project already had are known by file, code and message, because line numbers move.
- **Jest and Vitest write next to the code** (temporary config files, caches), so `/app` is a copy in the container's memory and the host's copy is mounted read-only at `/src`. The packages are linked into a real `node_modules` folder one by one, because Vite writes there too.
- **JSON reports instead of JUnit.** Both tools write the same JSON format without an extra package, which JUnit would need for Jest.
- **The project's `test` script is never run.** It can do anything. Only `--config` and `--experimental-vm-modules` are read from it.
- **Packages** come from `package-lock.json` only, from the npm registry only, with `--ignore-scripts`. The image is keyed by the lock file and the dependency part of `package.json`. `.npmrc` may hold a token and is not copied.

## 11. Asking first

- **Nothing is written without a yes.** `review_all_changes` is on by default. Tests only show what they cover, and people who install the plugin do not expect a tool to change their code because they asked for "an improvement". Only the user's own settings can turn it off, never a project's.
- **One question.** Tested changes are collected in `ImprovementRun.proposed`. Files whose fix was refused get their next attempts first, tested together with the collected ones; other files are not added, so a review stays within `max_files_per_run`.
- **Approving some files is safe,** because `apply_change_set` repeats every check and runs the tests on exactly the approved files.
- **The conversation gets diffs.** The review file in the data folder holds the complete code, which is what is applied.
- **`improve` always analyzes again,** also right after `analyze`. Reusing that report would save 15 to 20 seconds, but fixes based on an outdated report are worse than waiting.
- **After an analysis, every fix goes through the improve Skill.** Without that rule, Claude edited the file itself when the user asked for a single issue.

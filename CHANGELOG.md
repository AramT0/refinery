# Changelog

Refinery is still in development, so its versions start with 0: `0.features.fixes`. A higher middle number brings new features or changes how something works, a higher last number only fixes. Until 23 December 2026 the versions were written without the 0 in front: 5.0.0 is now 0.50.0, and 4.6.1 is 0.46.1.

## 0.93.2 (2026-12-25)

### Fixed
- **The SonarQube token could go to a proxy,** when `HTTP_PROXY` was set without an exception for the user's own computer. SonarQube on the same computer is now always reached directly.
- Files that the tests write, such as a coverage report, could count as the branch's own code. The skill now leaves them out when it writes the settings.
- Projects whose tools ask Git for the version failed, because the copy has no Git history. The skill now gives them a version.
- When main does not have a code folder of the settings, for example because the branch renamed it, the answer now says that all of its code counts as new.

## 0.93.1 (2026-12-25)

### Fixed
- On a team's SonarQube server, an account that is not an administrator got only "Project not found". The answer now says which rights are missing, and the README says how an administrator sets them.
- Two checks of the same project at the same moment could stop each other while they downloaded main.
- On Windows, copies with very long file paths were not deleted.

## 0.93.0 (2026-12-25)

### Added
- Every issue comes with SonarQube's severity, and the most serious ones are listed first.

### Fixed
- **Git hooks of a project could read the SonarQube token,** when the user had told Git to use a folder of the project for them. A check now runs no hooks, and Git does not get the token.
- A step that prints without end could fill the disk. It is now stopped after 100 MB.
- A branch with a new file could not be checked when the settings name that file in `sonar.sources`.
- The start script for macOS and Linux also finds Python 3.14 and 3.15.

## 0.92.0 (2026-12-25)

### Changed
- **Claude Code itself asks you to approve a project's commands,** and shows them. Before, only an instruction told Claude to wait for your yes. Your earlier approvals stay valid.

### Fixed
- The bar shows the number of tests also when the test tool prints colors, and the largest one when there are several.
- The answer says so when a project has symlinks and the computer cannot copy them, as is usual on Windows.
- **A project could read the SonarQube token:** its settings could name a program that the scanner starts, with `sonar.nodejs.executable`. Refinery now refuses this setting.
- A branch with the project's first tests, or with a new code folder, could not be checked, because SonarQube did not find that folder on main.
- In a fork, the branch was merged with the fork's own main. Now it is the original project's, when Git knows it as `upstream`.
- When a download failed, the answer could blame the branch, because Docker remembered an older install of main.
- Projects of checks that were stopped before the first scan stayed in SonarQube forever. Now a later check removes them after a day or two; those of older versions have to be deleted by hand.

## 0.91.0 (2026-12-25)

### Added
- **A detailed report** after every check and scan: the steps with their times, every problem with its meaning and a way to fix it, what the tests cannot see, and what exactly was checked.

### Changed
- The README leads a new user through the whole setup, with the choice of SonarQube's rules, a server that your team already has, and a first try.
- The README explains both skills step by step, and says many things in plainer words.

## 0.90.0 (2026-12-25)

### Added
- **A bar above the message box** shows the answer of the last check, with buttons to check, scan and see the details. It appears with the first check of a session, and turns grey when the project has another commit than the checked one.

### Changed
- The skills have the names of the bar's buttons: `merge-ready` is now `check`, and `scan-only` is now `scan`. Type `/refinery:check` or `/refinery:scan`, or ask as before.

## 0.83.1 (2026-12-25)

### Changed
- `refinery-check.json` stays on your computer. Claude tells Git to ignore it there, and no longer suggests committing it. Files that are already committed keep working.

### Fixed
- **On Windows, a project can no longer run its own `git.exe`** or `docker.exe` in place of the real one, before you approved anything.
- A check keeps its answer when SonarQube fails to delete the temporary project afterwards.
- A cancelled check also stops the programs it started. Copies that a Docker check left behind are removed after a day.
- When SonarQube finds more issues than the answer lists, the answer says so.
- `https://localhost` as the SonarQube address uses port 443, not 80.

## 0.83.0 (2026-12-25)

### Added
- **`scan-only`:** the same check without tests, coverage and start, for a quick look at the new code with SonarQube. Its answer is PASSED or NOT PASSED, never READY.
- **Local runs:** with `"run": "local"` in `refinery-check.json`, the commands run on your own computer instead of in a container. That is for Windows and Mac programs, and for tests that need a screen, a local database or the internet. There is no protection, so the approval warns about it. The commands run with `sh` on every system (on Windows the one from Git), so a project needs only one settings file.
- **Fix options:** after NOT READY or NOT PASSED, Claude offers ways to fix the problems, and changes nothing before you choose one.

### Changed
- The `check` skill is now called `merge-ready`: type `/refinery:merge-ready`, or ask as before. Its tool is called `merge_ready`.

### Fixed
- With Docker Desktop on Linux or under WSL, the scanner looks for a SonarQube on `localhost` in the right place.
- On Linux systems that keep new files private, the scanner may read the copy of the project.

## 0.82.0 (2026-12-24)

Refinery now does one thing: it checks whether a branch is ready to merge.

### Removed
- **The old engine**, with its file scan, import map, scores, reports, backups and generated tests, and the `analyze` and `improve` skills. Claude reads and fixes code in every language itself, and Git does the undoing. The last version with the engine is 0.81.0.
- The settings for the passing score and the points per issue. The SonarQube token and URL stay.
- The plugin's own Python environment. It needs no packages anymore, so it starts at once.

### Changed
- `.refinery.json` and the `.refinery` folder in a project are not used anymore and can be deleted. Backups of the old engine are in `.refinery`, so look there first.

## 0.81.0 (2026-12-24)

The branch check does what a CI server and SonarQube do together.

### Added
- **SonarQube is part of the branch check.** After the tests, it scans main and then main with the branch in a temporary project, so the quality gate judges only the code that the branch changes, with the free SonarQube too. The test coverage goes with it. The answer lists the new issues and names the quality gate and rule sets. Set `sonar` and `coverage` in `refinery-check.json`; without them, the check runs without SonarQube and says so.

### Changed
- The check is now a tool of the plugin (`check_branch`), so that it can use the SonarQube token of the plugin's settings without showing it to Claude.
- Commands that were approved before have to be approved once more.

## 0.80.0 (2026-12-24)

A new, much smaller way to check code starts here: is my branch ready to merge? The versions 0.52 to 0.79 were skipped.

### Added
- **The check Skill: is my branch ready to merge?** It merges the branch with the newest main in a temporary copy, and installs, builds, tests and starts the project in a Docker container, for any programming language. The project's commands are in `refinery-check.json` and run only after you approved them. It is the first step of a smaller Refinery (see [docs/BRANCH_CHECK.md](docs/BRANCH_CHECK.md)); analyzing and improving work as before.

## 0.51.0 (2026-12-23)

Refinery can analyze four more languages.

### Added
- **Java, Kotlin, Go and PHP can be analyzed,** alone or together with the other languages, with a score and SonarQube's ratings for each. They cannot be improved yet, and Refinery says so instead of offering it. A file with a syntax error is reported as not analyzed, also in Java, where SonarQube itself shows it without any issue.

### Changed
- A project that holds files of these languages now gets them in its score and in the 200 files per language. Use `exclude` to leave them out.

## 0.50.0 (2026-12-23)

Refinery asks before it changes your code. The test sandbox fits the project, and every release brings a fresh one.

### Changed
- **Breaking: nothing is written without your yes.** `improve_project` and `improve_code` prepare and test the fixes and return them for approval (`review_required`). Changes to Python files that had tests used to be written without asking. To have that back, set `review_all_changes` to `false` in your `config.json`; a project cannot do it.
- **Breaking: a review holds the changed lines of each file (`diff`)** instead of whole files (`proposed_code`, `original_hash`), which filled the conversation. The full change set is still kept under its `review_id`.
- A refused fix is tried again before you are asked. Until now a run that needed approval ended after its first attempt. If a retry fails for another reason, such as Docker having stopped, you still get the fixes that are ready (`stopped_early`).
- **The analyze Skill ends with the next step,** and every fix after it goes through the improve Skill, also for a single issue. Claude could edit the file directly, without tests, backup and a new analysis.
- **Every project has a Docker image of its own for its tests.** It is built again with each Refinery version and when the packages change, from the newest base image; the project's previous image is then removed. Python used one image for all projects, which was never renewed. The first improvement run of a project after an update takes longer. Without internet, the earlier image is used, and `sandbox_notes` in the result says so.
- **The Python sandbox has more room:** 2 CPUs instead of half a one, 1 GB of memory instead of 256 MB, and a test run may take 300 seconds (`project_test_timeout`) instead of 120. Tests ran up to 40% faster, and jmespath's no longer run out of memory.
- `sandbox.image` in your `config.json` is the base of the image now. Any image with Python and pip works; Refinery adds pytest and the packages. The default is `null`: the official Python image.

### Added
- **Choose what to improve and what to apply:** `improve_project` takes the `files` you want fixed, and `apply_approved_changes` the `files` you approve.
- **`clean_up_docker` removes Docker images Refinery no longer needs.** It lists them first, with project, size, age and why they are outdated, and removes only those you agree to. Claude mentions outdated images after it built a new one for a project, and in `check_setup`. Images that Refinery did not make are never listed or removed.
- **The sandbox uses the Python version the project asks for** (`requires-python`, or the settings of Poetry or `setup.cfg`), from 3.9 to 3.15. It was always 3.12, which is still the choice when it fits.
- **When the tests miss a module, `hint` in the result says what to do.** Packages that only exist for Windows, such as `pywin32`, are left out of the Linux sandbox, and `sandbox_notes` names them.

### Fixed
- A project whose package list Refinery cannot read is no longer stopped before its tests ran. They may not need the packages (since 0.46.1).
- An image name in `sandbox.image` that was not on the computer was given to Refinery's own image with Python 3.12.

## 0.47.0 (2026-12-22)

Fixes cost less: about 30% fewer tokens for the same fixes, measured on 10 files of three projects, and fewer requests. No settings or tool arguments changed.

### Changed
- **Claude gets only the parts of a large file that its issues are about:** the functions around them, and every line that is not indented (imports, names, the first line of each function). In a file of 787 lines, one request went from 10,759 to about 4,100 input tokens. Its edits are applied to exactly what it saw, and the checks still see the whole file. A small file, an issue about the whole file and every retry still get all of it.
- **Claude is no longer asked a second time about issues it left open** after an applied fix. In tests on real projects that request never fixed one, and it cost about as much as the first. Refused fixes, failed requests and new issues still get another try, and so does a new run.
- Claude gets the issues of a file as a short list, without severity and status.

### Fixed
- **A good fix is no longer thrown away because Claude shortened a line next to it.** When that line does not change and only one place in the file fits, Refinery completes it from the file. Before, all fixes of that file were refused and asked for again.
- **Your own output style no longer gets into Refinery's Claude calls.** A style such as "Explanatory" asked for explanations in every call, which cost tokens and could end up in the answers.

## 0.46.1 (2026-12-22)

The fixes of an audit of 0.46.0.

### Changed
- **Requests to SonarQube are much faster on Windows.** They share one connection now. Each new one to `localhost` took 2 seconds, for every rule in a report.
- A project that lists its packages only in `setup.cfg`, `setup.py`, a `requirements/` folder, `[tool.uv]`, `[tool.pdm]` or a "dynamic" `pyproject.toml` gets a message that says so, like one for Poetry.

### Fixed
- Every way to include another file in a `requirements.txt` works, such as `-r base.txt  # shared`, `-rbase.txt` and `--requirement=base.txt`. Its packages were left out silently.
- The name of an open file (`with open(...) as file`) no longer counts as a public name, so a fix may remove it.
- `from .module import *` in an `__init__.py` is protected, because it passes names on.
- The analyze Skill writes the approved coverage commands in one way, so it does not ask again when only the slashes differ.

## 0.46.0 (2026-12-22)

The analyze Skill can measure the test coverage itself, and the fixes of two more quality audits.

### Added
- **The analyze Skill offers to run your Python tests with coverage** before it analyzes a project, when the coverage file is missing or older than the code. It asks first, because this runs the project's code on your computer, and remembers the answer per project and command. See "Test coverage" in the README.
- **A Python fix can no longer hide an issue.** A change that adds a comment such as `# NOSONAR`, `# noqa` or `# type: ignore` is refused, as in JavaScript and TypeScript.
- A project that lists its packages only for Poetry gets a message that says what to do. Its tests used to fail without a reason.
- The README has a command that removes old sandbox images.

### Changed
- **Every public Python name is kept,** with its signature, whether a project file uses it or not: users of a library, or a command in `pyproject.toml`, may need it. An issue that only such a change could fix stays for you to decide.
- `analyze_project` leaves clean files without issues out of its answer and counts them in `clean_files_left_out`. The saved report still has every file.
- SonarQube from `compose.yaml` starts again after a restart of the computer.

### Fixed
- **`requirements.txt` files with hashes work,** as `pip-compile --generate-hashes` and `poetry export` write them. So do files that Windows PowerShell saved as UTF-16 or with a byte order mark; their packages were left out silently.
- **Hooks of your own Claude Code plugins no longer run in Refinery's Claude calls.** They could change the answers and cost extra tokens in every call.
- Python names made by `type`, a loop, `with`, `match` or `except*` are protected when another file uses them.
- JavaScript and TypeScript exports in a `namespace`, and `module.exports` inside an `if`, are protected.
- A setting under `sandbox` with the wrong type, such as `"memory": 512`, is explained. A `config.json` with a byte order mark is read.
- The report shows the right code line in files with a form feed (a page break).
- A Python environment is left out whatever its folder is called.
- A fix in a file with mixed line endings keeps the ones most lines have.
- Coverage from tests that ran in a container is found in projects with a `src` folder, and a coverage file with an unknown encoding no longer stops the analysis.

## 0.45.0 (2026-12-22)

SonarQube gets the test coverage of Python projects, so its quality gate can judge real numbers.

### Added
- **SonarQube gets your test coverage.** Set `coverage_report` to the coverage file of your Python tests (Cobertura XML, for example from `coverage xml`), and the quality gate's coverage condition judges real numbers instead of 0%. Refinery does not run the tests itself. A file that is missing, damaged or older than the code is left out, and `test_coverage` in the report says why. See "Test coverage" in the README.

### Changed
- The note about missing coverage is in `test_coverage.problem` now, not in `sonar_quality_gate_problems`.

### Fixed
- The JavaScript and TypeScript test report is written to a folder of its own in the sandbox, which only the sandbox user can open, instead of `/tmp`.
- Two regular expressions that SonarQube reported: one is faster on unusual input, the other is clearer. They match the same text as before.

## 0.44.0 (2026-12-22)

The fixes of a quality audit of 0.43.2, and the reasons for a failed quality gate.

### Added
- **The report says why SonarQube's quality gate failed.** `sonar_quality_gate_problems` has a sentence for each failed condition, and the readable report lists them. A failed coverage condition comes with a note that Refinery does not send test coverage to SonarQube.

### Fixed
- **A fix can no longer break a file that uses a `_private` name.** Such a name is protected as soon as another file uses it. Scripts that import a file next to them (`from helpers import load`) are seen now, so those names are protected too.
- **Stopping a run (Esc) stops it.** The run ends at its next step and changes no more files. A Claude call or test run that is already going finishes first.
- **A run that fails halfway says what it already changed:** the files, and the backups that undo it.
- **A misspelled setting in your `config.json` is reported,** with the setting you probably meant. It used to be ignored, so `review_all_change` did not turn on the review.
- Two folders with the same SonarQube project key no longer get each other's results.
- The time limit of a Claude call also works with an npm install of Claude Code on Windows.
- A lock file left by a crash no longer blocks scans or the first install.
- A fix that uses too much memory is rejected; it no longer ends the whole Python run as a Docker problem.
- `analyze_code` finds the same syntax errors as `analyze_project`, such as `return` outside a function.
- One damaged backup no longer hides the others; `list_backups` marks it with `damaged`.
- A code folder named `env` or `venv` is analyzed; only real environments (venv, conda) are left out.
- A test name with a rare character such as U+2028 no longer breaks the JavaScript and TypeScript test report.

### Changed
- `max_wait_time` is 300 seconds instead of 60, and the message for a slow SonarQube names it.
- The README says that `exclude` leaves out JavaScript and TypeScript tests, but never Python tests.

### Removed
- Functions and options that only tests used.

## 0.43.2 (2026-12-22)

Internal: the last step of the rework in `docs/ARCHITECTURE.md`. Refinery works as before; no settings or tool arguments changed.

### Changed
- **The workflows are in `engine/workflows/`, one file per job.** `improvement.py` (1,262 lines) is split into choosing files, writing tests, asking Claude, checking a fix, applying it and the result. Its longest function went from 270 lines to 80.
- Settings and progress are in `engine/core/`, scoring is in `engine/project/`.

## 0.43.1 (2026-12-22)

Internal: SonarQube, Claude and Docker are now separate, replaceable parts. Refinery works as before; no settings or tool arguments changed.

### Changed
- **The workflows get SonarQube, Claude and Docker handed in** (`engine/core/services.py`). Only `mcp_server.py` picks the real ones, and a test keeps it that way. Tests hand in stand-ins instead of replacing functions inside the engine.
- Everything the engine uses outside of its own code is in `engine/services/`.

## 0.43.0 (2026-12-22)

A new language can now also be improved by adding its own files, not only analyzed. Improving Python, JavaScript and TypeScript works as before; no settings or tool arguments changed.

### Changed
- **Checking a fix, running the project's tests and writing new tests are parts of a language** (`FixChecker`, `TestRunner` and `TestWriter` in `engine/languages/base.py`). The rest of the engine names no language any more, and a test keeps it that way.
- A new language's changes always need approval, unless it says otherwise.
- The tools' descriptions list what the installed languages can do.
- `known_type_errors` is in every improvement result; it is null when nothing checks the project's types.

## 0.42.0 (2026-12-22)

A language is now one file or folder in `engine/languages/`, and an analysis shows the links between the files of every language. No settings or tool arguments changed.

### Added
- **Project reports show imports, users, tests and circular imports for JavaScript and TypeScript too,** and name their files without tests. Before, only Python had them.
- In a repository with several packages, each package's own path aliases (`tsconfig.json`) are followed.

### Changed
- **A new language needs no change in the scan, the dependency graph or the analysis.** Its file or folder is found by itself. Tests prove it with a made-up language, and fail when that shared code names a language. Improving still knows its languages; that is the next step (see `docs/ARCHITECTURE.md`).
- A run looks at the project's files once, for every language, and all its steps use that result.
- `imports` is null for a file whose imports could not be read. These files are listed in `dependency_graph.unknown_links`.
- Python in the reports' `languages` now also has `excluded_files` and `skipped_file_count`, and `dependency_graph.excluded_files` covers every language.
- A Python project above `max_project_files` no longer stops the analysis of the other languages. As for them, the report then names the files that are missing and has no project score.
- A Python file with a comma in its path, which SonarQube cannot scan, is reported as not analyzed. An improvement leaves it alone.

### Fixed
- An improvement could stop with an internal error when the engine could not read a JavaScript or TypeScript file that SonarQube could.
- `analyze_code` refuses a JavaScript or TypeScript test file that the `exclude` setting matches, like a project analysis already did.

## 0.41.1 (2026-12-22)

### Fixed
- **A fix could hide a bug instead of leaving it visible.** For `prices.sort()`, which sorts numbers as text, Claude once wrote a compare function that sorts them as text too. The behavior was unchanged, so every check passed, and the issue would have disappeared. Claude is now told to leave code that points to a likely bug as it is, in every language.

### Changed
- The improve skill lists the issues that were left for you to decide, each with the likely fix, and warns about a proposed change that only hides one.

## 0.41.0 (2026-12-22)

Refinery improves JavaScript and TypeScript files that have tests. Python improvements work as before.

### Added
- **JavaScript and TypeScript improvements.** `improve_code` and `improve_project` fix these files with the same steps as Python: the project's Jest or Vitest suite must pass in the Docker sandbox, all changes are applied together with a backup, and a worse result is undone. The project needs a `package.json` and a `package-lock.json`.
- **Every such change waits for your approval.** The result's new `review_reason` says why a review is needed.
- **Type check.** In TypeScript projects a change may not add a compiler error. `known_type_errors` counts those that were there before.
- **Every export is protected,** and a fix may not hide an issue with a comment such as `NOSONAR` or `eslint-disable`.
- `improve_project` takes `language` (`python` or `javascript_typescript`) for projects with both. Without it, the Python files are improved as before, and `other_language_files` counts the rest.
- The skipped reason `no_tests`: tests are not generated for JavaScript and TypeScript yet.
- `sandbox.node` settings: the Node.js image and its limits.

### Changed
- The engine needs three more packages (tree-sitter and its JavaScript and TypeScript grammars). The plugin installs them on its first start after the update.

## 0.40.0 (2026-12-22)

Refinery analyzes JavaScript and TypeScript. Improvements still work on Python only. No settings or tool arguments changed.

### Added
- **JavaScript and TypeScript analysis.** `analyze_project` and `analyze_code` also analyze `.js`, `.jsx`, `.mjs`, `.cjs`, `.ts`, `.tsx`, `.mts` and `.cts` files, with the same report. Tests, `node_modules`, build output, minified files and type declarations are not scored.
- **A score per language** (`languages`) in projects with several.
- **Missing files are named.** When SonarQube could not analyze a file, for example because of a syntax error, the report says which and why (`not_analyzed`).

### Changed
- **`project_score` of `analyze_project` can be `null`:** it is only given when every source file was analyzed (`complete`). The status is then `incomplete`, unless a file needs attention.
- **The score of a Python project that also holds JavaScript or TypeScript changes,** because those files now count. The score of the Python part alone is in `languages.python`.
- `max_project_files` counts per language. Too many JavaScript or TypeScript files do not stop the analysis of the others.

## 0.36.1 (2026-12-22)

Refinery now says so when the SonarQube token cannot read the ratings. No settings or tool arguments changed.

### Fixed
- **Missing ratings are explained.** With an analysis token, SonarQube runs the analysis but refuses to hand out ratings and measures (HTTP 403). The report left them out without a reason. It now says why and how to fix it (`sonar_ratings_problem`).
- **`check_setup` tests it too.** The new check "SonarQube ratings" fails for such a token. It is optional: the engine stays ready, because only these details are missing.
- **The setup instructions ask for a User Token.** They only said that the token must be able to run analyses.

### Changed
- The unit tests on GitHub are started by hand instead of on every push.

## 0.36.0 (2026-12-22)

Reports show SonarQube's own ratings next to the Refinery score, and much more detail. The checks that protect Python code are safer. No settings or tool arguments changed.

### Added
- **SonarQube's ratings.** `analyze_project` and `analyze_code` return the A to E ratings for reliability, security and maintainability, per project and per file (`sonar_ratings`), and the quality gate. They stand next to the 0 to 100 score and are never mixed with it.
- **A status per file.** `needs_attention`, `can_improve` or `clean`, with the reasons. BLOCKER and HIGH issues count on their own, because SonarQube can rate a file with a BLOCKER maintainability issue A.
- **Details per issue:** the code line, the rule's name and why it matters, the estimated fix time and a link to SonarQube. Per file: size, complexity and duplication.
- **A readable report.** Every analysis is also saved as a Markdown page next to the JSON file (`readable_report_path`). It ends with the whole project's ratings and score, and how the score was calculated.
- **Before and after.** Improvement results have the ratings before and after, and how many issues were fixed, remain or are new (`issue_changes`).

### Changed
- The analyze skill presents a detailed report instead of a passed or failed verdict. Which files an improvement run works on has not changed.

### Fixed
The seven findings LAN-01 to LAN-07 in `docs/archive/MULTILANGUAGE_DESIGN.md`:
- **A fix can no longer break a method or an `async` function that other files use.** The API check compared only the names and arguments of functions and classes. It now also covers `async`, the methods, properties and attributes of classes, their base classes and the fields of dataclasses. Claude is told which members to keep. (LAN-01)
- **Two functions can use the same import alias for different modules.** One of the modules lost its protection. (LAN-02)
- **Code that Python cannot compile is rejected right away,** for example a `return` outside a function. (LAN-03)
- **Tests can be generated for files in nested projects** whose path is no valid import name, such as `apps/order-service/src/shop/price.py`. A file that no test could import is skipped as `no_import_name` before any Claude call is made. `from shop import price` now counts as importing `shop.price`. (LAN-04)
- **A very long import chain no longer stops the scan** with a `RecursionError`. (LAN-05)
- **Pytest settings of the wrong type** in `pyproject.toml` are ignored with a warning instead of stopping the scan. (LAN-06)
- **Files with an uppercase extension** (`OTHER.PY`) are refused with a clear message in single-file mode, as project mode already skips them. (LAN-07)

## 0.35.0 (2026-12-16)

Fixes cost less and run faster: Claude returns only the lines it changes. No settings or tool arguments changed.

### Changed
- **Fixes come back as edits, not as the whole file.** Claude now answers with only the lines it changes (search and replace blocks), and the engine builds the full file from them, so every check still sees the whole file. Before, a 4-line fix in a 714-line file (xmltodict) made Claude write out all 714 lines: 9,423 output tokens, 46 seconds, $0.14 for that call. The answer's length now follows the size of the fix, and large files no longer risk running out of `llm_timeout`. An answer that cannot be applied is rejected as `invalid_edits`, `edit_not_found` or `edit_ambiguous` and retried with a note. Generated tests are still whole files.

### Fixed
- **Edit answers whose tags sit on a code line are accepted.** Sonnet often closes a block at the end of its last code line (`    )</replace>`), and half of its answers were rejected as `invalid_edits`. A tag at the end of a code line, or code right after an opening tag, is now read as intended, and the prompt asks for each tag on its own line.

## 0.34.1 (2026-12-15)

A scoring fix. No settings or tool arguments changed.

### Fixed
- **An issue that affects several qualities is counted once.** SonarQube can report one issue with several impacts, for example HIGH for reliability and HIGH for maintainability (rule S8510 in the shop sample). Each impact was penalized, so that issue cost 20 points, as much as a BLOCKER. It is now penalized once, at its most severe impact. Scores of files with such issues go up, so a file can pass that failed before; the issues sent to Claude still list every impact.

## 0.34.0 (2026-12-15)

The passing score and the severity weights can be changed in the plugin settings. No tool arguments changed.

### Added
- **Score settings in the plugin settings.** The passing score and the points lost per BLOCKER, HIGH, MEDIUM, LOW and INFO issue can be set under `/plugin` → refinery → Configure, without editing `config.json`. An option left empty keeps the value from `config.json` or the default. A value set there wins over `config.json`; a project's `.refinery.json` still wins over it. Values that are not whole numbers in range stop the tools with a message naming the option.

## 0.33.1 (2026-12-08)

Fixes from trial runs on real open-source projects. No settings or tool arguments changed.

### Fixed
- **A fix may no longer delete comments that no issue is about.** A follow-up fix on sqlparse removed the file's license header and was applied. A proposal that drops a comment away from every reported issue is now rejected with the reason `comments_removed` (rule S125, commented-out code, is exempt), and the prompt asks to keep license and copyright headers.
- **`baseline_failed` shows why pytest could not start.** Errors pytest writes to stderr, such as a `conftest.py` that does not load with the installed pytest, were dropped, so the output was empty.
- **Generated tests are only saved where the project's pytest collects them.** The folder is chosen from the test files pytest actually collects, so a `testpaths` setting is respected (toolz saved into `bench/`, which pytest never runs, and the check passed without running them). Tests pytest still does not collect are removed again, with a `saved_tests_note`.
- **Two SonarQube scans no longer start at the same time.** Scans of different projects unpacked the scanner's Java into the same cache folder and could fail with "Failed to prepare unzip directory". Scans now wait for each other.

## 0.33.0 (2026-12-08)

### Added
- **`save_generated_tests` setting.** When `true`, the generated tests of a change set you approved are saved into the project once the changes are applied: next to the project's own tests, never over an existing file. The project's suite then runs once with them under its own pytest settings; if they fail there, they are removed again. Later fixes to that file are then checked by those tests without a review step. Default `false`. `apply_approved_changes` returns the new fields `saved_tests` and `saved_tests_note`.

### Changed
- **A fix that fails the tests is retried with the test output.** The next attempt's prompt also carries the end of the pytest output.
- **One sandbox run less for a failing single fix.** When only one file was proposed (always the case for `improve_code`) and it failed the tests, it is no longer tested a second time on its own.
- **The project path is checked before the run lock is taken,** so a relative path no longer creates a `.refinery` folder next to the engine.
- **The "project is busy" message names the lock file,** so a lock left behind by a crash can be removed by hand.

### Fixed
- **Two files no longer share one generated test file.** Modules such as `shop.checkout` and `shop_checkout` both got `test_shop_checkout.py`, so one file's tests silently replaced the other's and the approval was then refused.
- **The `apply_approved_changes` tool description** no longer says generated tests are never saved; they are saved when `save_generated_tests` is on.

## 0.32.1 (2026-12-08)

Fixes from a review of the whole repository. No settings or tool arguments changed.

### Fixed
- **Sandbox dependencies can no longer bring their own package server.** A dependency string in `pyproject.toml` with a hidden line break (such as `\r`) could add an option line like `--extra-index-url` to the sandbox's pip install. Such strings are now skipped, so packages only come from the default package index, as documented.
- **A hung SonarScanner no longer blocks the project.** The scanner is stopped after 30 minutes with a clear message. Before, it could wait forever while holding the project's run lock, and every later call said the project was busy.
- **Errors explain themselves.** Docker stopping during a run, a failed or slow SonarQube analysis and a restore that could not be verified now show their message instead of a bare "Error executing tool".
- **A rolled-back change is retried with the reason.** When applied changes made the quality report worse, the next attempt's prompt says so, instead of asking the same question again. Such files are listed in `rejected_candidates` with the new reason `score_worse`.
- **A follow-up that never reached Claude is not counted.** When the follow-up call for a file failed (for example a timeout), the file was reported as `left_unfixed` without Claude having been asked. It now gets its follow-up in the next attempt.

## 0.32.0 (2026-12-08)

Easier SonarQube setup, a model setting for the engine's Claude calls, and safer fixes. No tool arguments changed.

### Added
- **`review_all_changes` setting.** When `true`, every change set is returned for review (`review_required`), also for files that have tests. Default `false`.
- **One-container quick start.** The README shows a single `docker run` command that starts SonarQube on its built-in database, for trying Refinery. `compose.yaml` with PostgreSQL stays the lasting setup.
- **`check_setup` explains an unreachable SonarQube.** It looks for a local SonarQube container and says whether it is stopped (with the `docker start` command), still starting, or missing. A server that answers but is still starting or needs a database upgrade gets its own message too.

### Changed
- **The engine's Claude calls use Sonnet by default.** The new `llm_model` setting picks the model (`haiku`, `sonnet`, `opus` or a full name); `null` uses Claude Code's default model, which is what earlier versions did.
- **Fixes must keep behavior for every input.** The fix prompt says the behavior must stay the same also for inputs no test covers, and that an issue is better left unfixed than fixed with a change in behavior. A run on the shop sample showed why: a fix cleared a float equality issue by also changing what a negative discount rate does, and the tests did not notice.
- **No pushing on issues left unfixed.** When a file's change was applied but its remaining issues are ones Claude was already asked to fix, it gets one follow-up try that allows returning the file unchanged (a missed safe fix gets a second chance). When Claude returns a file unchanged, or after that follow-up, the file is not sent again; it is reported with `skipped_reason` `left_unfixed`. Some issues cannot be fixed without changing behavior (for example an exact float comparison that decides whether a whole-number price stays whole), and asking again would only push toward such a change.
- **Retries say what went wrong.** When a fix is rejected (not valid Python, a broken name other files use, failing tests), the next attempt's prompt says why. When generated tests are unusable or fail on the original code, the next try gets the reason and the end of the pytest output.
- **`log_level` defaults to `INFO`** instead of `DEBUG`, so logs stay short. Set `DEBUG` in `config.json` when looking into a problem.

## 0.31.0 (2026-12-07)

Project data moves into the project; the engine no longer picks a folder per operating system.

### Changed
- **Project data lives in the project.** Reports, backups and the run lock are kept in `<project>/.refinery/`. A `.gitignore` inside keeps the folder out of git, and Refinery never writes through a `.refinery` that is a link. Your `config.json`, proposals waiting for review and the scanner's work files are kept in the plugin's data folder, which Claude Code chooses. The engine no longer picks a folder per operating system.
- **Breaking:** `list_backups` takes `project_root` instead of `project_key`, and `restore_backup` no longer takes `project_key`. Backups no longer have a `kind`.
- **Breaking:** the old data folder (`%LOCALAPPDATA%\refinery`, `~/Library/Application Support/refinery` or `~/.local/share/refinery`) is no longer read. Move a `config.json` from there into the plugin's data folder. Old backups there are plain copies of your files and can be copied back by hand; single file `.bak` backups from before 3.0 can no longer be restored with `restore_backup`.

## 0.30.0 (2026-12-07)

Fewer moving parts: one improvement workflow, one approval tool, one place for the token. Read the **Breaking** entries before updating.

### Changed
- **Token and server address only from the plugin settings.** The engine reads `SONAR_TOKEN` and `SONAR_HOST_URL` only from the environment, which the plugin fills from its settings. **Breaking:** `.env` files (`REFINERY_ENV`, `<data folder>/.env`, the checkout's `.env`) and `sonar-project.properties` (in the engine and in the data folder) are no longer read. If you kept the token or the address there, enter them in the plugin settings (`/plugin` → refinery → Configure). When the token is missing and an old `.env` is still in the data folder, the error says it is no longer read. `python-dotenv` is no longer installed.
- **One workflow for one file and for a project.** `improve_code` now runs the `improve_project` workflow limited to the requested file: the project's whole test suite must pass, tests are found through the import graph, changes are written atomically, and a review is applied with `apply_approved_changes`. Its result has the same shape as `improve_project`'s; `passed` refers to the requested file. The 200-file limit does not apply to it, so it works in large repositories. **Breaking:** the `test_file_path` argument and the `apply_approved_code` tool are gone, and so are the single-file statuses `test_generation_failed` and `invalid_tests` of `improve_code` (a file whose tests cannot be generated is reported as `no_eligible_files` with `skipped_reason` `test_generation_failed`).
- New backups are always backup sets. Single file `.bak` backups made by earlier versions can still be listed and restored.
- **Approvals take only the review id.** `apply_approved_changes(project_root, review_id)` replaces the version that took the whole proposal. The engine saves each `review_required` proposal in `<data folder>/reviews/`, so Claude no longer has to repeat long code exactly, and a change set costs its tokens once. A review can be applied once. **Breaking:** callers that pass the old arguments must pass only `project_root` and `review_id`.
- `review.key` and the HMAC check are gone, and so is the shape check of the returned payload, which the engine now reads from its own folder.
- The version is set only in the plugin's `plugin.json`, no longer also in `marketplace.json`. Installed copies update only when this version changes.

## 0.27.0 (2026-12-06)

The engine is now a Claude Code plugin.

### Claude Code plugin
- **Tests found in more layouts.** Imports are also resolved through pytest's `pythonpath` setting, through nested projects (for example `examples/app/pyproject.toml`) and their `src/` folders, and through the folder of each test file. Before this, flat layouts such as the engine's own reported every file as untested, and `improve_project` generated tests for them.
- **Engine passes its own analysis.** Code fences, pytest summaries and requirement lines are parsed in linear time; the old regular expressions could backtrack on long input. On Linux and macOS the sandbox copy now lies in a private folder, so other users on the host cannot read it. Lines like `pkg junk` in a requirements file are no longer accepted.
- **SonarQube port.** `compose.yaml` takes the port from `SONAR_PORT` (default 9000) and stops with a clear message when `SONAR_DB_PASSWORD` is missing.
- **Tidy repository.** The plugin folder holds only what runs. Unit tests moved to `tests/`, the integration scripts and their demo files to `tests/integration/`, the sample project to `examples/shop-project/`, and the design notes, now in English, to `docs/DESIGN.md`. Development uses a virtual environment in the repository root.
- **New name: Refinery.** The plugin is `refinery` in the `aramt0` marketplace (repository `AramT0/refinery`). The environment variables are now `REFINERY_HOME`, `REFINERY_ENV` and `REFINERY_PYTHON`, a project's settings file is `.refinery.json`, and the data folder is called `refinery`.
- **Installed as a plugin.** The repository is a plugin marketplace (`.claude-plugin/marketplace.json`) with one plugin, `refinery`, in `plugins/refinery`. It brings the MCP server and the Skills, which are now called `/refinery:analyze` and `/refinery:improve`.
- **Settings in Claude Code.** The SonarQube token and URL are plugin settings, asked for during the install; the token is kept in the system's secure credential store.
- **Python environment.** The server's launcher creates a virtual environment in the plugin's data folder and installs the requirements; it does so again only when they change. Needs Python 3.12+ on `PATH` or `REFINERY_PYTHON`.
- **Works in the first session.** While the environment is prepared, the launcher already answers Claude Code and offers a `check_setup` that reports the progress or the reason for a failure; then it switches to the real server, whose tools appear in the same session. Before, the first session's server failed and Claude Code did not retry it for 15 minutes.
- The engine moved from `python-analysis-demo/` to `plugins/refinery/engine/`, the Skills to `plugins/refinery/skills/`.
- MIT license.

### Setup and data
- **Data folder.** Backups, reports, scanner files and locks go to a per-user data folder (`REFINERY_HOME`, or `%LOCALAPPDATA%\refinery`, `~/Library/Application Support/refinery`, `~/.local/share/refinery`). Nothing is written into the engine folder or the analyzed project.
- **Layered settings.** Engine defaults < user `config.json` and `sonar-project.properties` in the data folder < a project's `.refinery.json`. A project may only change safe settings, and may lower limits but never raise them above the user's.
- **`.env` lookup.** `REFINERY_ENV`, then `<data folder>/.env`, then the checkout's `.env`. Environment variables win over files.
- **`check_setup` tool.** Checks Python, the data folder, the token, SonarQube, the scanner, Docker and Claude Code, and says how to fix each problem.
- **Clear errors.** Setup problems (missing token, SonarQube down, Docker not running, Claude not signed in) reach Claude as readable messages instead of "Error executing tool".

### Safety
- **Scanner isolation.** The SonarQube scanner runs on a temporary copy of the Python files only, so a project's `pyproject.toml` / `sonar-project.properties` cannot change scanner settings (such as the Java path) or the server.
- **Task URL check.** The SonarQube token is only sent to the configured server.
- **Review ids.** `improve_code` and `improve_project` return a `review_id` that binds an approval to the exact proposal. The apply tools refuse anything that differs (`review_mismatch`).
- **Generated tests must cover the change.** A changed file without project tests needs a generated test that imports it.
- **Run lock.** One run per project at a time.

### Sandbox
- **Project dependencies.** A cached sandbox image with the project's `requirements*.txt` / `pyproject.toml` dependencies is built automatically (only the build has network access).
- **Generated tests run on their own** with the project's `addopts` cleared, and must collect at least one test.
- **Projects without tests** no longer fail the baseline.
- **Data files** (fixtures, CSV, JSON; up to 1 MB each, no dotfiles) are copied into the sandbox.
- **Single-file mode** runs in a copy of the whole project.
- **Linux:** the sandbox copy is made readable for the container user.
- **Known test failures.** Tests that already fail on the current code (for example tests that read the installed package's metadata) are recorded as known failures when other tests pass. A change may not add any new failure; generated tests get no such allowance. Turn it off with `allow_known_test_failures: false`.
- **`baseline_failed` explains itself** with the failing tests and the end of pytest's output.

### Files
- **Encodings.** Files are read with Python's encoding rules (BOM, coding declaration) and written back in the same encoding. Unreadable files are reported instead of stopping the run.
- **Large files.** Files over `max_file_size_kb` (512) are not improved.
- **`exclude` setting.** Glob patterns for source files that are not scored or changed (for example type-checker fixtures or docs). Excluded files still reach the sandbox and keep their names protected; test files are never excluded.
- **File mode** is kept when a file is replaced (POSIX).

### Tools and workflow
- **`list_backups` / `restore_backup` tools.** Undo a change set or a single-file change. A restore makes a safety backup first.
- **Progress notifications** and a heartbeat every 5 minutes, so long project runs are not cut off by Claude Code's idle timeout.
- **Parallel Claude calls** (`max_parallel_llm_calls`, default 4).
- **Every run writes its own report file.**

### Fixes
- v1 rollback compares the penalty, since the score stops at 0.
- SonarQube's legacy `severity` field is scored when `impacts` is missing.
- Empty modules (such as an empty `__init__.py`) are not listed as untested.
- Modules tested through their package (`import attr; attr.asdict(...)`) count as tested. Found by running the engine on python-attrs/attrs, as were the known test failures.

### Upgrading from 0.26
- Install the plugin (see the README), then remove the old registration with `claude mcp remove code-quality -s user` and delete the old Skill copies in `~/.claude/skills/analyze` and `~/.claude/skills/improve`.
- Old backups and reports in `python-analysis-demo/backups` and `python-analysis-demo/reports` are not moved. Delete that folder when you no longer need them.

## 0.26
- Skills and README for project mode; requirements pinned.

## 0.25
- Project mode: analysis and improvement of linked files, review flow for generated tests.

## 0.10
- Single-file analysis and improvement.

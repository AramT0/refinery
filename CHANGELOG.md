# Changelog

## 2.7 (unreleased)

Release preparation: the engine is meant to be installed by other people now.

### Setup and data
- **Data folder.** Backups, reports, scanner files and locks go to a per-user data folder (`CODE_QUALITY_HOME`, or `%LOCALAPPDATA%\code-quality`, `~/Library/Application Support/code-quality`, `~/.local/share/code-quality`). Nothing is written into the engine folder or the analyzed project.
- **Layered settings.** Engine defaults < user `config.json` and `sonar-project.properties` in the data folder < a project's `.code-quality.json`. A project may only change safe settings, and may lower limits but never raise them above the user's.
- **`.env` lookup.** `CODE_QUALITY_ENV`, then `<data folder>/.env`, then the checkout's `.env`. Environment variables win over files.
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

### Upgrading from 2.6
- Re-register or reconnect the `code-quality` MCP server, and copy the updated Skills to `~/.claude/skills/`.
- Old backups and reports in `python-analysis-demo/backups` and `python-analysis-demo/reports` are not moved. They stay where they are; delete them when you no longer need them.

## 2.6
- Skills and README for project mode; requirements pinned.

## 2.5
- Project mode: analysis and improvement of linked files, review flow for generated tests.

## 1.0
- Single-file analysis and improvement.

---
name: analyze
description: Analyze Python, JavaScript and TypeScript code quality using the refinery MCP server, for a single file or a whole project with its linked files. Use when the user requests code analysis, project or directory analysis, static analysis, quality scoring, dependency or import analysis, or SonarQube issue detection.
---

# Code Quality Analysis

## Objective

Analyze Python, JavaScript and TypeScript code using the refinery MCP server and present the analysis results to the user. The server supports two modes:

- **File mode** analyzes a single source file with the analyze_code tool.
- **Project mode** analyzes every source file of a project together with the analyze_project tool, including how the Python files import each other.

## Rules

- Use the refinery MCP server for code analysis.
- Do not perform static analysis manually.
- Do not modify the source code.
- Do not call improve_code or improve_project.
- Only analyze Python, JavaScript and TypeScript code.

## Mode Selection

- Use project mode when the user asks about a project, a repository, a package, a directory or folder, "all files", or how files depend on each other.
- Use file mode when the user names or clearly refers to one source file.
- If the user names several specific files, use project mode and focus the output on those files.
- If the request could mean either one file or the whole project, ask the user.
- Do not run both modes for one request unless the user asks for both.

## Source File Resolution (file mode)

- Accept absolute paths, relative paths, file names, and natural language references.
- Search within the current project when the file path is incomplete.
- Verify that the source file exists.
- Verify that the source file has one of these extensions: .py, .js, .jsx, .mjs, .cjs, .ts, .tsx, .mts, .cts.
- If multiple files match the request, ask the user to select one.
- If no matching file is found, ask the user to provide a valid file path.
- If the requested file has another extension, explain that it is unsupported.
- Do not guess when the source file is ambiguous.
- Analyze only one source file per request.
- Resolve the selected source file to an absolute path.

## Project Root Resolution

- Prefer the project root explicitly provided by the user.
- Otherwise, use the nearest directory, starting from the requested code and moving up, that contains a project marker: pyproject.toml, setup.py, setup.cfg, package.json, or sonar-project.properties. When the user asks about a whole repository with several languages, use the folder that holds all of them.
- Use the Git repository root only when no such marker is found. A repository can hold several projects, so its root is not always the project root.
- If no project markers are found, use the current working directory only if it contains the source file (file mode) or the requested code (project mode) and represents the project.
- If multiple project roots are plausible, ask the user to select one.
- Do not assume that the source file's parent directory is the project root.
- Verify that the project root exists and is a directory.
- In file mode, verify that the source file is located within the project root.
- Resolve the project root to an absolute path.

## Project Key Resolution

- Prefer the project key explicitly provided by the user.
- Preserve valid user-provided project keys without modification.
- Reuse the existing project key when it is known to belong to the same project root.
- Check the project's sonar-project.properties file for an existing sonar.projectKey value when available.
- If no project key is available, generate one from the project root directory name.
- Convert automatically generated project keys to lowercase.
- Replace unsupported characters with hyphens.
- Valid project keys may contain ASCII letters, digits, underscores, hyphens, dots, and colons.
- Project keys must not be empty or contain only digits.
- Prefix automatically generated numeric-only keys with project-.
- If a valid key cannot be generated, ask the user.
- If a user-provided project key is invalid, ask the user to correct it.
- Do not generate random or timestamp-based project keys.
- Use the same project key for different source files within the same project, and for both modes.
- If a project key conflict is known or suspected, ask the user before proceeding.

## MCP Tool Invocation

### File mode

- Use the analyze_code tool from the refinery MCP server.
- Pass the following required arguments:
  - source_file_path: Absolute path of the selected source file.
  - project_root: Absolute path of the project root directory.
  - project_key: Validated SonarQube project key.

### Project mode

- Use the analyze_project tool from the refinery MCP server.
- Pass the following required arguments:
  - project_root: Absolute path of the project root directory.
  - project_key: Validated SonarQube project key.
- The engine discovers the project's files itself. Do not list or pass files.

### Both modes

- Do not call the tool until all required arguments are resolved and validated.
- Do not pass additional or unsupported arguments.
- Call the tool once per analysis request.
- Wait for the tool response before presenting results.
- If the tool returns an error, explain the error to the user.
- If the engine reports that the project has too many files, tell the user and suggest choosing a smaller directory as the project root.
- If the MCP server is unavailable, inform the user.
- Do not replace failed MCP analysis with manual analysis.
- Do not fabricate scores, issues, or analysis results.
- Use the returned report as the source of truth.

## Setup Problems

- When a tool returns an error about the setup (for example a missing SONAR_TOKEN, SonarQube not reachable or rejecting the token, Docker not installed or not running, Claude Code not found or not signed in), present the error message as returned; it says how to fix the problem.
- Call check_setup to show the state of every requirement when the cause is unclear or the user asks. check_setup does not change anything. A failed check marked optional does not stop the engine: say what is missing and how to fix it.
- When a tool reports that another run is already working on the project, tell the user to wait for it to finish. Do not retry automatically.
- Do not try to fix the setup yourself by editing configuration or .env files, unless the user asks you to.

## Workflow

1. Select file mode or project mode.
2. In file mode, identify and resolve the requested source file.
3. Determine and validate the project root.
4. Determine and validate the project key.
5. Call analyze_code (file mode) or analyze_project (project mode).
6. Present the analysis results to the user.

## Output

Present a detailed report, not a verdict. Do not say that the project or a file passed or failed: show its status and why. The passed and failed_files fields are only used by the improvement workflow.

### Two scales

- **SonarQube ratings** (sonar_ratings): A (best) to E for reliability, security and maintainability.
- **Refinery score** (score, project_score): starts at 100 and loses points for each open issue. threshold is the target score.
- Always show them side by side and name each one. Never combine them into one number and never convert one into the other.
- When sonar_ratings is null, write that SonarQube did not provide ratings, and give the reason and the fix from sonar_ratings_problem. For a file with parse_error, write that it could not be checked. Do not guess a rating.

### Languages

- When languages has more than one entry, show a table with each language's files, issues, score and status after the overview.
- When complete is false, project_score is null because files are missing. Say so in the summary, name the missing files and the reason (languages.<name>.not_analyzed: file_count is the total, files can be cut), and do not calculate or estimate a project score yourself.
- When coverage_problem is set, say that this language's score is not confirmed, and give the reason.
- When imports is null, the file's imports could not be read (dependency_graph.unknown_links lists these files). Say that its links are unknown, not that it has none.
- The improve skill can also fix JavaScript and TypeScript files, but only those that a Jest or Vitest test covers.

### Status

- needs_attention: a rating below A, a BLOCKER or HIGH issue, or a syntax error. status_reasons says which.
- can_improve: every rating is A, but the score is below the target.
- incomplete (project or language only): not every file could be analyzed, and nothing urgent was found in the rest.
- clean: every rating is A and the score reaches the target. It can still have small issues; mention them when there are any.
- A file can be rated A / A / A and still need attention, because SonarQube's maintainability rating compares the estimated fix time with the file's size. Explain this when it happens.

### Order (both modes)

1. **Summary:** one or two sentences on the overall state and the most urgent problem.
2. **Overview:** a table with the three ratings and the score. Below it: files per status (project mode), issues per severity, and the estimated fix time (effort_minutes).
3. **Files** (project mode): a table with file, the three ratings, score, issues and status. Files that need attention first, then the lowest score. The last row is the whole project: its ratings, score, total issues and status.
4. **Issues,** grouped by file, most severe first. For each: severity, line, message, the code line (code), what it affects (impacts), the estimated fix time (effort_minutes), and the SonarQube link (url). Say in one short sentence, in your own words, why the rule matters (rules, by rule key).
5. **Also worth knowing** (project mode), only what applies:
   - Files without tests (dependency_graph.untested_files)
   - Import cycles, and files that need attention and are imported by many others, because changes to them affect those files too
   - Excluded files (dependency_graph.excluded_files), explaining that they are not scored because of the exclude setting
   - Files with syntax errors, unreadable files (unreadable_files: not UTF-8 and without a coding declaration), dynamic imports, duplicate module names, or files without a module name
   - unscored_issue_count when it is greater than zero, explaining that these issues are in test files (or other files that are not scored) and do not lower the score
   - The code measures (measures) when they stand out, for example a high cognitive complexity or much duplication
   - The quality gate (sonar_quality_gate), with the note that by default it judges new code only, so OK does not mean that there are no issues. When it is ERROR, give the reasons from sonar_quality_gate_problems. When coverage is one of them, also give test_coverage.problem, which says why no coverage was sent and how to send it. When it is null, coverage was sent and is really too low
6. **Whole project** (in file mode: whole file), at the bottom: the three ratings, the score out of 100, the status, and the issues per severity.
7. **Report file:** a link to readable_report_path, which holds the full report and shows how the score was calculated.

- Keep the output readable for large projects: when more than 20 issues are open, show every BLOCKER and HIGH issue in detail, count the others per file, and point to the report file. Count the clean files instead of listing them: files leaves out those without issues, and clean_files_left_out says how many. When the user asks about one of them, read it from the report at report_path.
- Null values are unknown, not zero. Leave them out or say that they are unknown.

Respond in the user's language.

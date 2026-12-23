---
name: improve
description: Improve Python, JavaScript and TypeScript code quality using the refinery MCP server, for a single file or a whole project whose files are changed together, and undo applied changes from backups. Use when the user requests code quality improvement, project or directory improvement, fixing one or more issues that an analysis or SonarQube reported (also a single line or a button such as "Fix the blocker"), SonarQube issue resolution, quality score improvement, or undoing or restoring changes the engine made.
---

# Code Quality Improvement

## Objective

Improve the quality of Python, JavaScript and TypeScript code using the refinery MCP server while preserving its existing functionality. The server supports two modes, which run the same workflow:

- **File mode** improves a single source file of a project with the improve_code tool.
- **Project mode** improves every failing file of a project with the improve_project tool.

In both modes each fix is made with the files it imports and the files that import it in view, and the project's full test suite must pass with all changes together. Both return the same kind of result.

The tools prepare and test the changes but write nothing. The user sees what would change, says yes or no, and only then apply_approved_changes writes the files.

## Rules

- Use the refinery MCP server for code improvement.
- Only improve Python, JavaScript and TypeScript source files. Java, Kotlin, Go and PHP can only be analyzed so far: say so, and do not start a run for them.
- One run changes either Python files, or JavaScript and TypeScript files. When other_language_files is above zero, say how many files of the other languages were not checked or changed, and that another run can improve the Python, JavaScript or TypeScript files among them.
- **Never change the user's code without a yes to the changes shown.** Asking for an improvement, or clicking a button that says so, starts the preparation. It is not that yes.
- Every fix of a reported issue goes through these tools, also a single one-line issue: they test it, back it up and analyze it again. Edit the code by hand only when the user explicitly asks for that, and say that these checks are then missing.
- Do not modify source code directly.
- Do not generate replacement source code manually.
- Do not generate test code manually.
- Do not bypass the engine's validation mechanisms.
- Do not bypass the user approval mechanism.
- Do not call apply_approved_changes without explicit user approval.
- Do not fabricate scores, test results, or improvement results.
- Use the engine response as the source of truth.

## Mode Selection

- Use project mode when the user asks to improve a project, a repository, a package, a directory or folder, or "all files".
- Use file mode when the user names or clearly refers to one source file.
- Use project mode with files when the user names several files, or chose some of them.
- If the request could mean either one file or the whole project, ask the user.
- Do not run both modes for one request.
- In project mode, when the project has both Python and JavaScript or TypeScript source files and the request does not say which, ask the user. Do not start two runs for one request.
- In both modes the engine finds the project's tests itself and generates tests for Python files that no project test imports. JavaScript and TypeScript files without a test are skipped. Do not look for or pass test files.

## Choosing What to Fix

- When the user already said what to fix (the project, a file, some files, an issue), start without another question. Nothing is written before they approve it.
- When an analysis in this conversation showed the issues and the user only says "fix it" or the like without a clear target, ask once: all failing files, or which ones? Offer all as the first choice. When your offer already named that choice, "fix it" or "yes" means all: say so in one sentence and start.
- An issue is fixed together with the other issues of its file. When the user names one issue, use file mode for its file and say so in one sentence.
- Files that already reach the target score are not improved. When the user names an issue in such a file, say that Refinery leaves it alone, and why.
- The tools always analyze the project again first, so an analysis from before is never used. Do not call analyze_project for it.

## Source File Resolution (file mode)

- Accept absolute paths, relative paths, file names, and natural language references.
- Search within the current project when the file path is incomplete.
- Verify that the source file exists.
- Verify that the source file has one of these extensions: .py, .js, .jsx, .mjs, .cjs, .ts, .tsx, .mts, .cts.
- If multiple files match the request, ask the user to select one.
- If no matching file is found, ask the user to provide a valid file path.
- If the requested file has another extension, explain that it is unsupported.
- Do not guess when the source file is ambiguous.
- Improve only one source file per request.
- Resolve the selected source file to an absolute path.

## Project Root Resolution

- Prefer the project root explicitly provided by the user.
- Otherwise, use the nearest directory, starting from the requested code and moving up, that contains a project marker: pyproject.toml, setup.py, setup.cfg, or sonar-project.properties.
- For JavaScript and TypeScript, the project root is the nearest directory with a package.json, starting from the requested code and moving up. If the engine says that its package-lock.json is missing, show the message; do not create the file.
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
- Use the same project key for different source files within the same project.
- If a project key conflict is known or suspected, ask the user before proceeding.

## MCP Tool Invocation (file mode)

- Use the improve_code tool from the refinery MCP server.
- Pass the following arguments:
  - source_file_path: Absolute path of the selected source file.
  - project_root: Absolute path of the project root directory.
  - project_key: Validated SonarQube project key.
- Do not call the tool until all arguments are resolved and validated.
- Do not pass additional or unsupported arguments.
- Do not call analyze_code before improve_code.
- Call improve_code once per improvement request.
- Leave improvement attempts and retries to the engine.
- Wait for the engine response before taking further action. The engine runs the project's whole test suite, so this can take a few minutes.
- If the tool returns an error, explain the error to the user. An error saying the file is not a source file of the project means it is a test file or excluded by the project's exclude setting.
- If the MCP server is unavailable, inform the user.
- Do not automatically retry failed or interrupted MCP calls.
- Do not replace failed MCP improvement with manual code modification.
- Handle the result with the Engine Response Handling and User Approval sections below, as in project mode. In file mode, passed tells whether the requested file reached the threshold; the files list still covers the whole project, so report the requested file's row.
- Use the engine response as the source of truth.

## Project Mode

### MCP Tool Invocation (project mode)

- Use the improve_project tool from the refinery MCP server.
- Pass the following arguments:
  - project_root: Absolute path of the project root directory.
  - project_key: Validated SonarQube project key.
  - files: only when the user chose some files: their paths, relative to the project root or absolute, all of one language. Leave it out for every failing file.
  - language: which language to improve; the tool lists the possible values ("javascript_typescript" covers both). Leave it out when the project has only one of them.
- Without files, the engine selects the failing files itself. It finds or generates their tests and retries refused fixes on its own.
- Do not call analyze_project before improve_project.
- Call improve_project once per improvement request.
- Wait for the engine response before taking further action. A project run can take several minutes; the engine reports its progress while it works.
- If the tool returns an error, explain the error to the user.
- If the MCP server is unavailable, inform the user.
- Do not automatically retry failed or interrupted MCP calls.
- Do not replace failed MCP improvement with manual code modification.
- Use the engine response as the source of truth.

### Engine Response Handling (both modes)

- Inspect the returned status, files, rejected_candidates, rollbacks, and backup_paths.
- Files with changed set to true were written to disk during this run, whatever the final status is.
- When sandbox_notes is not empty, pass the notes on, for example packages that were left out of the test sandbox.
- When known_test_failures is not empty, tell the user that these tests already failed on the current code before any change (for example tests that need the installed package), and that changes were only accepted if they added no new failures. List them briefly.
- Handle known statuses according to the following rules:

#### review_required

- This is the normal result: tested changes that wait for the user's yes. Nothing in this change set has been written.
- review_reason: review_all_changes is the default and needs no explanation. For generated_tests, say that at least one change is only checked by tests that Claude wrote. The key of a language, such as javascript_typescript, means that its changes always need approval.
- If any file has changed set to true, explain that it was already improved automatically in an earlier attempt, using the project's existing tests, and is not part of this review.
- Keep the review_id returned by the engine; apply_approved_changes needs it.
- With stopped_early, the run ended before every refused fix got its retry. Give that reason, and offer the changes that are ready.
- Follow the User Approval (both modes) section.

#### already_passed

- Inform the user that every file already meets the quality threshold.
- Do not initiate another improvement attempt.

#### completed

- Only when the user turned review_all_changes off: the changes were written without asking.
- Present the improvement results.
- Report the results as described in Improvement Results.
- List the changed files.
- Do not request approval for changes that have already been applied.

#### max_attempts_reached

- Inform the user that the engine reached its maximum improvement attempts.
- Present the final project score, the files that still fail, and the changed files.
- Do not automatically start another improvement request.

#### no_eligible_files

- Inform the user that the remaining failing files cannot be improved automatically.
- Give each file's skipped_reason in plain language:
  - parse_error: the file has a syntax error and must be fixed by hand first.
  - no_module_name: the file cannot be imported by name, so its tests cannot be checked.
  - no_import_name: the file has no tests, and its path (for example a folder with a hyphen) gives no name a generated test could import it by. Its own tests, or running the improvement from the nested project's folder, solve this.
  - no_tests: no passing test imports the file, and the engine does not generate tests for its language yet (for example JavaScript and TypeScript). A test for the file solves this.
  - max_files_per_run: the per-run file limit was reached; another run can continue.
  - file_too_large: the file is larger than the max_file_size_kb setting.
  - left_unfixed: Claude left the file's remaining issues unfixed (by returning the file unchanged, or by leaving them in a change that was applied), because fixing them would change the behavior. Asking again would only push toward such a change, so they need a decision by hand. When many issues of a file are left, Claude may have missed some: say that another run asks about them once more. Name the remaining issues from the file's row.
  - test_generation_failed: the engine could not generate passing tests for the file.
- Report the changed files when any.

#### source_changed

- Inform the user that project files changed during the operation.
- Explain that nothing from the interrupted attempt was applied.
- Do not automatically restart the improvement process.

#### baseline_failed

- Inform the user that the project's tests fail on the current code, so the operation was stopped before any change.
- Do not bypass the failed tests.
- Present failed_tests and the end of test_output, so the user can see why the tests fail.
- When hint is not null, present it: it says which packages the test sandbox misses and what to do.

#### Rejected candidates and rollbacks

- Summarize rejected_candidates by file and reason in plain language:
  - llm_failed: no proposal could be produced.
  - invalid_syntax: the proposal had a syntax error.
  - invalid_edits / edit_not_found / edit_ambiguous / hidden_code_changed: Claude's answer could not be applied: it was not in the edit format, or a part it meant to change did not match the file exactly once. The file is asked again.
  - unchanged: Claude made no changes, because its issues cannot be fixed without changing the behavior. The file is not asked again and is reported as left_unfixed.
  - api_break: the proposal removed or changed a name that other files use (in JavaScript and TypeScript, any exported name).
  - suppression_added: the proposal hid an issue with a comment such as NOSONAR or eslint-disable instead of fixing it.
  - tests_failed / tests_failed_in_combination: tests failed with the proposal, or it added TypeScript errors, alone or together with other proposals.
  - score_worse: the change was applied but made the quality report worse, so it was rolled back.
  - comments_removed: the proposal deleted comments that no reported issue is about, such as a license header.
- When rollbacks is greater than zero, explain that applied changes made the result worse and were restored from backup.

#### Errors and Unknown Statuses

- Report engine errors accurately.
- If the status is missing or unrecognized, explain that the result cannot be interpreted reliably.
- Do not assume that an unknown status represents success.
- Do not assume that a failed operation left the project unchanged. When the error names files that were already changed, tell the user which ones, and that the named backups undo them.
- A run that the user stopped ends at its next step. Changes that earlier attempts applied stay; list_backups shows them.
- Do not automatically retry the operation.

### User Approval (both modes)

#### Review Requirements

- Request approval only when improve_project or improve_code returns review_required.
- For each entry in changes, name the file, say in one sentence what changes and which issues that fixes, and show its diff in a diff code block. A leading "-" is a removed line and "+" an added one.
- Say that the project's tests pass with these changes, and which files no change is proposed for and why (rejected_candidates, skipped_reason).
- For each entry in generated_tests, present the test file path and the complete test code. Do not replace the test code with a summary, even when it is long; a short summary may be added before the code.
- Look for a proposed change that only writes suspicious behavior in another form, for example a compare function that sorts numbers as text. The issue would disappear while the bug stays. Point it out and advise against approving it.
- Explain which proposed files are covered by existing tests and which rely on generated tests, using the test_origin of each file.
- Explain that the generated tests do not guarantee complete behavioral coverage.
- Explain that generated tests are used to check the changes. They are saved into the project only when the user's save_generated_tests setting is on; the apply result then lists them in saved_tests.
- End with one question: apply all changes, only some files, or none? Say that a backup is made first, that everything is checked again before it is written, and that it is undone when the result is worse.
- Wait for the user's response.

#### Approval Decision

- Accept approval only when the user's response clearly says which of the shown changes to apply: all, or some files.
- Do not interpret silence, ambiguous responses, or unrelated messages as approval.
- Do not treat the initial improvement request as approval of a generated change set.
- If the user approves only some files, pass these in files. The other changes are dropped; a new run can propose them again.
- If the user rejects the change set, do not call apply_approved_changes.
- If the user requests changes to the proposal, do not modify it manually. A new proposal requires a new improvement run, a new review, and new approval.
- Approval applies only to the specific change set presented to the user.

#### Approved Changes Application

- After explicit user approval, call apply_approved_changes once with:
  - project_root: the same project root as in the improvement call
  - review_id: the review_id returned by improve_project or improve_code
  - files: only when the user approved some of the files: their paths as in changes
- The engine kept the change set under its review_id. Do not pass code, tests or any other value back.
- If review_id is missing, do not call apply_approved_changes, and inform the user that the change set cannot be applied.
- Wait for the engine response.
- Do not apply the approved changes manually.
- Do not automatically retry a failed or interrupted approval call.

#### Approval Response Handling

- Inspect the returned status and applied field.
- Report successful application only when status is completed and applied is true.
- On completed: report the SonarQube ratings before and after (initial_ratings, final_ratings), the initial and final project scores, how many issues were fixed, remain or are new (issue_changes), the changed files, the files still below the target score, the backup path, and a link to readable_report_path.
  - When saved_tests is not empty, name the test files that were added to the project, and suggest reviewing and committing them with the fix.
  - When saved_tests_note is set, explain it: the fixes were applied, but the generated tests were not kept.
- On rolled_back: explain that the changes were applied, made the result worse, and were restored from backup.
- On source_changed: explain that files changed after the review; invalidate the previous change set and approval.
- On review_mismatch: explain that the engine has no pending change set with this review_id for this project (it was already applied, or belongs to another project), so nothing was written. A new improvement run and a new review are needed.
- On invalid_payload: explain that the project changed so that the change set can no longer be checked, give the reason, and confirm nothing was written.
- On invalid_tests or baseline_failed: explain that the generated tests are no longer valid or no longer pass on the current code, and confirm nothing was written.
- On invalid_proposal or candidate_failed: explain that the change set no longer passes the engine's checks, give the reason, and confirm nothing was written. When the user had approved only some files, say that these may depend on the others: the review is still open, so all of it can be approved instead.
- In every case except completed, the project files were not changed by this call.
- If a new improvement is requested, run the same tool again and repeat the review process.

### Improvement Results

Report the following information when available:

- Project root and project key
- Operation status
- A table with the project's SonarQube ratings (initial_ratings, final_ratings) and Refinery score, before and after. Name both scales and never combine them.
- The target score (threshold), and how many issues were fixed, remain or are new (issue_changes)
- Attempts, maximum attempts, and rollbacks
- A table of files with ratings and score before and after, changed, test origin, and skipped reason. Count the files that were clean from the start instead of listing them.
- Files still below the target score, or with final_status needs_attention
- Rejected candidates with reasons
- Issues that need the user's decision (see below)
- Backup paths, and a link to readable_report_path

Issues that need the user's decision:

- Claude leaves an issue alone when fixing it would change what the code does. Such an issue often points to a real bug, so never leave it out of the answer.
- Take the remaining issues of the files that Claude worked on from the report at report_path. While a change waits for approval, that report still holds every issue: name those that the proposed change does not touch.
- For each one, give the file and line, what the code does now in plain words, the likely fix, and what that fix would change. Say that Refinery did not fix it. Change it only when the user asks for it.

- While a change waits for approval, the "after" values are the current state, because nothing was written yet. Say so instead of presenting them as the result of the change.
- Null ratings are unknown. Do not guess them.
- Distinguish operation status, quality threshold status, and whether files were changed.
- Do not claim that specific issues were resolved unless supported by the engine response.
- Do not expose hash values or the raw review payload unless the user asks.

## Undoing Changes

- Use this section when the user asks to undo, revert, or restore changes that the engine applied.
- Determine the project root as in the Project Root Resolution section. Backups are kept in the project's .refinery folder.
- Call list_backups with the project root to list the backups, newest first. It does not change any project file.
- Present the backups: backup_id, time, score, and files. Say which ones are damaged (damaged is true): they cannot be restored, so do not offer them.
- Ask the user which backup to restore, unless the request clearly names one (for example "undo the last change"). Then confirm the choice: name the backup and the files it will overwrite, and ask for explicit confirmation.
- Call restore_backup with project_root and the chosen backup_id only after explicit confirmation.
- Report the restored files and the safety_backup_id. Explain that the files as they were before the restore were backed up under safety_backup_id, so the restore can be undone too.
- If removed_files is not empty, say that these files did not exist when the backup was made and were removed again. If kept_files is not empty, say that these files were created by the change but edited since, so they were kept; the user decides whether to delete them.
- If the restore fails because the backup set is damaged, say that nothing was changed and show the reason.
- Do not restore files manually, and do not restore more than one backup per confirmation.
- If no backups are listed, tell the user. Suggest git (for example git diff and git checkout) when the project is a git repository.

## Cleaning Up Docker

- Use this section when the user asks to clean up Refinery's Docker images, or agrees after a note in sandbox_notes or check_setup mentioned outdated ones.
- When a note mentions outdated images, tell the user in one sentence at the end of the results and offer to clean them up. Do not start it yourself.
- Call clean_up_docker without images to get the list. It removes nothing.
- Show the images with project, size, age and outdated_reason, the outdated ones first. The sizes are upper limits, because images share parts.
- Ask which ones to remove: usually all outdated ones. An image without outdated_reason is still in use; removing it only makes the next run of its project slower.
- After a clear yes, call clean_up_docker with exactly the names the user agreed to. Report what was removed, and what was not (not_removed) with the reason.
- Never remove Docker images, containers or volumes with other commands.

## Setup Problems

- When a tool returns an error about the setup (for example a missing SONAR_TOKEN, SonarQube not reachable or rejecting the token, Docker not installed or not running, Claude Code not found or not signed in), present the error message as returned; it says how to fix the problem.
- Call check_setup to show the state of every requirement when the cause is unclear or the user asks. check_setup does not change anything.
- When a tool reports that another run is already working on the project, tell the user to wait for it to finish. Do not retry automatically.
- Do not try to fix the setup yourself by editing configuration or .env files, unless the user asks you to.

## Output

### General Requirements

- Respond in the user's language.
- Present results clearly and concisely.
- Use the engine response as the source of truth.
- Report only information supported by the engine response or validated request parameters.
- Do not invent missing values.
- Distinguish operation status, quality threshold status, and code application status.
- Do not expose internal approval payloads or hash values unless requested.
- Do not perform additional analysis solely to populate missing output fields.

### Rejection Output

- Inform the user that the proposal was rejected.
- Confirm that apply_approved_changes was not called and nothing was written.
- Do not initiate another improvement automatically.

### Failure Output

- Present the operation status and available error details.
- Explain why the operation stopped when the reason is known.
- Report the latest confirmed quality score when available.
- Report whether changes were applied or rolled back when confirmed.
- Clearly indicate when the final state of the files is unknown.
- Do not present a failed operation as successful.

## Workflow

### File mode

1. Identify and resolve the requested source file.
2. Determine and validate the project root.
3. Determine and validate the project key.
4. Call the improve_code MCP tool.
5. Continue with step 4 of the project mode workflow.

### Project mode

1. Determine and validate the project root.
2. Determine and validate the project key.
3. Call the improve_project MCP tool.
4. Evaluate the engine response.
5. Show every proposed change and every generated test, and ask whether to apply them.
6. Wait for the user's answer: all, some files, or none.
7. Call apply_approved_changes only after explicit approval.
8. Evaluate the approval response when applicable.
9. Present the final results to the user.

Respond in the user's language.
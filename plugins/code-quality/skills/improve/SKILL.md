---
name: improve
description: Improve Python code quality using the code-quality MCP server, for a single file or a whole project whose files are changed together, and undo applied changes from backups. Use when the user requests code quality improvement, project or directory improvement, automatic issue fixing, SonarQube issue resolution, quality score improvement, or undoing or restoring changes the engine made.
---

# Code Quality Improvement

## Objective

Improve the quality of Python code using the code-quality MCP server while preserving its existing functionality. The server supports two modes:

- **File mode** improves a single Python source file with the improve_code tool.
- **Project mode** improves every failing file of a project with the improve_project tool. Each file's fix is made with the files it imports and the files that import it in view, and all changes of one attempt are applied together or not at all.

## Rules

- Use the code-quality MCP server for code improvement.
- Only improve Python source files.
- In file mode, improve only one source file per request.
- Do not modify source code directly.
- Do not generate replacement source code manually.
- Do not generate test code manually.
- Do not bypass the engine's validation mechanisms.
- Do not bypass the user approval mechanism.
- Do not call apply_approved_code or apply_approved_changes without explicit user approval.
- Do not fabricate scores, test results, or improvement results.
- Use the engine response as the source of truth.

## Mode Selection

- Use project mode when the user asks to improve a project, a repository, a package, a directory or folder, or "all files".
- Use file mode when the user names or clearly refers to one Python file.
- If the user names several specific files, explain that project mode improves all failing files of the project, and ask whether to continue in project mode.
- If the request could mean either one file or the whole project, ask the user.
- Do not run both modes for one request.
- The Test File Resolution section applies to file mode only. In project mode the engine finds existing tests itself and generates tests for files without tests.

## Source File Resolution (file mode)

- Accept absolute paths, relative paths, file names, and natural language references.
- Search within the current project when the file path is incomplete.
- Verify that the source file exists.
- Verify that the source file has a .py extension.
- If multiple files match the request, ask the user to select one.
- If no matching file is found, ask the user to provide a valid file path.
- If the requested file is not a Python file, explain that it is unsupported.
- Do not guess when the source file is ambiguous.
- Improve only one source file per request.
- Resolve the selected source file to an absolute path.

## Project Root Resolution

- Prefer the project root explicitly provided by the user.
- Otherwise, use the nearest directory, starting from the requested code and moving up, that contains a project marker: pyproject.toml, setup.py, setup.cfg, or sonar-project.properties.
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

## Test File Resolution (file mode)

- Prefer the test file explicitly provided by the user.
- Accept absolute paths, relative paths, and file names.
- Search within the project root for existing test files.
- Look for common test naming patterns such as test_<module>.py and <module>_test.py.
- Search the source file directory and common test directories such as tests/.
- Exclude virtual environments, dependency directories, backups, and cache directories from the search.
- Inspect candidate test files to verify their relationship to the selected source file.
- Do not select a test file based only on its name.
- Verify that the selected test file exists.
- Verify that the test file has a .py extension.
- Verify that the test file is located within the project root.
- Verify that the source file and test file are different files.
- If multiple suitable test files are found, ask the user to select one.
- If the user-provided test file is invalid or unrelated, ask the user to correct it.
- Do not silently replace an invalid user-provided test file with null.
- Resolve the selected test file to an absolute path.
- If no suitable existing test file is found, set test_file_path to null.
- Inform the user when no existing test file is found and the engine will handle test generation.
- Do not create, modify, or execute test files directly.
- Leave test generation and execution to the engine.

## MCP Tool Invocation (file mode)

- Use the improve_code tool from the code-quality MCP server.
- Pass the following arguments:
  - source_file_path: Absolute path of the selected Python source file.
  - project_root: Absolute path of the project root directory.
  - project_key: Validated SonarQube project key.
  - test_file_path: Absolute path of the selected test file or null.
- Do not call the tool until all arguments are resolved and validated.
- Do not pass additional or unsupported arguments.
- Do not call analyze_code before improve_code.
- Call improve_code once per improvement request.
- Leave improvement attempts and retries to the engine.
- Wait for the engine response before taking further action.
- If the tool returns an error, explain the error to the user.
- If the MCP server is unavailable, inform the user.
- Do not automatically retry failed or interrupted MCP calls.
- Do not replace failed MCP improvement with manual code modification.
- Do not call apply_approved_code unless the engine requires review and the user explicitly approves the proposal.
- Use the engine response as the source of truth.

## Engine Response Handling (file mode)

- Inspect the engine response before taking further action.
- Determine the next action using the returned status.
- Handle known statuses according to the following rules:

### completed

- Present the improvement results.
- Report whether changes were applied using the returned information.
- Report the initial and final quality scores when available.
- Report whether the quality threshold was reached.
- Do not request approval for changes that have already been applied.

### already_passed

- Inform the user that the source code already meets the quality threshold.
- Explain that further improvement was not required.
- Do not initiate another improvement attempt.

### review_required

- Inform the user that explicit approval is required.
- Present the proposed source code and generated tests.
- Preserve the original approval payload returned by the engine.
- Do not modify the proposed code or generated tests.
- Do not claim that the proposed changes have been applied.
- Follow the User Approval section.
- Distinguish the current source code score from any explicitly measured proposed code score.

### max_attempts_reached

- Inform the user that the engine reached its maximum improvement attempts.
- Present the final quality score and threshold status when available.
- Do not assume that the source code remained unchanged.
- Do not automatically start another improvement request.

### source_changed

- Inform the user that the source code changed during the operation.
- Do not apply the previous proposal.
- Do not automatically restart the improvement process.

### rolled_back

- Inform the user that the engine rolled back the changes.
- Present the restored quality score when available.
- Do not claim that the rejected changes were successfully applied.

### baseline_failed

- Inform the user that the original source code failed baseline tests.
- Explain that the operation was stopped.
- Do not bypass the failed tests.

### test_generation_failed

- Inform the user that the engine could not generate valid tests.
- Do not generate replacement tests manually.
- Do not bypass test validation.

### invalid_tests

- Inform the user that the generated tests failed validation.
- Do not apply the proposed source code.
- Do not modify the generated tests manually.

### Errors and Unknown Statuses

- Report engine errors accurately.
- If the status is missing or unrecognized, explain that the result cannot be interpreted reliably.
- Do not assume that an unknown status represents success.
- Do not assume that a failed operation left the source file unchanged.
- Do not automatically retry the operation.
- Do not invent missing response fields.

## User Approval (file mode)

### Review Requirements

- Request approval only when the engine returns review_required.
- Present the complete proposed source code.
- Present the complete generated test code.
- Identify the source file and project key associated with the proposal.
- Explain that the generated tests do not guarantee complete behavioral coverage.
- Explain that the proposed changes have not been applied.
- Explain that the engine will validate the approved proposal again before applying it.
- Ask the user to explicitly approve both the proposed code and generated tests.
- Wait for the user's response.

### Approval Decision

- Accept approval only when the user's response clearly authorizes applying the displayed proposal.
- Do not interpret silence, ambiguous responses, or unrelated messages as approval.
- Do not treat the initial improvement request as approval of a generated proposal.
- If the user's response is ambiguous, ask for clarification.
- If the user rejects the proposal, do not call apply_approved_code.
- If the user requests changes to the proposal, do not modify it manually.
- A new proposal requires a new review and explicit approval.
- Approval applies only to the specific proposal presented to the user.
- Do not reuse approval for a different proposal or source file.

### Approval Payload

- Preserve the exact approval payload returned by improve_code, including review_id.
- Verify that all required approval fields are present.
- Do not reconstruct, modify, or regenerate approval payload values.
- Do not calculate a replacement original_code_hash.
- If any required field is missing or unavailable, do not call apply_approved_code.
- Inform the user that the approval payload is incomplete.

### Approved Code Application

- After explicit user approval, call apply_approved_code from the code-quality MCP server.
- Pass the following arguments exactly as returned by improve_code:
  - proposed_code
  - generated_tests
  - original_code_hash
  - source_file_path
  - project_key
  - project_root
  - review_id
- Do not pass additional or unsupported arguments.
- Call apply_approved_code only once for the approved proposal.
- Wait for the engine response.
- Do not apply the approved code manually.
- Do not automatically retry a failed or interrupted approval call.

### Approval Response Handling

- Inspect the returned status and applied field.
- Report successful application only when the engine confirms it.
- Report the initial score, final score, and threshold status when available.
- If the engine returns source_changed, invalidate the previous proposal.
- Do not reuse the previous approval after a source change.
- If the engine returns review_mismatch, explain that the values passed were not exactly the reviewed proposal, so nothing was applied. Do not try to rebuild the payload; a new improve_code run and a new review are needed.
- If validation fails, report the failure without modifying the proposal.
- If the engine rolls back the changes, report the rollback.
- If a new improvement is requested, obtain a new proposal and repeat the review process.
- Do not claim that generated tests were saved to the project unless the engine explicitly confirms it.

## Project Mode

### MCP Tool Invocation (project mode)

- Use the improve_project tool from the code-quality MCP server.
- Pass the following arguments:
  - project_root: Absolute path of the project root directory.
  - project_key: Validated SonarQube project key.
- The engine selects the failing files, finds or generates their tests, and retries on its own. Do not list or pass files.
- Do not call analyze_project before improve_project.
- Call improve_project once per improvement request.
- Wait for the engine response before taking further action. A project run can take several minutes; the engine reports its progress while it works.
- If the tool returns an error, explain the error to the user.
- If the MCP server is unavailable, inform the user.
- Do not automatically retry failed or interrupted MCP calls.
- Do not replace failed MCP improvement with manual code modification.
- Use the engine response as the source of truth.

### Engine Response Handling (project mode)

- Inspect the returned status, files, rejected_candidates, rollbacks, and backup_paths.
- Files with changed set to true were written to disk during this run, whatever the final status is.
- When known_test_failures is not empty, tell the user that these tests already failed on the current code before any change (for example tests that need the installed package), and that changes were only accepted if they added no new failures. List them briefly.
- Handle known statuses according to the following rules:

#### completed

- Present the improvement results.
- Report the initial and final project scores and whether the project passed.
- List the changed files.
- Do not request approval for changes that have already been applied.

#### already_passed

- Inform the user that every file already meets the quality threshold.
- Do not initiate another improvement attempt.

#### review_required

- Inform the user that at least one proposed change relies on tests that the engine generated, so explicit approval is required.
- Explain that the proposed changes in this change set have not been applied.
- If any file has changed set to true, explain that those files were already improved automatically in an earlier attempt, using the project's existing tests, and are not part of this review.
- Preserve the review payload returned by the engine: changes, generated_tests, project_key, project_root, and review_id.
- Follow the User Approval (project mode) section.

#### max_attempts_reached

- Inform the user that the engine reached its maximum improvement attempts.
- Present the final project score, the files that still fail, and the changed files.
- Do not automatically start another improvement request.

#### no_eligible_files

- Inform the user that the remaining failing files cannot be improved automatically.
- Give each file's skipped_reason in plain language:
  - parse_error: the file has a syntax error and must be fixed by hand first.
  - no_module_name: the file cannot be imported by name, so its tests cannot be checked.
  - max_files_per_run: the per-run file limit was reached; another run can continue.
  - file_too_large: the file is larger than the max_file_size_kb setting.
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

#### Rejected candidates and rollbacks

- Summarize rejected_candidates by file and reason in plain language:
  - llm_failed: no proposal could be produced.
  - invalid_syntax: the proposal was not valid Python.
  - unchanged: the proposal did not change the file.
  - api_break: the proposal removed or changed a name that other files use.
  - tests_failed / tests_failed_in_combination: tests failed with the proposal, alone or together with other proposals.
- When rollbacks is greater than zero, explain that applied changes made the result worse and were restored from backup.

#### Errors and Unknown Statuses

- Report engine errors accurately.
- If the status is missing or unrecognized, explain that the result cannot be interpreted reliably.
- Do not assume that an unknown status represents success.
- Do not assume that a failed operation left the project unchanged.
- Do not automatically retry the operation.

### User Approval (project mode)

#### Review Requirements

- Request approval only when improve_project returns review_required.
- For each entry in changes, present the file path and the proposed change. Read the current file and show the change as a diff; show the complete proposed code when the user asks for it.
- For each entry in generated_tests, present the test file path and the complete test code. Do not replace the test code with a summary, even when it is long; a short summary may be added before the code.
- Explain which proposed files are covered by existing tests and which rely on generated tests, using the test_origin of each file.
- Explain that the generated tests do not guarantee complete behavioral coverage.
- Explain that generated tests are used only to check the changes and are not saved into the project.
- Explain that the changes are applied all together or not at all, and that the engine validates them again before applying.
- Ask the user to explicitly approve the whole change set, including the generated tests.
- Wait for the user's response.

#### Approval Decision

- Accept approval only when the user's response clearly authorizes applying the whole displayed change set.
- Do not interpret silence, ambiguous responses, or unrelated messages as approval.
- Do not treat the initial improvement request as approval of a generated change set.
- If the user approves only some files, explain that the change set can only be applied as a whole, and do not call apply_approved_changes with a partial set.
- If the user rejects the change set, do not call apply_approved_changes.
- If the user requests changes to the proposal, do not modify it manually. A new proposal requires a new improve_project run, a new review, and new approval.
- Approval applies only to the specific change set presented to the user.

#### Approval Payload

- Pass changes, generated_tests, project_key, project_root, and review_id exactly as improve_project returned them.
- Do not reconstruct, edit, reorder, filter, or regenerate any value, including proposed_code, original_hash, test code, and review_id.
- If any of these fields is missing or unavailable, do not call apply_approved_changes, and inform the user that the review payload is incomplete.

#### Approved Changes Application

- After explicit user approval, call apply_approved_changes once with the preserved payload.
- Do not pass additional or unsupported arguments.
- Wait for the engine response.
- Do not apply the approved changes manually.
- Do not automatically retry a failed or interrupted approval call.

#### Approval Response Handling

- Inspect the returned status and applied field.
- Report successful application only when status is completed and applied is true.
- On completed: report the initial and final project scores, whether the project passed, the changed files, the files that still fail, the backup path, and the report path.
- On rolled_back: explain that the changes were applied, made the result worse, and were restored from backup.
- On source_changed: explain that files changed after the review; invalidate the previous change set and approval.
- On review_mismatch: explain that the change set passed was not exactly the reviewed one, so nothing was written. A new improve_project run and a new review are needed.
- On invalid_payload: explain that the review payload was not accepted, give the reason, and confirm nothing was written.
- On invalid_tests or baseline_failed: explain that the generated tests are no longer valid or no longer pass on the current code, and confirm nothing was written.
- On invalid_proposal or candidate_failed: explain that the change set no longer passes the engine's checks, give the reason, and confirm nothing was written.
- In every case except completed, the project files were not changed by this call.
- If a new improvement is requested, run improve_project again and repeat the review process.

### Project Mode Output

Report the following information when available:

- Project root and project key
- Operation status
- Initial and final project scores, threshold, and passed or failed status
- Attempts, maximum attempts, and rollbacks
- A table of files with initial score, final score, changed, test origin, and skipped reason
- Files that still fail
- Rejected candidates with reasons
- Backup paths and report path

- Distinguish operation status, quality threshold status, and whether files were changed.
- Do not claim that specific issues were resolved unless supported by the engine response.
- Do not expose hash values or the raw review payload unless the user asks.

## Undoing Changes

- Use this section when the user asks to undo, revert, or restore changes that the engine applied.
- Call list_backups with the project key to list the backups, newest first. It does not change anything.
- Present the backups: backup_id, kind (project change set or single file), time, score, and files.
- Ask the user which backup to restore, unless the request clearly names one (for example "undo the last change"). Then confirm the choice: name the backup and the files it will overwrite, and ask for explicit confirmation.
- Call restore_backup with project_root, project_key, and the chosen backup_id only after explicit confirmation.
- Report the restored files and the safety_backup_id. Explain that the files as they were before the restore were backed up under safety_backup_id, so the restore can be undone too.
- Do not restore files manually, and do not restore more than one backup per confirmation.
- If no backups are listed, tell the user. Suggest git (for example git diff and git checkout) when the project is a git repository.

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

### Improvement Results (file mode)

Report the following information when available:

- Source file
- Project key
- Operation status
- Initial quality score
- Final quality score
- Quality score improvement
- Quality threshold
- Passed or failed status
- Improvement attempts
- Maximum improvement attempts
- Test file path
- Test origin
- Test validation results
- Whether changes were applied
- Remaining total penalty
- Remaining total issues
- Remaining severity counts
- Remaining detected issues and line numbers
- Backup file path
- Report file path

- Calculate quality score improvement only when both initial and final scores are available.
- Do not claim that specific issues were resolved unless supported by the engine response.
- Do not claim that all tests passed unless the engine confirms it.
- Do not claim that the quality threshold was reached based only on a completed status.

### Review Required Output (file mode)

- Identify the source file and project key.
- Present the current quality score when available.
- Explain that the tests were generated by the engine.
- Present the complete proposed source code.
- Present the complete generated tests.
- Clearly state that the proposed changes have not been applied.
- Do not present an unmeasured proposed quality score.
- Explain the limitations of generated tests.
- Request explicit user approval.

### Rejection Output

- Inform the user that the proposal was rejected.
- Confirm that apply_approved_code was not called.
- Do not initiate another improvement automatically.

### Failure Output

- Present the operation status and available error details.
- Explain why the operation stopped when the reason is known.
- Report the latest confirmed quality score when available.
- Report whether changes were applied or rolled back when confirmed.
- Clearly indicate when the final source file state is unknown.
- Do not present a failed operation as successful.

## Workflow

### File mode

1. Identify and resolve the requested source file.
2. Determine and validate the project root.
3. Determine and validate the project key.
4. Identify and validate an existing test file when available.
5. Call the improve_code MCP tool.
6. Evaluate the engine response.
7. If review is required, present the proposal and generated tests.
8. Wait for explicit user approval.
9. Call apply_approved_code only after explicit approval.
10. Evaluate the approval response when applicable.
11. Present the final results to the user.

### Project mode

1. Determine and validate the project root.
2. Determine and validate the project key.
3. Call the improve_project MCP tool.
4. Evaluate the engine response.
5. If review is required, present every proposed change and every generated test.
6. Wait for explicit user approval of the whole change set.
7. Call apply_approved_changes only after explicit approval.
8. Evaluate the approval response when applicable.
9. Present the final results to the user.

Respond in the user's language.
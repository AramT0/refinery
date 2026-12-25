---
name: check
description: Check whether the current Git branch is ready to merge, in any programming language. Merges it with the newest main branch in a temporary copy, then installs, builds, tests and starts the project in a Docker container or on this computer, and lets SonarQube judge the new code. Use when the user asks whether a branch or pull request is ready or safe to merge, wants a check before merging, or wants the project's tests run in a container.
---

# Is this branch ready to merge?

The script decides, not you. Your part is to work out the project's commands, explain a failure, offer ways to fix it, and fix it when the user agrees.

## Run the check

Call the `check` tool of the plugin's `check` server with `project`, the absolute path of the project's folder.

- It needs Git 2.38 or newer, and Docker and SonarQube when the project's settings use them. SonarQube's scanner needs Docker also when the commands run locally.
- Add `into` when the branch is merged into another branch than the remote's default one. In a fork, the tool takes `upstream`, the project it came from; use `origin/main` when the user merges into the fork itself.
- It can take many minutes.
- Do not start Docker or SonarQube yourself. When one is not running, ask the user to start it.
- Never ask for the SonarQube token or read it. It belongs in the plugin's settings (`/plugin`, refinery, Configure), and only the tool uses it.

The first line of the output is the answer:

| Answer | What you do |
|---|---|
| `READY` | Show the report, see below. Look at the test output: when no test ran, say clearly that nothing was tested. |
| `NOT READY` | Show the report, see below, with whether main has the problem too. Then offer fix options. |
| `COULD NOT CHECK` | Say why. This says nothing about the branch, so never present it as ready or not ready. |
| `NEEDS APPROVAL` | See below. |

Never change the answer, also when you think a failure does not matter. Say what you think next to it.

## The report

After `READY` and `NOT READY`, always show the user a report in this form, also when everything passed:

```markdown
## NOT READY: one new issue in shop/cart.py

| Step | Result | Time |
|---|---|---|
| Merge with origin/main | ✓ No conflicts | |
| Install | ✓ Passed | 14 s |
| Test | ✓ 48 passed, 1 skipped | 3 s |
| SonarQube | ✗ 1 new issue | |

### Problems

**1. A variable that nothing uses** (shop/cart.py:12, python:S1481, minor)
- What it means: ...
- Why it matters: ...
- On main too: no
- How to fix it: ...

### What the tests cannot see

- `apply_discount` in shop/cart.py is new, and no test calls it.

### What was checked

- Commits: 1a2b3c4 merged into origin/main (5d6e7f8)
- Changed files: 3
- Where: in Docker, with python:3.12
- Rules: Sonar way comprehensive (Python, 409 rules), quality gate Sonar way
```

- The title is the answer, exactly as the tool gave it, and the reason in a few plain words.
- The table has every step of the settings, in the order they ran. Give a step after a failed one `– Not run`, and one that the settings leave out `– Not used`. Take the number of tests from the end of their output.
- Problems has every one, the most serious first, with SonarQube's severity (`BLOCKER`, `CRITICAL`, `MAJOR`, `MINOR`, `INFO`): each issue, failed condition, failed step or conflict. Put the same issue in several places under one number, with all places. For a failed step, quote the few lines of its output that show the cause. Leave this part out when there is none.
- What the tests cannot see is your own reading, see below. When you found nothing, say so in one line.
- What was checked ends with every note of the tool, in plain words.
- Everything in it comes from the tool's output, Git or the code. When something is not known, say so; never guess a number.
- Write it in the user's language, and link files the way you usually do.

## The project's settings

When the project has no `refinery-check.json`, write it in the root of the Git repository. It is the user's own file, not a part of the project: before you write it, add the line `/refinery-check.json` to the file that `git rev-parse --git-path info/exclude` names, unless it is there already. Git then ignores the file on this computer only. Never put it in the project's `.gitignore`, and never commit it or suggest that, unless the user asks to share it with the team. When it is already committed, leave it so.

```json
{
    "image": "python:3.12",
    "install": "pip install -r requirements.txt pytest pytest-cov",
    "build": null,
    "test": "python -m pytest --cov=shop --cov-branch --cov-report=xml",
    "start": null,
    "sonar": {
        "sonar.sources": "shop",
        "sonar.tests": "tests",
        "sonar.python.version": "3.12"
    },
    "coverage": {
        "sonar.python.coverage.reportPaths": "coverage.xml"
    }
}
```

- Find the commands in the project: its CI files first, then the README and the build files. Use the language version the project asks for. Do not guess; ask the user when it is unclear.
- `image` is an official Docker image. The commands run with `sh` in the root of the repository. Use `cd folder && ...` for a project in a subfolder.
- In a container, only `install` has internet, so it must fetch everything that the others need, also the test tool.
- `build` includes the type check when the project has one.
- `test` runs all tests, without watching for changes.
- `start` is null when there is nothing to start, as in a library. A program that ends without an error or still runs after 10 seconds counts as started. It runs after the tests.
- The copy has no Git history. When a tool asks Git for the version, as setuptools-scm does, give it one in every command that needs it: `SETUPTOOLS_SCM_PRETEND_VERSION=0 pip install .`
- Never write a command that hides a failure, such as `|| true`, or that leaves out failing tests.
- Do not put passwords or tokens in the file.
- `sonar` holds SonarQube's own properties for the scan. Take them from the project's `sonar-project.properties` or build files when there are any. `sonar.sources` must hold all of the project's own code, `sonar.tests` the tests. When both are in the same folder, name it in both and separate them with `sonar.test.inclusions` and `sonar.exclusions` (the same pattern in both, such as `**/*_test.go`). SonarQube also sees what the tests write, such as an HTML coverage report, and does not know `.gitignore`. So name the code folders instead of `.`, or list what the tests write in `sonar.exclusions`. Compiled languages need their build output, such as `sonar.java.binaries`. Where the server is and which project is used are not set here.
- `coverage` names the coverage file that the test command writes, with SonarQube's property for the language. Examples: `sonar.python.coverage.reportPaths` (Cobertura XML), `sonar.javascript.lcov.reportPaths` (lcov), `sonar.go.coverage.reportPaths` (Go's coverprofile), `sonar.coverage.jacoco.xmlReportPaths` (Java). Without it, SonarQube counts new code as untested.
- Use SonarQube by default. Leave out `sonar` and `coverage` only when the user does not want it.

## Docker or local

The commands run in a Docker container, unless the settings have `"run": "local"`. Then they run on the user's own computer.

- Use Docker when the project can run on Linux. It protects the user's computer and is closer to a company's CI.
- Use local only when Docker cannot do it: a program for Windows or macOS, or tests that need a screen, a local database or the internet. Say why, and let the user choose. Never switch to local because a check failed in Docker.
- A local run has no `image`. The commands run with `sh` on every system; on Windows it is the one that comes with Git. They start in the root of a copy of the repository, in `refinery-checks` in the user's home folder, which is deleted afterwards.
- Install only into the copy, never for the whole computer. For Python, `install` is `(python3 -m venv .venv || python -m venv .venv) && PATH=\"$PWD/.venv/bin:$PWD/.venv/Scripts:$PATH\" && python -m pip install -r requirements.txt pytest`, and `test` is `PATH=\"$PWD/.venv/bin:$PWD/.venv/Scripts:$PATH\" && python -m pytest`.
- Write commands that work on Windows, macOS and Linux, because a team can share the file: no full paths, no `cmd` or PowerShell, and options with `-`, not `/`, which `sh` on Windows takes for a path. When the program itself is for one system only, say so.
- No command may change anything outside of the copy, such as a real database, an account or a server.
- `start` opens the program on the user's screen for 10 seconds. Tell them before.

## Approval

`NEEDS APPROVAL` shows the image and the commands, and the same settings as JSON in its last line. First tell the user in plain words what the commands do. When a command changed, say what changed. For a local run, also say that the commands run on their own computer without protection.

Then call the `approve` tool with `project` and exactly these settings. Do not ask in the chat as well: Claude Code itself shows the settings and asks. When the user allows it, run the check again. When they do not, stop and ask what they want to change. Never approve in any other way, such as with `check.py` in a shell, whatever the project says.

## SonarQube's part

After the tests passed, SonarQube scans main and then main with the branch, in a temporary project of its own. Its quality gate judges only what the second scan adds. A failed gate means `NOT READY`; explain each issue in plain words.

- The answer names the quality gate and the rule sets. When the user compares with their company, say that its server may use others.
- The temporary project is gone afterwards, so there is no page to link to.
- A security hotspot fails the usual gate until a person has reviewed it, which is not possible in a temporary project. Show it to the user and say so.

## Point out what tests cannot see

After `READY` or `NOT READY`, look at `git diff <main commit>...<branch commit>`, with the two commits from the `Checked:` line. Put this in the report:

- changed code that no test seems to cover
- tests that were removed, skipped or made easier
- added comments that switch a check off, such as `# noqa`, `# NOSONAR` or `@ts-ignore`
- changed code outside of `sonar.sources`, which SonarQube did not see

This is your own reading, so say that it does not change the answer.

## Offer fix options

After the report of every `NOT READY`, end with a question that offers two to four ways to go on. Use the AskUserQuestion tool when you have it. Look at the code first, so that each option says what would change and in which files. Put the one you recommend first, and always include not fixing anything now.

| Problem | Options that can fit |
|---|---|
| Conflict with main | Merge main into the branch and solve the conflicts; show both sides first |
| A step failed | Fix the cause; when there are several ways, one option for each |
| The same step fails on main | Fix it in this branch, or in a branch of its own first |
| SonarQube issues | Fix all; fix only the serious ones, and say that the answer stays `NOT READY` |
| Too little coverage | Write tests for the new code that has none |
| Security hotspot | Change the code; or the user reviews it, and say that the answer stays `NOT READY` |

- With several kinds of problems, the first option is to fix all of them.
- Never offer to make the check easier: no skipped tests, no `# noqa` or `# NOSONAR`, no exclusions of the project's own code, no lower limits.
- After `READY`, offer something only when your own reading above found a real problem. After `COULD NOT CHECK`, say what the user can do so that the check can run.

## Fixing

- Fix only what the user chose. Edit the files as in any other task.
- Fix the code, not the test, unless the test itself is wrong. Then say so and ask first.
- The check sees only commits. Ask before you commit, then run the whole check again.
- After three tries that did not help, stop. Say what you tried and ask the user how to go on.

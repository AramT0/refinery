# Is my branch ready to merge? One-page design

**Status: approved and built on 24 December 2026.** It gave the right answer on small Python, TypeScript and Go projects and on Refinery itself, in real containers and with a real SonarQube. It replaced the old engine.

## Goal

The skill `merge-ready` answers one question: **is this branch ready to merge?** It works for any language. A second skill, `scan-only`, is the same check without tests, coverage and start, for a quick look. It says PASSED or NOT PASSED, never READY.

**Claude does the thinking. Small scripts do what must happen the same way every time.**

## How a check works

1. **Combine.** Get the newest main and merge it with the branch's commits in a temporary copy. Your own files are not touched. The copy keeps the line endings stored in Git, because Windows ones can break scripts in a Linux container. Uncommitted changes are not checked, and the answer says so.
2. **Install.** Build a container image with the project's packages. Only this step may use the internet.
3. **Run.** Build the project, run all its tests, and start it if there is something to start, in a new container without internet. The start comes last, so that a server does not take a port the tests need.
4. **Judge the new code.** SonarQube scans main, then main with the branch, in a temporary project. The first scan is the baseline, so the quality gate judges only what the branch changes, as for a pull request in the paid versions. The tests' coverage goes with the second scan.
5. **Answer.** READY or NOT READY, with the reason. Then remove the container, the copy and the SonarQube project.

| NOT READY when | How we know |
|---|---|
| The branch conflicts with main | Git reports it |
| Install, build, start or tests fail | The command's exit code is not 0 |
| SonarQube's quality gate fails | Its answer for the new code |
| A step takes too long | The time limit is reached |

If the check itself cannot run (Docker or SonarQube is off, main cannot be downloaded, SonarQube found no code), the answer is **COULD NOT CHECK**, never READY.

## Who does what

| Claude | Scripts |
|---|---|
| Works out the project's commands, once | `prepare`: make the combined copy |
| Explains why something failed | `run`: run the commands in a container |
| Offers ways to fix it, and does the one you choose in the normal session | `verdict`: read the results, give the answer |
| | `sonar`: the two scans and the quality gate |
| | `check`: call them in order, after checking your approval |
| | `server`: gives Claude the check as a tool |

Claude never decides the verdict. After a fix, the whole check runs again. After three failed tries, Claude stops and asks you.

## Docker or local

The commands run in a container, unless the settings say `"run": "local"`. That is for programs that need Windows, macOS, a screen or a local database.

- **Same check, other place.** The copy, the steps, the time limits and SonarQube are the same. Only `run` knows the difference.
- **No protection.** The commands have all the user's rights. So local is part of what the user approves, the approval warns about it, and Docker never becomes local by itself.
- **One settings file for every system.** The commands run with `sh` everywhere. Windows has it from Git.
- **Nothing stays.** The copy is in `refinery-checks` in the home folder and is deleted. Every program a command started ends with it, also when the check is stopped halfway.
- **No token.** The commands do not get the variables that hold the plugin's settings.
- **Coverage files** can hold full paths, and Windows ones. They are translated in the copy, because the scanner runs in a Linux container.

## The project's settings file

Claude writes it, you approve it, and it is saved in the project's folder as `refinery-check.json`. Git ignores it on your computer only, so it is not committed unless you want to share it:

```json
{
    "image": "python:3.12",
    "install": "pip install -r requirements.txt pytest pytest-cov",
    "build": null,
    "test": "python -m pytest --cov=shop --cov-report=xml",
    "start": null,
    "sonar": {"sonar.sources": "shop", "sonar.tests": "tests"},
    "coverage": {"sonar.python.coverage.reportPaths": "coverage.xml"}
}
```

This file is the only place that knows the language. Any change to it needs your approval again, so a branch cannot quietly make its own check easier.

Without `sonar`, the check runs without SonarQube, and the answer says so.

**The SonarQube token** is in the plugin's settings. Claude Code gives it only to the `server` program. It is never in a command, a file or an answer.

## What went, what stayed

- **Gone:** the engine, file scan, import map, scores, reports, backups, score settings, and the `analyze` and `improve` skills. Git does the undoing.
- **Stayed:** the plugin itself, the SonarQube address and token settings, `compose.yaml`, and the safety limits of the Docker sandbox (no internet during tests, limited memory and time).
- **The old version** is available under the tag `v0.81.0`, its last release.

## Known limits

- Docker keeps the packages it downloaded in its build cache. That makes the next check faster, but takes disk space.
- Code that no test runs can still be broken. Claude points out changed code without tests and changed or removed tests, but this does not change the verdict.
- The answer is only as strict as the rules and the quality gate of the SonarQube server. The answer names them.
- A security hotspot in new code fails the usual gate, because nobody can review it in a temporary project.
- For fewer than 20 new lines, SonarQube does not judge coverage. The answer says so.
- Main must build, or there is nothing to compare with.
- Tests that need a database or the internet do not work in a container, only locally.

## Rules that keep it small

1. No code for a specific language.
2. Each script does one job and can be tested on its own.
3. Before adding code, ask whether Claude, Git, Docker or the test tool can already do it.

## Decided

| Question | Answer |
|---|---|
| SonarQube? | Part of the check, unless the project leaves it out |
| Require tests for the changed lines (coverage)? | Yes, through the quality gate (80% by default) |
| Tests that already fail on main? | Still NOT READY, but the answer says that main has the same failure |

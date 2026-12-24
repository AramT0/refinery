# Is my branch ready to merge? One-page design

**Status: approved on 24 December 2026. Steps 1 and 2 are done: the scripts gave the right answer on small Python, TypeScript and Go projects in real containers.** When all steps are done, it replaces the current engine.

## Goal

One skill, `check`, answers one question: **is this branch ready to merge?** It works for any language that runs in a Linux container.

**Claude does the thinking. Small scripts do what must happen the same way every time.**

## How a check works

1. **Combine.** Get the newest main and merge it with the branch's commits in a temporary copy. Your own files are not touched. The copy keeps the line endings stored in Git, because Windows ones can break scripts in a Linux container. Uncommitted changes are not checked, and the answer says so.
2. **Install.** Build a container image with the project's packages. Only this step may use the internet.
3. **Run.** Build the project, run all its tests, and start it if there is something to start, in a new container without internet. The start comes last, so that a server does not take a port the tests need.
4. **Answer.** READY or NOT READY, with the reason. Then remove the container and the copy.

| NOT READY when | How we know |
|---|---|
| The branch conflicts with main | Git reports it |
| Install, build, start or tests fail | The command's exit code is not 0 |
| A step takes too long | The time limit is reached |

If the check itself cannot run (Docker is off, main cannot be downloaded, the commands are not approved yet), the answer is **COULD NOT CHECK**, never READY.

## Who does what

| Claude | Scripts |
|---|---|
| Works out the project's commands, once | `prepare`: make the combined copy |
| Explains why something failed | `run`: run the commands in a container |
| Fixes it in the normal session, when you ask | `verdict`: read the results, give the answer |
| | `check`: call the three in order, after checking your approval |

Claude never decides the verdict. After a fix, the whole check runs again. After three failed tries, Claude stops and asks you.

## The project's settings file

Claude writes it, you approve it, and it is saved with the project as `refinery-check.json` (not in `.refinery`, which Git ignores):

```json
{
    "image": "python:3.12",
    "install": "pip install -r requirements.txt pytest",
    "build": null,
    "test": "python -m pytest",
    "start": null
}
```

This file is the only place that knows the language. Any change to it needs your approval again, so a branch cannot quietly make its own check easier.

## What goes, what stays

- **Goes:** the engine, file scan, import map, scores, reports, backups, and the `analyze` and `improve` skills. Git does the undoing.
- **Stays:** the plugin itself and the safety limits of the Docker sandbox (no internet during tests, limited memory and time).
- **The old version** stays available under the tag `v0.51.0`.

## Known limits

- Docker keeps the packages it downloaded in its build cache. That makes the next check faster, but takes disk space.
- Code that no test runs can still be broken. Claude points out changed code without tests and changed or removed tests, but this does not change the verdict.
- Tests that need a database or the internet do not work in the first version.

## Rules that keep it small

1. No code for a specific language.
2. Each script does one job and can be tested on its own.
3. Before adding code, ask whether Claude, Git, Docker or the test tool can already do it.

## Steps

1. Build it next to the old engine, which keeps working.
2. Try it on a small Python, a TypeScript and a Go project.
3. When all three work, remove the old engine.

## Decided

| Question | Answer |
|---|---|
| SonarQube? | Not in the first version; later as an optional extra check |
| Require tests for the changed lines (coverage)? | Later, as the first addition |
| Tests that already fail on main? | Still NOT READY, but the answer says that main has the same failure |

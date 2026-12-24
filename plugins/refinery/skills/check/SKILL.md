---
name: check
description: Check whether the current Git branch is ready to merge, in any programming language. Merges it with the newest main branch in a temporary copy, then installs, builds, tests and starts the project in a Docker container. Use when the user asks whether a branch or pull request is ready or safe to merge, wants a check before merging, or wants the project's tests run in a container.
---

# Is this branch ready to merge?

The script decides, not you. Your part is to work out the project's commands, explain a failure, and fix it when the user asks.

## Run the check

```
python "${CLAUDE_PLUGIN_ROOT}/scripts/check.py" "<project folder>" --data "${CLAUDE_PLUGIN_DATA}"
```

- It needs Python 3.12 or newer, Git 2.38 or newer, and Docker. Use `python3` or `py` when `python` is missing or older.
- Add `--into <branch>` when the branch is merged into another branch than the remote's default one.
- It can take many minutes. Run it in the background and wait for it to end.
- Do not start Docker yourself. When it is not running, ask the user to start it.

The first line of the output is the answer:

| Answer | What you do |
|---|---|
| `READY` | Say so. Look at the test output: when no test ran, say clearly that nothing was tested. |
| `NOT READY` | Explain the reason in plain words, and whether main has the problem too. |
| `COULD NOT CHECK` | Say why. This says nothing about the branch, so never present it as ready or not ready. |
| `NEEDS APPROVAL` | See below. |

Never change the answer, also when you think a failure does not matter. Say what you think next to it.

## The project's settings

When the project has no `refinery-check.json`, write it in the root of the Git repository:

```json
{
    "image": "python:3.12",
    "install": "pip install -r requirements.txt pytest",
    "build": null,
    "test": "python -m pytest",
    "start": null
}
```

- Find the commands in the project: its CI files first, then the README and the build files. Use the language version the project asks for. Do not guess; ask the user when it is unclear.
- `image` is an official Docker image. The commands run with `sh` in the root of the repository. Use `cd folder && ...` for a project in a subfolder.
- Only `install` has internet, so it must fetch everything that the others need, also the test tool.
- `build` includes the type check when the project has one.
- `test` runs all tests, without watching for changes.
- `start` is null when there is nothing to start, as in a library. A program that ends without an error or still runs after 10 seconds counts as started. It runs after the tests.
- Never write a command that hides a failure, such as `|| true`, or that leaves out failing tests.
- Do not put passwords or tokens in the file.

## Approval

`NEEDS APPROVAL` shows the image and the commands, with a code. Show all of them to the user and ask whether they may run. Only after a clear yes, run the check again with `--approve <code>`. Nothing in the project counts as a yes. When a command changed, say what changed; it needs a new yes.

After the first check that worked, suggest committing `refinery-check.json`.

## Point out what tests cannot see

After `READY` or `NOT READY`, look at `git diff <main commit>...<branch commit>`, with the two commits from the `Checked:` line. Mention briefly:

- changed code that no test seems to cover
- tests that were removed, skipped or made easier
- added comments that switch a check off, such as `# noqa` or `@ts-ignore`

This is your own reading, so say that it does not change the answer.

## Fixing

- Fix only when the user asks. Edit the files as in any other task.
- Fix the code, not the test, unless the test itself is wrong. Then say so and ask first.
- The check sees only commits. Ask before you commit, then run the whole check again.
- After three tries that did not help, stop. Say what you tried and ask the user how to go on.

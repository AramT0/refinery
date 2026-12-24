---
name: scan-only
description: Let SonarQube judge the new code of the current Git branch, in any programming language, without running the tests. Lists each new issue with its file and line. Use when the user asks to scan or analyze a branch or its changes, or wants a quick look at the code quality while still working on it. For whether a branch is ready to merge, use the merge-ready skill.
---

# What does SonarQube say about this branch?

The same check as the `merge-ready` skill, but without tests, coverage and start: it merges the branch with the newest main in a temporary copy, installs and builds the project, and lets SonarQube judge only the new code.

Call the `scan_only` tool of the plugin's `check` server with `project`, the absolute path of the project's folder.

Read `${CLAUDE_PLUGIN_ROOT}/skills/merge-ready/SKILL.md` first. Its rules for the settings file, the approval, SonarQube, the fix options and fixing count here too. An approval covers both tools. The settings need `sonar`.

| Answer | What you do |
|---|---|
| `PASSED` | Say so, and that no test ran. |
| `NOT PASSED` | Explain each issue, or the step that failed, in plain words. Then offer fix options, as in the `merge-ready` skill. |
| `COULD NOT CHECK` | Say why. This says nothing about the branch. |
| `NEEDS APPROVAL` | Show the commands and ask, as in the `merge-ready` skill. |

Never say that a branch is ready to merge because of `PASSED`. Only the `merge-ready` skill can tell.

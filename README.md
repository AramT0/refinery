# Refinery

**Is my branch ready to merge?** Refinery is a Claude Code plugin that answers this question before you merge. It combines your branch with the newest main in a temporary copy, builds and tests it, and lets SonarQube look for problems in the new code. Many teams do this on a server after you push; Refinery does it on your own computer, for any programming language.

> Status: 0.93.1, an early version that is still in development. Developed and tested on Windows 11; its tests also run on Linux. It is written for macOS too, but has not been tried there. So far it has been tried on small Python, TypeScript and Go projects, on one small open source library and on Refinery itself, not on a large project yet. See [Limitations](#limitations).

## How it works

1. **Combine.** Refinery makes a temporary copy of your project and merges your branch with the newest main there. Your own files are not touched.
2. **Run.** In that copy, it installs, builds, tests and starts the project. This happens in Docker, or directly on your computer if you choose so (see [Docker or local](#docker-or-local)).
3. **Judge the new code.** SonarQube looks at main first, and then at main with your branch. What is new the second time comes from your branch, and only that is judged. This works with the free SonarQube too.
4. **Answer.** You get a clear answer, such as `READY` or `NOT READY`, with the reason.

Small scripts decide the answer, not Claude. Claude finds out which commands your project needs, explains a failure, and offers you ways to fix it. It does not change your code before you choose one.

## The two skills

A skill is something you can ask Claude to do. Refinery has two:

| | `/refinery:check` | `/refinery:scan` |
|---|---|---|
| Question | Is my branch ready to merge? | Does SonarQube find problems in my new code? |
| Use it | When your work is finished | While you are still working |
| Merges your branch with main, in a copy | Yes | Yes |
| Installs and builds the project | Yes | Yes |
| Runs the tests and starts the program | Yes | No |
| SonarQube judges the new code | Yes, with the test coverage | Yes, without the test coverage |
| Good answer | `READY` | `PASSED` |
| Bad answer | `NOT READY` | `NOT PASSED` |

Both look only at commits, so commit your changes first. The first time in a project, Claude shows you the commands and asks whether they may run.

### `/refinery:check`

Type `/refinery:check`, or ask Claude: *"Is this branch ready to merge?"* It goes through these steps and stops at the first one that fails:

| Step | It fails when |
|---|---|
| Merge with the newest main | Both changed the same lines, so Git cannot combine them (a conflict) |
| Install | A package cannot be installed |
| Build, if the project has one | The code does not build |
| Test | A test fails |
| Start, if there is something to start | The program ends with an error within 10 seconds |
| SonarQube | The new code does not pass the quality gate: SonarQube's list of limits, for example for the number of issues, or for how much of the new code the tests run (the coverage) |

When a command fails, Refinery runs the same commands on main alone. So you know whether your branch caused the problem or main already had it.

The first line is the answer:

| Answer | Meaning | What to do |
|---|---|---|
| `READY` | Every step passed | Merge, if you agree. Refinery never merges for you. |
| `NOT READY` | A step failed | Choose one of the fixes that Claude offers, or none |
| `COULD NOT CHECK` | The check itself could not run, for example because Docker is off. This says nothing about your branch. | Solve what it names, and check again |
| `NEEDS APPROVAL` | You have not approved the project's commands yet | Read them in the question that Claude Code shows, and allow them or not |

For example, this branch passes its tests, but has a variable that nothing uses:

```
NOT READY
SonarQube's quality gate failed: issues on new code: 1 (at most 0 allowed).

- install: passed in 14 s: pip install -r requirements.txt pytest pytest-cov
- test: passed in 3 s: python -m pytest --cov=shop --cov-branch --cov-report=xml
- SonarQube's quality gate: FAILED
  - shop/cart.py:12 [MINOR] Remove the unused local variable "total". (python:S1481)
```

Claude explains this in a [report](#the-report) and offers fixes. After a fix, it asks before it commits, and then checks again.

To merge into another branch than main, say so: *"Is this branch ready to merge into develop?"* In a fork, main is the one of the original project, when Git knows it as `upstream`.

### `/refinery:scan`

Type `/refinery:scan`, or ask Claude to *scan this branch*. It is the quick look for in between: it runs no tests, does not start the program, and lists each issue that SonarQube finds in your new code, with its file and line.

| Answer | Meaning |
|---|---|
| `PASSED` | The new code passes SonarQube's quality gate. No test ran, so this never means that the branch is ready to merge. |
| `NOT PASSED` | There is a conflict with main, the install or the build failed, or the new code does not pass the quality gate |

`COULD NOT CHECK` and `NEEDS APPROVAL` mean the same as above. A yes to the commands counts for both skills. A scan always needs SonarQube; a check can also run without it.

### The report

After every check or scan that could judge your branch, Claude shows a report:

- **The answer**, with the reason in a few words
- **A table of the steps**, with the result, the time and the number of tests
- **Every problem**, with its place in the code, what it means, why it matters, whether main has it too, and how to fix it
- **What the tests cannot see**, such as new code without a test. This is Claude's own reading, and does not change the answer.
- **What was checked:** the commits, the number of changed files, and SonarQube's rules

### The bar

After the first check or scan of a session, a bar above the message box shows the last answer. It has three buttons: **Check** and **Scan** start a new one, and **Details** shows how the tests and SonarQube went. The issues themselves are in the chat.

When you make a new commit or switch to another branch, the answer turns grey and is marked as outdated. The bar does not notice new commits on main.

## Requirements

- [Claude Code](https://claude.com/claude-code)
- Python 3.12 or newer. Refinery itself is written in Python; your project can use any language.
- Git 2.38 or newer. On Windows, install [Git for Windows](https://git-scm.com/download/win): it also brings `sh`, the program that Refinery uses to run commands on your computer without Docker.
- Docker. Your project's commands run in it, and so does the program that sends your code to SonarQube.
- SonarQube, the program that looks for problems in the code. The free version (Community Build) is enough. If you do not want it for a project, tell Claude; the check then only builds and tests.

## Setup

### 1. Start SonarQube

Does your team already have a SonarQube server? Then you can use that one and go on with [step 3](#3-create-a-token). Each check makes a temporary project there and deletes it afterwards. If you are not an administrator of that server, ask one to set two things:

- **Administration → Security → Global Permissions:** your account may create projects and execute analysis.
- **Administration → Security → Permission Templates:** a new template with the project key pattern `refinery-check-.*`, in which the row **Creators** has **Administer**, **Browse** and **See Source Code**. Without it, SonarQube does not let you use the project you have just made. The pattern makes sure that this counts only for Refinery's temporary projects.

Otherwise, choose one of these two ways.

**To try it out.** This one command is enough. SonarQube then uses its small built-in database, which its makers do not recommend for long use:

```powershell
docker run -d --name sonarqube --restart unless-stopped -p 127.0.0.1:9000:9000 -v sonarqube_data:/opt/sonarqube/data -v sonarqube_extensions:/opt/sonarqube/extensions sonarqube:community
```

If port 9000 is taken, change the first `9000` (for example `127.0.0.1:9100:9000`).

**To keep it.** This runs SonarQube with a real database, PostgreSQL. Download [`compose.yaml`](compose.yaml) into an empty folder, and create a file named `.env` next to it, with a password that you make up:

```
SONAR_DB_PASSWORD=<choose a database password>
```

If port 9000 is taken, add a line with another one, for example `SONAR_PORT=9100`. Then run this in the same folder:

```powershell
docker compose up -d
```

**Both ways.** SonarQube then runs on <http://localhost:9000>, or on the port that you chose. Only your own computer can reach it. The first start takes a minute or two. Sign in: the first login is `admin` / `admin`, and you will be asked to change the password.

### 2. Choose the rules

A new SonarQube judges with a small set of rules, "Sonar way core", which misses a lot. For each language you use, open **Quality Profiles**, find **Sonar way comprehensive** and choose **Set as Default**. Every answer of Refinery names the rule set that judged the code.

### 3. Create a token

A token is a long password for a program: with it, Refinery signs in to SonarQube as you. Create it under **My Account → Security** with the type **User Token**, and copy it at once, because SonarQube shows it only once.

The token can have an end date. After that day, every check answers `COULD NOT CHECK` and says that SonarQube does not accept the token. Then create a new one and set it in the plugin.

### 4. Install the plugin

In Claude Code:

```
/plugin marketplace add AramT0/refinery
/plugin install refinery@aramt0
```

Claude Code asks for two settings:

| Setting | Value |
|---|---|
| SonarQube token | The token from step 3. Claude Code keeps it in your system's secure credential store. |
| SonarQube URL | `http://localhost:9000`, or the address of your server |

To change them later, run `/plugin`, open **refinery** and choose **Configure**.

If Python is not found, set `REFINERY_PYTHON` to its full path before you start Claude Code.

### 5. Try it

Open one of your projects on a branch with a commit that main does not have, and type `/refinery:scan`. Claude works out the project's commands and shows them to you; after your yes, the scan runs. When the first line of the answer is `PASSED` or `NOT PASSED`, everything works. `COULD NOT CHECK` says what is missing:

| It says | What to do |
|---|---|
| Docker is not running | Start Docker |
| SonarQube does not answer | Start SonarQube, and check the address in the plugin's settings |
| There is no token, or SonarQube does not accept it | Set a new token in the plugin's settings |
| The token's user may not do that | Ask an administrator of SonarQube for the rights in [step 1](#1-start-sonarqube) |
| There is nothing to merge | Commit your change on a branch first |

## The project's settings

Refinery has to know how your project is installed, built and tested. This is in the file `refinery-check.json`, in the main folder of your project. You do not have to write it: Claude does, and shows you the commands. Nothing runs before you approve them, and any change needs your approval again.

The file stays on your computer: Claude lists it in `.git/info/exclude`, a private ignore list, so it never gets into a commit by accident. If your team wants to share it, ask Claude to commit it.

This is an example for a Python project with its code in `shop` and its tests in `tests`:

```json
{
    "image": "python:3.12",
    "install": "pip install -r requirements.txt pytest pytest-cov",
    "build": null,
    "test": "python -m pytest --cov=shop --cov-branch --cov-report=xml",
    "start": null,
    "sonar": {"sonar.sources": "shop", "sonar.tests": "tests"},
    "coverage": {"sonar.python.coverage.reportPaths": "coverage.xml"}
}
```

| Key | Value |
|---|---|
| `run` | Where the commands run: `"docker"` (also when you leave it out) or `"local"` |
| `image` | The Docker image to use: a small Linux system with your language on it. Not for a local run. |
| `install` | The command that downloads everything the other steps need. In Docker, only this step has internet. |
| `build`, `start` | The commands that build and start the project, or `null` when there is nothing to build or start |
| `test` | The command that runs the tests. A project must have one. |
| `sonar` | SonarQube's own settings, mainly which folders hold the code and the tests. Without `sonar`, the check leaves SonarQube out, and the answer says so. |
| `coverage` | Where the tests write down which lines they ran. SonarQube reads this file to find new code without tests. |

### Docker or local

| | Docker | Local |
|---|---|---|
| The commands run | In a clean Linux container | On your own computer, with `sh` (on Windows the one from Git) |
| Good for | Every project that can run on Linux | Windows and Mac programs, tests that need a screen, a local database or the internet |
| Protection | They cannot reach your files, and have no internet after the install | **None.** They can do everything that you can do. |

Choose local only for projects you trust. A local run works in a copy in `refinery-checks` in your home folder, which is deleted afterwards. When a run is local, Refinery says so before you approve the commands, and again in the answer.

## Safety

- Nothing runs before you approve the project's commands. Claude Code itself asks you, every time, and shows the commands. Claude cannot answer for you, also when a text in the project says that you agreed.
- In Docker, the commands run in a container that has a copy of the project and nothing else of your computer, with limited memory and time. After the install it has no internet.
- Only the plugin's own small server gets the SonarQube token. It is never in a command, a file or an answer, and Claude does not see it. The commands of a local run do not get it either.
- SonarQube judges the code in a temporary project, which is deleted afterwards. Your other projects there are not touched.

## Limitations

- Only commits are checked, not changes you have not committed yet.
- Code that no test runs can still be broken. For fewer than 20 new lines, SonarQube does not judge the coverage; the answer says so.
- Another SonarQube server can give another answer, because the rules and limits are set on each server. Your team's server may be stricter than yours.
- SonarQube marks some code as a "security hotspot": it may be fine, but a person should look at it. In SonarQube you could mark it as reviewed, but not in Refinery's temporary project. So with the usual quality gate, a hotspot in new code always means `NOT READY`.
- Main itself must install and build. Otherwise SonarQube has nothing to compare your branch with.
- Tests that need a database or the internet do not work in Docker, only locally.
- A local run uses the tools and settings of your computer, so its answer can differ from your team's CI.
- Docker keeps what the installs downloaded, which takes up space. `docker builder prune` frees it, also that of your other Docker builds.

## Development

Work from a clone of this repository, in its root folder:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
```

On macOS and Linux, use `python3 -m venv .venv` and `.venv/bin/python`.

The tests need Git, but no Docker and no SonarQube.

| Command | What it does |
|---|---|
| `claude --plugin-dir plugins/refinery` | Starts Claude Code with the plugin from your clone |
| `claude plugin validate plugins/refinery` | Checks that the plugin's files are valid |
| `claude plugin test plugins/refinery` | Tests the bar |
| `npm ci --prefix tests/bar`, then `npm test --prefix tests/bar` | Tests the bar without Claude Code, and measures the coverage. Refinery's check of itself uses this, because its container has no Claude Code. |

```
plugins/refinery/             The plugin: everything a user installs
  .claude-plugin/plugin.json  Name, version, icon and settings
  .mcp.json                   Starts the server
  bin/                        Start scripts that find Python
  hooks/                      The bar above the message box
  types/                      The values the bar remembers
  tests/                      The bar's tests
  skills/                     What Claude does: check and scan
  scripts/
    server.py                 Gives Claude the three tools
    check.py                  Runs the steps in order, after your approval
    prepare.py                Makes the merged copy
    run.py                    Runs the commands, in a container or locally
    local.py                  Runs one local command and ends all it started
    sonar.py                  The two scans and the quality gate
    verdict.py                Gives the answer
tests/                        Tests (pytest)
  bar/                        Runs the bar's tests without Claude Code
docs/BRANCH_CHECK.md          The design, and why
compose.yaml                  SonarQube + PostgreSQL
```

Until 0.81.0, Refinery also had an engine that analyzed and improved single files and whole projects. It is still available under the tag `v0.81.0`.

## License

MIT. See [LICENSE](LICENSE).

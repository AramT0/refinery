# Refinery

**Is my branch ready to merge?** Refinery is a Claude Code plugin that answers this question before you merge. It combines your branch with the newest main in a temporary copy, builds and tests it, and lets SonarQube look for problems in the new code. Many teams do this on a server after you push; Refinery does it on your own computer, for any programming language.

> Status: 0.90.0, an early version that is still in development. Developed and tested on Windows 11; its tests also run on Linux. It is written for macOS too, but has not been tried there. So far it has been tried on small Python, TypeScript and Go projects, on one small open source library and on Refinery itself, not on a large project yet. See [Limitations](#limitations).

## How it works

Ask Claude: *"Is this branch ready to merge?"*, or type `/refinery:check`.

1. **Combine.** Your commits are merged with the newest main branch in a temporary copy. Your own files are not touched.
2. **Run.** The project is installed, built, tested and started in a Docker container, or on your own computer if you choose so (see [Docker or local](#docker-or-local)).
3. **Judge the new code.** SonarQube scans main, and then main with your branch. Its quality gate judges only what your branch changes, including the test coverage. This works with the free SonarQube too.
4. **Answer.** One of these, with the reason:

| Answer | Meaning |
|---|---|
| `READY` | It merges without conflicts, every step passed, and so did the quality gate. |
| `NOT READY` | There is a conflict, a step failed, or the quality gate did. |
| `COULD NOT CHECK` | The check itself could not run, for example because Docker is off. This says nothing about your branch. |
| `NEEDS APPROVAL` | You have not approved the project's commands yet. |

For a quick look while you are still working, ask Claude to *scan this branch*, or type `/refinery:scan`. It does the same without tests, coverage and start: SonarQube alone judges the new code. The answer is `PASSED` or `NOT PASSED`, and never means that the branch is ready to merge.

From the first check of a session on, a bar above the message box shows the last answer. **Check** and **Scan** start a new one, and **Details** shows how the tests and SonarQube went. The issues themselves are in the chat. When you commit or switch to another commit, the answer turns grey and is marked as outdated. The bar does not notice new commits on main.

Small scripts decide the answer, not Claude. Claude works out the project's commands, explains a failure, and offers you ways to fix it. It changes nothing before you choose one.

## Requirements

- [Claude Code](https://claude.com/claude-code)
- Python 3.12 or newer. The plugin needs no packages.
- Git 2.38 or newer. On Windows, install [Git for Windows](https://git-scm.com/download/win): it also brings `sh`, the program that Refinery uses to run commands on your computer without Docker.
- Docker, for the container and for SonarQube's scanner
- SonarQube (the free Community Build works). A project can leave it out.

## Setup

### 1. Start SonarQube

Does your team already have a SonarQube server? Then you can use that one and go on with [step 3](#3-create-a-token). Your account must be allowed to create projects there: each check makes a temporary one and deletes it afterwards.

**Quick start (one container).** SonarQube on its built-in database, which is meant for trying it out:

```powershell
docker run -d --name sonarqube --restart unless-stopped -p 127.0.0.1:9000:9000 -v sonarqube_data:/opt/sonarqube/data -v sonarqube_extensions:/opt/sonarqube/extensions sonarqube:community
```

If port 9000 is taken, change the first `9000` (for example `127.0.0.1:9100:9000`).

**Lasting setup (SonarQube + PostgreSQL).** Download [`compose.yaml`](compose.yaml) into an empty folder, and create a `.env` file next to it:

```
SONAR_DB_PASSWORD=<choose a database password>
```

If port 9000 is taken, add another one, for example `SONAR_PORT=9100`.

```powershell
docker compose up -d
```

SonarQube then runs on <http://localhost:9000> and is only reachable from your computer. The first start takes a minute or two. Sign in: the first login is `admin` / `admin`, and you will be asked to change the password.

### 2. Choose the rules

A new SonarQube judges with a small set of rules, "Sonar way core", which misses a lot. For each language you use, open **Quality Profiles**, find **Sonar way comprehensive** and choose **Set as Default**. Every answer of Refinery names the rule set that judged the code.

### 3. Create a token

With the token, Refinery signs in to SonarQube as you. Create it under **My Account → Security** with the type **User Token**, and copy it at once, because SonarQube shows it only once.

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
| There is nothing to merge | Commit your change on a branch first |

## The project's settings

`refinery-check.json` in the root of your repository holds the project's commands. Claude writes it, and nothing in it runs before you approve it. Any change to it needs your approval again.

The file stays on your computer: Claude lists it in `.git/info/exclude`, a private ignore list, so it never gets into a commit by accident. If your team wants to share it, ask Claude to commit it.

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
| `run` | `"docker"` (the default) or `"local"` |
| `image` | The Docker image the commands run in; not for a local run |
| `install` | Gets everything the other steps need; the only step with internet |
| `build`, `test`, `start` | The commands, or null when there is nothing to do |
| `sonar` | SonarQube's properties for the scan. Without them, the check runs without SonarQube, and the answer says so. |
| `coverage` | SonarQube's property for the coverage file that the tests write |

### Docker or local

| | Docker | Local |
|---|---|---|
| The commands run | In a clean Linux container | On your own computer, with `sh` (on Windows the one from Git) |
| For | Everything that runs on Linux | Windows and Mac programs, tests that need a screen, a local database or the internet |
| Protection | They cannot reach your files, and have no internet after the install | **None.** They can do everything that you can do. |

Choose local only for projects you trust. A local run works in a copy in `refinery-checks` in your home folder, which is deleted afterwards. The same settings work on Windows, macOS and Linux, as long as the project's own tools do. The approval and the answer both say when a run is local.

## Safety

- In Docker, the commands run in a container that has a copy of the project and nothing else of your computer, with limited memory and time. After the install it has no internet.
- Only the plugin's own small server gets the SonarQube token. It is never in a command, a file or an answer, and Claude does not see it. The commands of a local run do not get it either.
- SonarQube judges the code in a temporary project, which is deleted afterwards. Your other projects there are not touched.

## Limitations

- Only commits are checked, not changes you have not committed yet.
- Code that no test runs can still be broken. For fewer than 20 new lines, SonarQube does not judge the coverage; the answer says so.
- The answer is only as strict as the rules and the quality gate of your SonarQube. Your team's server may use others.
- A security hotspot in new code fails the usual quality gate, because nobody can review it in a temporary project.
- Main must build, or there is nothing to compare with.
- Tests that need a database or the internet do not work in Docker, only locally.
- A local run uses the tools and settings of your computer, so its answer can differ from your team's CI.
- Docker keeps the packages it downloaded. `docker builder prune` frees the space.

## Development

Work from a clone of this repository, in its root folder:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
```

On macOS and Linux, use `python3 -m venv .venv` and `.venv/bin/python`.

The tests need Git, but no Docker and no SonarQube. To try the plugin from your clone, start Claude Code with `claude --plugin-dir plugins/refinery`. `claude plugin validate plugins/refinery` checks the plugin, and `claude plugin test plugins/refinery` tests its bar. The merge check has no Claude Code, so there the same tests run with the small stand-in in `tests/bar`, which also measures their coverage: `npm ci --prefix tests/bar`, then `npm test --prefix tests/bar`.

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
    server.py                 Gives Claude the two tools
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

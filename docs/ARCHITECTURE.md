# Refinery architecture

> Version numbers in this document are from before the change to `0.x`: 4.3.2 is now 0.43.2, and 2.7 is 0.27 (see the [changelog](../CHANGELOG.md)).

**Status: approved on 22 December 2026. All steps of section 8 are built.** How each part works in detail is in [DESIGN.md](DESIGN.md).

## 1. Goals

- A new language is added in one place, not in eight.
- Every file has one clear job.
- Users see no difference, except where section 8 says so.

The starting point (4.1.0): 28 files in one folder, without circular imports. 23 lines in 8 files ask which language they have, `improvement.py` has 1,392 lines, and `improve_project` alone has 265.

## 2. Who decides what

**Refinery makes every decision. SonarQube supplies data about the code.**

| Job | Who |
|---|---|
| Finding files, languages and tests | Refinery |
| Imports, circular imports, which test covers what | Refinery |
| Finding and rating issues, complexity, duplication | SonarQube |
| Score, pass mark, "is this worse than before?" | Refinery, from SonarQube's data |
| Proposing a fix | Claude |
| Accepting, testing, applying and undoing a fix | Refinery |
| Final yes to a change | You, whenever a review is required |

SonarQube cannot take over the first two. It knows a file's language only after a scan, and its free Community Build has no architecture analysis.

## 3. The flow

```text
Scan ──► Dependency graph ──► Analyze ──► Improve ──► Approve
```

1. **Scan** the folder once: what is here?
2. **Graph**: how are the files connected?
3. **Analyze**: what does SonarQube say about them?
4. **Improve**: tests, fixes, checks.
5. **Approve**: apply, analyze again, undo if it got worse.

Each step gets the results of the steps before it and does not work them out again. There is one exception: after files were changed, or when a stored change is approved later, the project is scanned again, because the old result may no longer be true.

## 4. Layers

```text
engine/
    launcher.py, bootstrap.py, mcp_server.py    start of the plugin
    workflows/     analyze, improve, approve, undo
    project/       scan, dependency graph, quality rules
    languages/     python/, javascript/, later others
    services/      SonarQube, Claude, Docker, files, backups
    core/          shared data types, interfaces, settings
```

**A layer may use only the layers below it.** SonarQube's code never knows that "improve" exists. `mcp_server.py` is the one place that picks the real SonarQube, Claude and Docker and hands them to the workflows; `check_setup` also uses the real ones, because it checks them. Files and backups are plain functions: there is no second version of them.

`launcher.py` and `bootstrap.py` stay where they are: the plugin starts them by path, and they run before the packages are installed, so they may use only Python's standard library. Every layer may use `bootstrap.py`.

## 5. The central data

**`ProjectScan`**: what is in the project. It is never edited after it was made.

| Field | Example |
|---|---|
| Languages | Python, TypeScript |
| Files to analyze | `src/cart.ts` |
| Test files | `test/cart.test.ts` |
| Left-out files, each with its reason | `types.d.ts`: type declarations only |

**`DependencyGraph`**: how the files are connected. It holds imports, users, tests and used names per file, and circular imports.

- One graph for all languages, and analyze shows it for all of them.
- **A file is known by its path** (`shop/cart.py`), never by a module name. Python's module names stay inside the Python folder, which needs them to follow imports.
- It cannot link Python to JavaScript: a web request is not an import.

## 6. The interfaces

| Interface | Question it answers | Needed for |
|---|---|---|
| `Language` (built) | Which files are mine, and which are tests? What do they import? Is their syntax valid? | Analyze |
| `FixChecker` (built) | Is this fix allowed? | Improve |
| `TestRunner` (built) | Do the project's tests pass? | Improve |
| `TestWriter` (built, optional) | How does Claude write tests for a file without any? | Improve |
| `QualitySource` | Which issues and ratings does the code have? (SonarQube) | Both |
| `FixWriter` | What could a fix look like? (Claude) | Improve |

A language has the first one, and the next two once it can be improved. With a `TestWriter`, files that no test covers can be improved too.

How the languages fill them:

| | Python | JavaScript and TypeScript |
|---|---|---|
| `Language`: files | `.py`, `test_*.py` | `.ts`, `.js` ..., `*.test.ts` |
| `Language`: reader | `ast` | tree-sitter |
| `FixChecker` | Names that other files use are kept | Every export is kept |
| `TestRunner` | pytest | Jest or Vitest, and `tsc` |
| `TestWriter` | pytest tests | Not yet |

The services have interfaces too, in `core/services.py`: `CodeAnalyzer` (SonarQube), `Assistant` (Claude) and `Containers` (Docker).

**Adding a language** means adding its file or folder to `languages/`. It is found by itself; there is no list to extend. For an analysis it needs:

1. A `Language` with a key, a name and its file extensions, and a rule for which files are tests. This is enough for scores.
2. `read_graph`, for the links between files. Until it exists, reports show the links as unknown.
3. Its parser in `requirements.txt`, when Python has none for it.
4. SonarQube must support it, because the issues come from there.

To improve files, it also needs:

5. A `FixChecker`: the syntax check, the names other files use, and the comments.
6. A `TestRunner`: the Docker image with the project's packages, and how to run the tests and read the result. `services/sandbox.py` provides the limits, the project copy and the verdict; the container is handed in.
7. If wanted, a `TestWriter`. Without it, files that no test covers are skipped.

Its changes always need approval, unless the language sets `always_review` to false.

## 7. The rules

| SOLID | What it means here |
|---|---|
| **S**ingle responsibility | One file, one job. Choosing files, asking Claude, checking a fix and applying it are four files. |
| **O**pen/closed | A new language adds files. It does not change the workflows. |
| **L**iskov substitution | Every language passes the same shared set of tests, so a workflow can trust any of them. |
| **I**nterface segregation | Small interfaces. An analyze-only language has no empty `TestRunner`. Functions get the settings they need, not the whole `config`. |
| **D**ependency inversion | Workflows get SonarQube, Claude and Docker handed in. A test hands in a stand-in. |

**An interface needs a reason:** more than one version of it exists, or tests need a stand-in. Everything else stays a plain function.

Tests check what a tool can check:

- No layer uses a layer above it, and only the server and `check_setup` use the real SonarQube, Claude and Docker (`tests/test_architecture.py`).
- No file outside `languages/` names a language (`tests/test_new_language.py`), except the few that deal with the Python the engine itself runs on.
- A made-up language that exists only in the tests is scanned, linked, reported and improved.
- Every language in the folder passes the shared tests.

## 8. The steps

Each step is one pull request. All tests pass, and an improve run on both sample projects gives the same result as before.

| Step | Work | What users notice |
|---|---|---|
| **0** | Test 4.1 with a real SonarQube, so that we start from something that works | Nothing |
| **1** (done) | `core/` and `ProjectScan`: one scan for every step. The layer test starts here. | Nothing |
| **2** (done) | A language is a file or folder in `languages/`. One dependency graph, by path, also in analyze | Reports show the links between the files of every language |
| **3** (done) | The improve part of a language: `FixChecker`, `TestRunner` and `TestWriter` | Nothing |
| **4** (done) | `services/`: SonarQube, Claude and Docker are handed in | Nothing |
| **5** (done) | `workflows/`: `improvement.py` and the longest workflow functions are split | Nothing |

After that come generated tests for JavaScript and TypeScript.

**The biggest risk was step 2.** Python's graph uses module names in many places, for example when tests import `cart` instead of `shop.cart`. That logic did not change: it stays inside `languages/python/`, which hands its result over by path.

**Tests that replace functions by file name** break when code moves. They are changed in the same step to point at the new place. What they check does not change.

## 9. Where the files went

| Before | Now |
|---|---|
| `mcp_server`, `launcher`, `bootstrap` | Stayed |
| `improvement` | `workflows/`: `improve`, `targets`, `generated_tests`, `candidates`, `feedback`, `fix_checks`, `apply_changes`, `results` |
| `analysis`, `approval` | `workflows/analyze`, `workflows/approve` and `workflows/saved_tests` |
| `report_details` | `workflows/report_details` and `workflows/report_page` |
| `backups` (undo), `setup_check`, `reporting`, `validation` | `workflows/` |
| `scoring` | `project/` |
| `sonar`, `sonar_details`, `llm`, `edits`, `sandbox`, `sandbox_image`, `file_manager`, `pending_reviews`, `run_lock` | `services/` |
| `config`, `progress`, `logger_config` | `core/` |

## 10. Decisions

| Question | Decision |
|---|---|
| Does Refinery keep its own 0-100 score? | Yes, as today, next to SonarQube's ratings |
| Move everything into layers, or only the languages? | Everything, step by step |
| May a language be analyze-only? | Yes, so that a new one can start small |
| Improve all languages in one run? | Not yet: one run takes Python, or JavaScript and TypeScript. The design leaves room for it. |
| When is the graph built? | On every project analysis and every improve run |

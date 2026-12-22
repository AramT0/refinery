import json
import pytest
from core.scan import ProjectTooLargeError
from project_files import scan_scripts
from languages.javascript.imports import build_script_context, read_path_aliases

def create(root, files):
    for path, content in files.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")

def scan(root, files, **options):
    create(root, files)
    return scan_scripts(str(root), options.pop("max_files", 200), **options)

def test_imports_with_and_without_extension(tmp_path):
    _, graph = scan(tmp_path, {
        "src/a.ts": 'import { b } from "./b.js"; import { c } from "./c"; import logo from "./logo.svg"; import x from "x";',
        "src/b.ts": "export const b = 1;",
        "src/c/index.tsx": "export const c = 1;"
    })

    assert graph.imports["src/a.ts"] == {"src/b.ts", "src/c/index.tsx"}
    assert graph.dependents["src/b.ts"] == {"src/a.ts"}
    assert graph.used_names["src/b.ts"] == {"b"}

def test_aliases_from_tsconfig(tmp_path):
    create(tmp_path, {
        "tsconfig.json": '{\n  // the app\n  "extends": "./base",\n  "references": [{ "path": "./tsconfig.app.json" }],\n}',
        "base.json": {"compilerOptions": {"baseUrl": "."}},
        "tsconfig.app.json": '{ "compilerOptions": { "paths": { "@/*": ["./src/*"], "~shop": ["./src/shop.ts"] } } /* , */ }'
    })
    _, graph = scan(tmp_path, {
        "src/a.ts": 'import { b } from "@/lib/b"; import s from "~shop"; import { b as again } from "src/lib/b";',
        "src/lib/b.ts": "export const b = 1;",
        "src/shop.ts": "export default 1;"
    })

    assert graph.imports["src/a.ts"] == {"src/lib/b.ts", "src/shop.ts"}

def test_damaged_and_circular_tsconfig(tmp_path):
    create(tmp_path, {"tsconfig.json": {"extends": "./other.json"}, "other.json": {"extends": "./tsconfig.json"}})
    assert read_path_aliases(str(tmp_path), "tsconfig.json") == []

    create(tmp_path, {"tsconfig.json": "{ not json"})
    assert read_path_aliases(str(tmp_path), "tsconfig.json") == []

def test_aliases_never_leave_the_project(tmp_path):
    create(tmp_path, {"tsconfig.json": {"compilerOptions": {"paths": {"@/*": ["../../*"]}}}})

    assert read_path_aliases(str(tmp_path), "tsconfig.json") == [("@/", "", True, [])]

def test_test_through_an_index_file_covers_the_definition(tmp_path):
    _, graph = scan(tmp_path, {
        "src/index.ts": 'export * from "./a"; export { b } from "./b"; import { c } from "./c"; export { c };',
        "src/a.ts": "export const a = 1;",
        "src/b.ts": "export const b = 1;",
        "src/c.ts": "export const c = 1;",
        "test/a.test.ts": 'import { a, c } from "../src";'
    })

    assert graph.tests_for["src/a.ts"] == {"test/a.test.ts"}
    assert graph.tests_for["src/c.ts"] == {"test/a.test.ts"}
    assert graph.tests_for["src/b.ts"] == set()

def test_mocks_and_types_are_no_tests(tmp_path):
    _, graph = scan(tmp_path, {
        "a.ts": "export const a = 1;",
        "b.ts": "export interface B {}",
        "a.test.ts": 'import { a } from "./a"; import type { B } from "./b"; vi.mock("./a");'
    })

    assert graph.tests_for == {"a.ts": set(), "b.ts": set()}
    assert graph.used_names["b.ts"] == {"B"}

def test_nested_packages_are_left_out(tmp_path):
    project_files, _ = scan(tmp_path, {
        "package.json": {}, "a.ts": "", "tools/package.json": {}, "tools/b.ts": "", "tools/b.test.ts": ""
    })

    assert project_files.source_files == ["a.ts"]
    assert project_files.test_files == []
    # They are still copied into the sandbox.
    assert project_files.excluded_files == ["tools/b.test.ts", "tools/b.ts"]

def test_unreadable_files_and_cycles(tmp_path):
    (tmp_path / "latin.js").write_bytes(b"// \xe9\nx = 1;")
    _, graph = scan(tmp_path, {
        "broken.ts": "export function (", "a.js": 'import "./b";', "b.js": 'import "./a";'
    })

    assert sorted(graph.parse_errors) == ["broken.ts", "latin.js"]
    assert graph.unreadable_files == ["latin.js"]
    assert graph.cycles == [["a.js", "b.js"]]

def test_limits(tmp_path):
    create(tmp_path, {"a.ts": "", "b.js": ""})

    with pytest.raises(ProjectTooLargeError):
        scan_scripts(str(tmp_path), 1)

    with pytest.raises(ValueError, match="No JavaScript or TypeScript"):
        scan_scripts(str(tmp_path), 10, ["*.ts", "*.js"])

def test_context_names_the_exports(tmp_path):
    _, graph = scan(tmp_path, {
        "a.ts": 'import { b } from "./b"; export const a = (x: number) => b(x);',
        "b.ts": "export function b(x: number): number { return x }",
        "a.test.ts": 'import { a } from "./a";'
    })
    context = build_script_context(str(tmp_path), "a.ts", graph)

    assert "- b.ts: b: function( x : number ): number" in context
    assert "Files that use this file: a.test.ts" in context
    assert "exactly the same signature): a: arrow( x : number )" in context

def test_every_package_has_its_own_aliases(tmp_path):
    aliases = {"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}
    create(tmp_path, {
        "web/tsconfig.json": aliases, "web/src/a.ts": 'import { b } from "@/b";', "web/src/b.ts": "export const b = 1;",
        "admin/tsconfig.json": aliases, "admin/src/a.ts": 'import { b } from "@/b";', "admin/src/b.ts": "export const b = 1;"
    })
    _, graph = scan_scripts(tmp_path)

    assert graph.imports["web/src/a.ts"] == {"web/src/b.ts"}
    assert graph.imports["admin/src/a.ts"] == {"admin/src/b.ts"}

def test_file_that_cannot_be_read_has_unknown_links(tmp_path):
    _, graph = scan(tmp_path, {"broken.ts": "export function (", "a.ts": 'import "./broken";'})

    assert graph.unknown_links == {"broken.ts"}
    # SonarQube decides whether the file really has a syntax error.
    assert graph.syntax_errors == []
    assert graph.untested_files() == ["a.ts"]

def test_tool_settings_need_no_tests(tmp_path):
    _, graph = scan(tmp_path, {"vite.config.ts": "export default {};", "empty.ts": "", "a.ts": "export const a = 1;"})

    assert graph.untested_files() == ["a.ts"]

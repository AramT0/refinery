import pytest
from languages.javascript.fixes import ScriptFixChecker
from languages.javascript.code import (
    find_script_api_breaks,
    get_script_comment_block,
    get_script_comments,
    get_script_header_end,
    is_valid_script,
    read_script
)

def exports(code, path="a.ts"):
    return {name: str(signature) for name, signature in read_script(code, path).exports.items()}

def imports(code, path="a.ts"):
    return {item.specifier: set(item.names) for item in read_script(code, path).imports}

@pytest.mark.parametrize("code, path, valid", [
    ("const a = <b>x</b>;", "a.jsx", True),
    ("const a = <b>x</b>;", "a.tsx", True),
    ("const a = <string>x;", "a.ts", True),
    ("const a: number = 1;", "a.js", False),
    ("export function f( {", "a.ts", False)
])
def test_syntax_by_extension(code, path, valid):
    assert is_valid_script(code, path) is valid

def test_exports_and_signatures():
    code = (
        "export default late;\n"
        "async function late(a, b = 1) {}\n"
        "export const arrow = async (x: number): Promise<void> => {}, one = 1, { d, e: [f] } = q;\n"
        "export abstract class Cart extends Base {\n"
        "  static make(): Cart {}\n  get total() { return 1 }\n  count = 1;\n"
        "  #hidden = 1;\n  private secret() {}\n}\n"
        "export const api = { get(a) {}, late, deep: { x: 1 } };\n"
        "export type Kind = 'a' | 'b';\n"
        "function own() {}\n"
    )

    assert exports(code) == {
        "default": "async function( a , b = 1 )",
        "arrow": "async arrow( x : number ): Promise < void >",
        "one": "value", "d": "value", "f": "value",
        "Cart": "class extends Base",
        "static Cart.make": "function( ): Cart",
        "get Cart.total": "function( )",
        "Cart.count": "value",
        "api": "value",
        "api.get": "function( a )",
        "api.late": "async function( a , b = 1 )",
        "api.deep": "value",
        "Kind": "type Kind = 'a' | 'b'"
    }

def test_commonjs_exports():
    code = (
        "function f(x) {}\n"
        "module.exports = { f, n: 1 };\n"
        "exports.g = function (z) {};\n"
        "exports = module.exports.h = x => x;\n"
    )

    assert exports(code, "a.js") == {
        "f": "function( x )", "n": "value", "g": "function( z )", "h": "arrow( x )"
    }
    assert exports("module.exports = function (a) {};", "a.js") == {"module.exports": "function( a )"}

def test_overloads_are_counted_once():
    code = "export function f(a: number): void;\nexport function f(a: string): void;\nexport function f(a: any) {}\n"

    assert exports(code)["f"].count("function(") == 3

def test_imports():
    code = (
        'import React, { useState as use } from "react";\nimport * as all from "./all";\nimport "./side";\n'
        'export * from "./star";\nexport { a as b } from "./named";\n'
        'const { c, d: e } = require("./common");\nconst lazy = () => import("./lazy");\n'
        'require("./effect");\nconst one = require("./member").one;\n'
    )

    assert imports(code) == {
        "react": {"default", "useState"}, "./all": {"*"}, "./side": set(), "./star": {"*"}, "./named": {"a"},
        "./common": {"c", "d"}, "./lazy": {"*"}, "./effect": set(), "./member": {"one"}
    }
    assert not read_script(code, "a.ts").has_dynamic_import
    assert read_script("import(name)", "a.ts").has_dynamic_import

@pytest.mark.parametrize("code, type_only", [
    ('import type { A } from "./a";', True),
    ('import { type A, type B } from "./a";', True),
    ('import { type A, b } from "./a";', False),
    ('import a, { type A } from "./a";', False)
])
def test_type_imports(code, type_only):
    assert read_script(code, "a.ts").imports[0].type_only is type_only

def test_mocked_modules():
    code = (
        'vi.mock("./a"); jest.mock("./b", () => ({}));\nvi.mock(import("./c"));\n'
        'vi.mock("./real", async () => ({ ...(await vi.importActual("./real")) }));\n'
    )

    assert read_script(code, "a.test.ts").mocked == {"./a", "./b", "./c"}

def test_syntax_error_is_raised():
    with pytest.raises(SyntaxError):
        read_script("export function (", "a.ts")

# ---------------------------------------------------------------------
# API check
# ---------------------------------------------------------------------

@pytest.mark.parametrize("before, after", [
    ("export var x = 1;", "export const x = 1;"),
    ("export function f(p: P) {}", "export function f(p: Readonly<P>): void {}"),
    ("export interface P { a: string }", "export interface P {\n  readonly a: string;\n}"),
    ("import { a } from './x';\nexport { a };", "export { a } from './x';"),
    ("export function f(a, b) {}", "// note\nexport function f(\n  a,\n  b,\n) {}"),
    ("export class A { private x() {} }", "export class A {}"),
    ("function f(a) {}\nexport { f };", "export function f(a) {}")
])
def test_harmless_changes_keep_the_api(before, after):
    assert find_script_api_breaks(before, after, "a.ts") == []

@pytest.mark.parametrize("before, after, reason", [
    ("export function f(a) {}", "function f(a) {}", "f was removed"),
    ("export function f(a) {}", "export function f(a, b) {}", "f changed"),
    ("export function f(a) {}", "export async function f(a) {}", "f changed"),
    ("export function f(): number { return 1 }", "export function f(): string { return '1' }", "f changed"),
    ("export default f;", "export const f = 1;", "default was removed"),
    ("export class A { x(a) {} }", "export class A { x() {} }", "A.x changed"),
    ("export class A { static x() {} }", "export class A { x() {} }", "static A.x was removed"),
    ("'use client';\nexport const a = 1;", "export const a = 1;", "directive use client was removed"),
    ("module.exports = { a, b };", "module.exports = { a };", "b was removed"),
    ("export * from './x';", "export {};", "* from ./x was removed")
])
def test_api_breaks(before, after, reason):
    breaks = find_script_api_breaks(before, after, "a.js" if "number" not in before else "a.ts")

    assert len(breaks) == 1
    assert breaks[0].startswith(reason)

# ---------------------------------------------------------------------
# Comments
# ---------------------------------------------------------------------

COMMENTS = "#!/usr/bin/env node\n// license\n\n/* a\n b */\n// c\nconst x = '// no'; // d\n\n// e\n"

def test_comments():
    assert [line for line, _ in get_script_comments(COMMENTS, "a.js")] == [1, 2, 4, 6, 7, 9]
    assert get_script_header_end(COMMENTS, "a.js") == 7
    assert get_script_header_end("// only\n", "a.js") == 2

@pytest.mark.parametrize("line, block", [(5, {4, 6}), (6, {4, 6}), (7, set()), (9, {9}), (3, set())])
def test_comment_block(line, block):
    assert get_script_comment_block(COMMENTS, line, "a.js") == block

def test_added_suppressions():
    find_added_suppressions = ScriptFixChecker().find_added_suppressions
    original = "// eslint-disable-next-line\nf();\n"

    assert find_added_suppressions(original, original, "a.ts") == []
    assert find_added_suppressions(original, original + "g(); // NOSONAR\n", "a.ts") == ["// NOSONAR"]
    assert find_added_suppressions(original, original + original, "a.ts") == ["// eslint-disable-next-line"]
    assert find_added_suppressions("", "const a = 'NOSONAR';", "a.ts") == []

@pytest.mark.parametrize("original, candidate, problem", [
    ("export namespace Tax { export function rate(a: number): void {} const x = 1 }", "export namespace Tax { const x = 1 }",
     "Tax.rate was removed"),
    ("export namespace Tax { export const f = (a) => a; }", "export namespace Tax { export const f = (a, b) => a; }",
     "Tax.f changed from arrow( a ) to arrow( a , b )"),
    ("export namespace A { export namespace B { export const c = 1 } }", "export namespace A { export namespace B { } }",
     "A.B.c was removed"),
    ("if (typeof module !== 'undefined') { module.exports = { f }; }\nfunction f(a) {}", "function f(a) {}", "f was removed"),
    ("if (x) exports.f = 1; else { exports.g = 2; }", "if (x) exports.f = 1;", "g was removed"),
])
def test_exports_inside_a_namespace_or_condition_are_kept(original, candidate, problem):
    assert problem in find_script_api_breaks(original, candidate, "a.ts")
    assert find_script_api_breaks(original, original, "a.ts") == []

def test_inner_names_of_a_namespace_may_change():
    original = "export namespace Tax { const x = 1; export const y = 2 }"

    assert find_script_api_breaks(original, original.replace("const x = 1; ", ""), "a.ts") == []

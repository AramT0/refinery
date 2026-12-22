"""Checks of a fix in a JavaScript or TypeScript file, and what Claude is told about the file."""

import re
from languages.base import FixChecker
from languages.javascript.code import (
    find_script_api_breaks,
    get_script_comment_block,
    get_script_comments,
    get_script_header_end,
    is_valid_script
)
from languages.javascript.imports import build_script_context

class ScriptFixChecker(FixChecker):
    empty_values = "null, undefined or NaN"
    prompt_rules = (
        "Keep every exported name, whether it is listed as used or not. Do not import packages the file does "
        "not import yet. Never hide an issue with a comment such as NOSONAR, eslint-disable or @ts-ignore, "
        "or with a cast to any.\n"
    )
    suppression = re.compile(
        r"NOSONAR|eslint-disable|@ts-(ignore|nocheck|expect-error)|biome-ignore|oxlint-disable", re.IGNORECASE
    )

    def is_valid_code(self, source_code, path):
        return is_valid_script(source_code, path)

    def find_problem(self, source_code, candidate_code, path, graph):
        hidden = self.find_hidden_issues(source_code, candidate_code, path)

        if hidden:
            return hidden

        breaks = find_script_api_breaks(source_code, candidate_code, path)

        return f"api_break: {'; '.join(breaks)}" if breaks else None

    def describe_context(self, project_root, path, graph):
        return build_script_context(project_root, path, graph)

    def get_comments(self, source_code, path):
        return get_script_comments(source_code, path)

    def get_header_end(self, source_code, path):
        return get_script_header_end(source_code, path)

    def get_comment_block(self, source_code, line, path):
        return get_script_comment_block(source_code, line, path)

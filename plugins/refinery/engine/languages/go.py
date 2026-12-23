"""Go. It is analyzed, not improved yet."""

import re
from pathlib import Path, PurePosixPath
from languages.base import Language

# Go's own rule for generated files: this line, before the package clause.
# https://go.dev/s/generatedcode
GENERATED = re.compile(r"^// Code generated .* DO NOT EDIT\.$")

# The go command ignores "testdata"; its files may be broken on purpose.
SKIPPED_FOLDERS = {
    "vendor": "its folder vendor holds other people's packages",
    "testdata": "its folder testdata holds data for tests"
}

def is_generated(file_path):
    try:
        with open(file_path, encoding="utf-8", errors="replace") as file:
            for line in file:
                if GENERATED.match(line.rstrip()):
                    return True

                if line.startswith("package "):
                    return False
    except OSError:
        # Kept, so an unreadable source file is not left out silently.
        pass

    return False

class Go(Language):
    key = "go"
    names = {"go": "Go"}
    extensions = {".go": "go"}
    exclude_tests = True

    def is_test_file(self, path):
        return path.endswith("_test.go")

    def why_skipped(self, project_root, path):
        for folder in PurePosixPath(path).parent.parts:
            if folder in SKIPPED_FOLDERS:
                return SKIPPED_FOLDERS[folder]

        return "it is generated" if is_generated(Path(project_root) / path) else None

LANGUAGE = Go()

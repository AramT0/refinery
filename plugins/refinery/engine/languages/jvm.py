"""Java and Kotlin: one project mixes them and shares their tests. They are analyzed, not improved yet."""

import re
from itertools import takewhile
from pathlib import PurePosixPath
from languages.base import Language

TEST_FOLDERS = {"test", "tests"}
# The usual names of test classes: CartTest, CartTests, CartIT, TestCart.
TEST_CLASS = re.compile(r"(Test|Tests|TestCase|[a-z0-9]IT)$|^Test(?=[A-Z0-9_])")
# What Maven and other tools write. Gradle's "build" is never entered at
# all (see core.paths).
OUTPUT_FOLDERS = {"target", "out"}

def is_test_folder(folders, index):
    """
    "src/test", "src/androidTest" and a "test" folder at the top hold
    tests. Below "src/main" the same name is only a package.
    """

    if index == 0:
        return folders[0] in TEST_FOLDERS

    return folders[index - 1] == "src" and (folders[index] in TEST_FOLDERS or folders[index].endswith("Test"))

class JavaKotlin(Language):
    key = "java_kotlin"
    names = {"java": "Java", "kotlin": "Kotlin"}
    # Not ".kts": those are build scripts.
    extensions = {".java": "java", ".kt": "kotlin"}
    exclude_tests = True

    def is_test_file(self, path):
        path = PurePosixPath(path)
        folders = path.parent.parts

        return (
            TEST_CLASS.search(path.stem) is not None
            or any(is_test_folder(folders, index) for index in range(len(folders)))
        )

    def why_skipped(self, project_root, path):
        # Below "src" these are packages, such as "adapter.out".
        for folder in takewhile(lambda name: name != "src", PurePosixPath(path).parent.parts):
            if folder in OUTPUT_FOLDERS:
                return f"its folder {folder} holds build output"

        return None

LANGUAGE = JavaKotlin()

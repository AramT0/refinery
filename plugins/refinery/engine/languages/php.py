"""PHP. It is analyzed, not improved yet."""

from pathlib import PurePosixPath
from languages.base import Language

TEST_FOLDERS = {"test", "tests", "Test", "Tests"}

class Php(Language):
    key = "php"
    names = {"php": "PHP"}
    extensions = {".php": "php"}
    exclude_tests = True

    def is_test_file(self, path):
        path = PurePosixPath(path)

        return path.stem.endswith("Test") or any(folder in TEST_FOLDERS for folder in path.parent.parts)

    def why_skipped(self, project_root, path):
        path = PurePosixPath(path)

        if "vendor" in path.parent.parts:
            return "its folder vendor holds other people's packages"

        if path.name.endswith(".blade.php"):
            return "it is a template, not PHP code"

        return None

LANGUAGE = Php()

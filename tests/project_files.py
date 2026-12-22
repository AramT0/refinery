"""The files and graphs of a test project, picked the way the workflows pick them."""

import sys
from workflows.analyze import scan_project
from core.scan import EXCLUDED, SOURCE, TEST, ProjectFiles
from languages.javascript.files import KEY as SCRIPTS
from languages.python.modules import KEY as PYTHON
from project.scanner import scan_files, select_for_analysis

def find_python_files(root, exclude=()):
    scan = scan_files(root, exclude)

    return ProjectFiles(*(scan.paths(role, {"python"}) for role in (SOURCE, TEST, EXCLUDED)))

def find_files(root, max_files=sys.maxsize, exclude=()):
    return select_for_analysis(scan_files(root, exclude), max_files)

def scan_language(root, key, max_files=sys.maxsize, exclude=()):
    """Returns (project_files, graph) of an improvement run."""

    return scan_project(str(root), {"target": key, "max_project_files": max_files, "exclude": list(exclude)})

def scan_python(root, max_files=sys.maxsize, exclude=()):
    return scan_language(root, PYTHON, max_files, exclude)

def scan_scripts(root, max_files=sys.maxsize, exclude=()):
    return scan_language(root, SCRIPTS, max_files, exclude)

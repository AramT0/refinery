"""The files of a test project, picked the way the workflows pick them."""

import sys
from analysis import scan_project
from languages import SCRIPTS
from project.scanner import scan_files, select_python_files, select_scripts

def find_python_files(root, max_files=sys.maxsize, exclude=()):
    return select_python_files(scan_files(root, exclude), max_files)

def find_scripts(root, max_files=sys.maxsize, exclude=()):
    return select_scripts(scan_files(root, exclude), max_files)

def scan_scripts(root, max_files=sys.maxsize, exclude=()):
    """Returns (project_files, graph) of an improvement run on JavaScript and TypeScript."""

    return scan_project(str(root), {"target": SCRIPTS, "max_project_files": max_files, "exclude": exclude})

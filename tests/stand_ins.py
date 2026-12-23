"""
Stand-ins for SonarQube, Claude and Docker (see core/services.py). They
accept only the calls the interfaces have, and remember them.
"""

from unittest.mock import create_autospec
from core.services import Assistant, CodeAnalyzer, Containers, Services

NO_DETAILS = {"project": None, "files": {}, "quality_gate": None, "quality_gate_problems": [], "rules": {}, "ratings_problem": None}

def fake_sonar(issues=(), details=None):
    sonar = create_autospec(CodeAnalyzer, instance=True)
    sonar.url = "http://localhost:9000"
    sonar.find_issues.return_value = list(issues)
    sonar.get_details.return_value = details or NO_DETAILS

    return sonar

def fake_claude(answers=None):
    """answers: one text for every prompt, or a function that gets the prompt and the system prompt."""

    claude = create_autospec(Assistant, instance=True)

    if callable(answers):
        claude.ask.side_effect = answers
    else:
        claude.ask.return_value = answers

    return claude

def fake_docker(run=None):
    """run: a function that returns the TestRun of each container."""

    docker = create_autospec(Containers, instance=True)
    docker.image_exists.return_value = True
    docker.find_images.return_value = []
    docker.list_images.return_value = []
    docker.run.side_effect = run

    return docker

def fake_services(sonar=None, claude=None, docker=None):
    return Services(sonar or fake_sonar(), claude or fake_claude(), docker or fake_docker())

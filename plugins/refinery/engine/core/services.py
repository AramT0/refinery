"""
What the workflows need from outside, as interfaces. mcp_server.py picks
the real SonarQube, Claude and Docker (services/) and hands them in; a
test hands in stand-ins.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass

class AssistantError(Exception):
    """One request got no answer. Another request may still work."""

class CodeAnalyzer(ABC):
    """Finds and rates the issues in code."""

    # Where its pages are, for links in reports.
    url: str

    @abstractmethod
    def keep_results(self, project_key):
        """
        A context manager around find_issues and get_details: while it is
        open, no other run replaces the results of this project key.
        """

    @abstractmethod
    def find_issues(self, project_root, project_key, sources, tests=None, coverage=None):
        """
        Analyzes the files and returns their issues. sources: one absolute
        path, or a list of paths relative to project_root like tests.
        coverage: the tests' coverage (see project.coverage.read_coverage).
        """

    @abstractmethod
    def get_details(self, project_key, rule_keys):
        """Ratings, measures and rule descriptions of the last analysis (see sonar_details.get_sonar_details)."""

class Assistant(ABC):
    """Answers a prompt with text."""

    @abstractmethod
    def check_available(self):
        """Raises SetupError when it cannot be used."""

    @abstractmethod
    def ask(self, prompt, system_prompt):
        """Raises AssistantError when this request failed, SetupError when every request would."""

class Containers(ABC):
    """Builds images and runs the tests in isolated containers."""

    @abstractmethod
    def check_available(self):
        """Raises SetupError when it cannot be used."""

    @abstractmethod
    def image_exists(self, image):
        pass

    @abstractmethod
    def pull_image(self, image, timeout):
        """Gets the newest version of an image from its registry. Without one, the local image stays."""

    @abstractmethod
    def build_image(self, tag, dockerfile, context_files, build_timeout, labels):
        """
        context_files: {name: text}, the only files the build can see.
        labels: {name: value}, see find_images. Raises SetupError.
        """

    @abstractmethod
    def find_images(self, labels):
        """The names of the images that have all these labels."""

    @abstractmethod
    def list_images(self):
        """Every image Refinery made: {"name", "size" (bytes), "created", "labels"}."""

    @abstractmethod
    def remove_image(self, image):
        """Removes an image. Returns why not, when something still uses it, else None."""

    @abstractmethod
    def run(self, command, container_name, test_timeout, sandbox_config, tag, read_output):
        """
        Runs a test container and returns a sandbox.TestRun, which
        read_output(exit_code, output, tag) makes from the output.
        """

@dataclass(frozen=True)
class Services:
    analyzer: CodeAnalyzer
    assistant: Assistant
    containers: Containers

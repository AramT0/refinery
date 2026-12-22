"""Builds the one dependency graph of a project, whatever its languages are."""

import logging
from core.graph import DependencyGraph

logger = logging.getLogger(__name__)

def build_graph(project_root, files_by_language):
    """files_by_language: (Language, ProjectFiles) pairs."""

    graph = DependencyGraph()

    for language, files in files_by_language:
        part = language.read_graph(project_root, files)

        if language.knows_syntax_errors:
            part.syntax_errors = list(part.parse_errors)

        graph.add(part)

    graph.cycles = find_cycles(graph.imports)

    logger.info(
        "Dependency graph built. Files: %s | Import edges: %s | Cycles: %s",
        len(graph.files),
        sum(len(targets) for targets in graph.imports.values()),
        len(graph.cycles)
    )

    return graph

def find_cycles(imports):
    # Tarjan's algorithm: every strongly connected component with more
    # than one module (or a module importing itself) is an import cycle.
    # It keeps its own stack instead of calling itself, because a long
    # import chain would exceed Python's recursion limit.
    indexes = {}
    low_links = {}
    stack = []
    on_stack = set()
    cycles = []

    def enter(module):
        indexes[module] = low_links[module] = len(indexes)
        stack.append(module)
        on_stack.add(module)
        visits.append((module, iter(sorted(imports[module]))))

    def close_component(module):
        component = []

        while not component or component[-1] != module:
            member = stack.pop()
            on_stack.remove(member)
            component.append(member)

        if len(component) > 1 or module in imports[module]:
            cycles.append(sorted(component))

    for start in sorted(imports):
        if start in indexes:
            continue

        visits = []
        enter(start)

        while visits:
            module, remaining = visits[-1]
            imported = next(remaining, None)

            if imported is None:
                visits.pop()

                if low_links[module] == indexes[module]:
                    close_component(module)

                if visits:
                    importer = visits[-1][0]
                    low_links[importer] = min(low_links[importer], low_links[module])

            elif imported not in indexes:
                enter(imported)

            elif imported in on_stack:
                low_links[module] = min(low_links[module], indexes[imported])

    return sorted(cycles)

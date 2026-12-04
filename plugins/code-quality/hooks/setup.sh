#!/usr/bin/env bash
# SessionStart hook: prepares the Python environment of the MCP server.
# Finds Python 3.12+ under its usual names, then runs engine/bootstrap.py.
# Whatever this prints is added to Claude's context for the session, so
# it stays silent when nothing needed to be done.

find_python() {
    for candidate in python3.13 python3.12 python3 python py; do
        if command -v "$candidate" >/dev/null 2>&1; then
            if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1; then
                echo "$candidate"
                return 0
            fi
        fi
    done

    return 1
}

if [ -n "$CODE_QUALITY_PYTHON" ]; then
    PYTHON="$CODE_QUALITY_PYTHON"
elif ! PYTHON="$(find_python)"; then
    echo "code-quality setup failed: Python 3.12 or newer was not found (tried python3.13, python3.12, python3, python, py). Install it, or set CODE_QUALITY_PYTHON to its path, then start a new session."
    exit 0
fi

"$PYTHON" "$CLAUDE_PLUGIN_ROOT/engine/bootstrap.py"

# A failed setup is reported through the message above; the session
# itself goes on.
exit 0

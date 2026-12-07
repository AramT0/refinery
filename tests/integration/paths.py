"""
Locations used by the integration scripts. Importing this module also
makes the engine's modules importable, so it is imported first:

    import paths  # noqa: F401  (must come before engine imports)

Run the scripts from anywhere: python tests/integration/<script>.py

The engine reads SONAR_TOKEN and SONAR_HOST_URL only from the
environment. For development, put them in a .env file in the repository
root; this module copies its KEY=value lines into the environment.
A variable already set in the environment wins.
"""

import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ENGINE_ROOT = REPO_ROOT / "plugins" / "refinery" / "engine"
SAMPLE_PROJECT = REPO_ROOT / "examples" / "shop-project"
SAMPLE_PROJECT_KEY = "shop-project"

if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

ENV_FILE = REPO_ROOT / ".env"

# shortcut: plain KEY=value lines only (no multi-line values or ${VAR}),
# use python-dotenv if the file ever needs more.
if ENV_FILE.is_file():
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()

        if line and not line.startswith("#") and "=" in line:
            key, value = line.removeprefix("export ").split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))

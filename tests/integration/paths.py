"""
Locations used by the integration scripts. Importing this module also
makes the engine's modules importable, so it is imported first:

    import paths  # noqa: F401  (must come before engine imports)

Run the scripts from anywhere: python tests/integration/<script>.py
"""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ENGINE_ROOT = REPO_ROOT / "plugins" / "refinery" / "engine"
SAMPLE_PROJECT = REPO_ROOT / "examples" / "shop-project"
SAMPLE_PROJECT_KEY = "shop-project"

if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

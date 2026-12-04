import json
import os
from pathlib import Path
from dotenv import load_dotenv

ENGINE_ROOT = Path(__file__).resolve().parent

def initialize_environment():
    env_path = ENGINE_ROOT.parent / ".env"

    load_dotenv(env_path, override=True)

    if not os.getenv("SONAR_TOKEN"):
        raise RuntimeError("SONAR_TOKEN is not configured.")

def get_sonar_properties():
    properties = {}

    properties_path = ENGINE_ROOT / "sonar-project.properties"

    with open(properties_path, "r", encoding="utf-8") as file:
        for line in file:
            if "=" in line:
                result = line.split("=", 1)
                result_key = result[0].strip()
                result_value = result[1].strip()
                properties[result_key] = result_value

    return properties

def get_config():
    config_path = ENGINE_ROOT / "config.json"

    with open(config_path, "r", encoding="utf-8") as file:
        config = json.load(file)

    return config

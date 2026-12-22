import paths  # noqa: F401  (makes the engine importable; must come first)
import logging
from services.claude import call_llm

logging.basicConfig(level=logging.INFO)

prompt = "Reply with exactly: CONNECTION_SUCCESS"

response = call_llm(prompt, llm_timeout=120)

print("LLM response:", response.strip())

assert response.strip() == "CONNECTION_SUCCESS"

print("Real LLM connection test passed.")
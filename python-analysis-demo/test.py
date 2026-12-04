import subprocess
import shutil

claude_path = shutil.which("claude")

print("Claude executable:", claude_path)

assert claude_path is not None, "Claude executable not found."

result = subprocess.run(
    [claude_path, "--version"],
    capture_output=True,
    text=True,
    check=True,
    timeout=10
)

print("Claude version:", result.stdout.strip())

print("\nClaude CLI accessibility test passed.")
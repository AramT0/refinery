import os
import subprocess
import shutil
import tempfile
import uuid
import logging
from file_manager import write_source_code

logger = logging.getLogger(__name__)

def run_sandbox_tests(source_code, source_file_path, test_file_path, test_timeout, sandbox_config):
    container_name = f"python-test-{uuid.uuid4().hex}"

    logger.info("Starting sandbox tests.")
    logger.debug("Sandbox container name: %s", container_name)

    with tempfile.TemporaryDirectory() as temp_dir:
        source_name = os.path.basename(source_file_path)
        test_name = os.path.basename(test_file_path)
        sandbox_source_path = os.path.join(temp_dir, source_name)
        write_source_code(sandbox_source_path, source_code)
        shutil.copy2(test_file_path, temp_dir)
        command = [
            "docker", "run",
            "--name", container_name,
            "--rm",
            "--network", "none",
            "--memory", sandbox_config["memory"],
            "--cpus", sandbox_config["cpus"],
            "--pids-limit", str(sandbox_config["pids_limit"]),
            "--read-only",
            "--tmpfs", f"/tmp:rw,noexec,nosuid,size={sandbox_config['tmpfs_size']}",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--mount",
            f"type=bind,source={temp_dir},target=/app,readonly",
            sandbox_config["image"], 
            "python", "-B", "-m", "pytest", 
            test_name, "-v", 
            "-p", "no:cacheprovider"
            ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=test_timeout
            )

            logger.debug("Sandbox return code: %s", result.returncode)

            if result.returncode == 0:
                logger.info("Sandbox tests passed successfully.")
                return True
            elif result.returncode == 1:
                logger.warning("Sandbox tests failed.")
                return False
            else:
                raise RuntimeError(
                    f"Unexpected sandbox return code: {result.returncode}"
                )
        except subprocess.TimeoutExpired:
            logger.error(
                "Sandbox tests timed out after %s seconds.",
                test_timeout
            )
            raise
        finally:
            logger.debug("Cleaning up sandbox container: %s", container_name)
            cleanup_result = subprocess.run(
                ["docker", "rm", "-f", container_name],
                capture_output=True,
                text=True,
                timeout=sandbox_config["cleanup_timeout"]
            )
            if cleanup_result.returncode != 0:
                if "No such container" not in cleanup_result.stderr:
                    raise RuntimeError(
                        f"Container cleanup failed. "
                        f"Return code: {cleanup_result.returncode}"
                    )
import logging
import sys


def setup_logging(config):
    logging.basicConfig(
        level=config["log_level"],
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        stream=sys.stderr,
        force=True
    )
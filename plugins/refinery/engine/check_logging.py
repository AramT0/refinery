import logging
from logger_config import setup_logging
from config import get_config

setup_logging(get_config())

logger = logging.getLogger(__name__)

logger.debug("Debug message")
logger.info("Info message")
logger.warning("Warning message")
logger.error("Error message")
logger.critical("Critical message")
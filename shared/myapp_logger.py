"""
myapp_logger.py
"""

import logging
import os
from logging.handlers import TimedRotatingFileHandler

BASE_LOG_DIR = os.path.expanduser("~/Automations-v2/logs")

LOG_FORMAT = "%(asctime)s  [%(service_layer)s]  %(levelname)-7s  %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def get_logger(service: str, layer: str) -> logging.Logger:
    """
    Return a configured logger for a given service and layer.

    Args:
        service: name of the service e.g. "school", "tesco", "imessage_bot"
        layer:   one of "collector", "orchestrator", "delivery", "watchdog"

    Returns:
        A logging.Logger that writes to:
            ~/Automations-v2/logs/<layer>/<service>.log
        Rotated daily at midnight, 30 days kept.
    """

    logger_name = f"{layer}.{service}"

    logger = logging.getLogger(logger_name)
    if logger.handlers:
        return logger

    logger.setLevel(logging.DEBUG)

    log_dir = os.path.join(BASE_LOG_DIR, layer)
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, f"{service}.log")

    handler = TimedRotatingFileHandler(
        filename=log_path,
        when="midnight",
        interval=1,
        backupCount=30,
        encoding="utf-8",
    )
    handler.setLevel(logging.DEBUG)

    formatter = ServiceLayerFormatter(
        fmt=LOG_FORMAT,
        datefmt=DATE_FORMAT,
        service_layer=f"{layer.upper()}/{service.upper()}",
    )
    handler.setFormatter(formatter)

    logger.addHandler(handler)

    logger.propagate = False

    return logger


class ServiceLayerFormatter(logging.Formatter):
    """
    Custom formatter that injects a fixed [LAYER/SERVICE] tag into every line
    via a LogRecord attribute rather than a filter, keeping the format string clean.
    """

    def __init__(self, fmt, datefmt, service_layer):
        super().__init__(fmt=fmt, datefmt=datefmt)
        self.service_layer = service_layer

    def format(self, record):
        record.service_layer = self.service_layer
        return super().format(record)


if __name__ == "__main__":
    import tempfile

    tmp = tempfile.mkdtemp()
    BASE_LOG_DIR = tmp

    log = get_logger("test_service", "collector")

    log.debug("This is a DEBUG message")
    log.info("This is an INFO message")
    log.warning("This is a WARNING message")
    log.error("This is an ERROR message")

    log_path = os.path.join(tmp, "collector", "test_service.log")
    print(f"\nLog written to: {log_path}\n")
    with open(log_path) as f:
        print(f.read())

    print("myapp_logger.py self-test PASSED")

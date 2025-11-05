# -*- coding: utf-8 -*-"

"""
Logger initialization
"""

import logging
from typing import Optional


def logger_init(name: Optional[str] = None) -> logging.Logger:
    """
    Initialization of the console logger.

    :return: logger instance
    """
    root_logger = logging.getLogger()
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(
        logging.Formatter("%(asctime)s %(processName)s %(threadName)s %(levelname)s %(message)s")
    )
    root_logger.addHandler(console_handler)
    root_logger.setLevel(logging.INFO)
    return logging.getLogger(name or __name__)



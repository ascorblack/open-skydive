"""Marks when each stage of a command happens. Marks never hold what was said or shown."""

import logging
import time

logger = logging.getLogger(__name__)


def mark(stage: str, **fields: float | str | bool) -> None:
    detail = "".join(f" {name}={value}" for name, value in fields.items())
    logger.info("%s at=%.4f%s", stage, time.perf_counter(), detail)

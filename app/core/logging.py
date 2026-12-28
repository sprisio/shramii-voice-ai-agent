"""Log operational messages only. Never pass customer turns or configuration."""

import logging
import re


class SafeFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        line = re.sub(r"(?i)\b[\w+.-]+://\S+", "[URL hidden]", line)
        return re.sub(
            r"(?i)\b([\w-]*(?:api[_-]?key|password|secret|token|authorization)"
            r"['\"]?\s*[:=]\s*|bearer\s+).*",
            r"\1[hidden]",
            line,
        )


def configure_logging(level: str) -> logging.Logger:
    logger = logging.getLogger("shramii")
    logger.setLevel(level)
    logger.propagate = False
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            SafeFormatter(
                "%(asctime)s %(levelname)s %(name)s run=%(run_id)s %(message)s",
                defaults={"run_id": "-"},
            )
        )
        logger.addHandler(handler)
    return logger

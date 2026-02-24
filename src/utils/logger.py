import json
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any


SENSITIVE_PATTERNS = [
    # Common secret-style key-value pairs
    re.compile(r'(?i)(password|secret|token|api[_-]?key|authorization)\s*[:=]\s*([^\s,;]+)'),
    # Bearer tokens
    re.compile(r'(?i)bearer\s+[a-z0-9\-._~+/]+=*'),
    # Reset-password links with token query parameter
    re.compile(r'(?i)(/reset-password\?token=)([^\s]+)'),
]


class RedactingFilter(logging.Filter):
    """Redact secrets in log records before they are emitted."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        for pattern in SENSITIVE_PATTERNS:
            if pattern.pattern.lower().startswith('(?i)(/reset-password'):
                msg = pattern.sub(r'\1[REDACTED]', msg)
            elif 'bearer' in pattern.pattern.lower():
                msg = pattern.sub('Bearer [REDACTED]', msg)
            else:
                msg = pattern.sub(lambda m: f"{m.group(1)}=[REDACTED]", msg)

        record.msg = msg
        record.args = ()
        return True


class JsonFormatter(logging.Formatter):
    """JSON formatter for structured, machine-searchable logs."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "logger": record.name,
            "level": record.levelname,
            "message": record.getMessage(),
        }
        event_data = getattr(record, "event_data", None)
        if isinstance(event_data, dict):
            payload.update(event_data)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=True)


def setup_logger(name: str, log_file: str, level: int = logging.INFO) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.setLevel(level)

    # Avoid duplicate handlers on repeated imports in dev/test processes.
    if logger.handlers:
        return logger

    formatter = JsonFormatter()
    handler = logging.FileHandler(log_file)
    handler.setFormatter(formatter)
    handler.addFilter(RedactingFilter())

    logger.addHandler(handler)
    return logger


def security_log(logger: logging.Logger, event: str, **fields: Any) -> None:
    """Emit a structured security event record."""
    logger.info(
        event,
        extra={
            "event_data": {
                "event": event,
                **fields,
            }
        },
    )


current_date = datetime.now().strftime("%Y-%m-%d")
log_directory = os.path.join(os.getcwd(), "logs")
os.makedirs(log_directory, exist_ok=True)
log_filename = f"{log_directory}/crewai_{current_date}.log"

security_log_level = os.getenv("SECURITY_LOG_LEVEL", "INFO").upper()
log_level = getattr(logging, security_log_level, logging.INFO)

LOGGER = setup_logger(name="log", log_file=log_filename, level=log_level)

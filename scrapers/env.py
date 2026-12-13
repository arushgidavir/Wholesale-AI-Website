from __future__ import annotations

import os
from pathlib import Path

SCRAPERS_ENV_PATH = Path(__file__).resolve().parent / ".env"


def parse_env_line(raw_line: str) -> tuple[str, str] | None:
    """Parse a single .env line into (key, value), or None for blanks/comments."""
    line = raw_line.strip()
    if not line or line.startswith("#"):
        return None
    if line.startswith("export "):
        line = line[len("export ") :].lstrip()
    if "=" not in line:
        return None
    key, value = line.split("=", 1)
    key = key.strip()
    if not key:
        return None

    value = value.strip()
    if value[:1] in ("'", '"'):
        quote = value[0]
        end = value.find(quote, 1)
        value = value[1:end] if end != -1 else value[1:]
    else:
        # Strip an unquoted trailing inline comment (requires leading whitespace).
        comment_index = value.find(" #")
        if comment_index != -1:
            value = value[:comment_index]
        value = value.strip()
    return key, value


def load_scrapers_env(env_path: Path = SCRAPERS_ENV_PATH) -> None:
    """Load scrapers/.env into os.environ without overriding existing shell values."""
    if not env_path.exists():
        return
    try:
        lines = env_path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return
    for raw_line in lines:
        parsed = parse_env_line(raw_line)
        if parsed is None:
            continue
        key, value = parsed
        if key not in os.environ:
            os.environ[key] = value

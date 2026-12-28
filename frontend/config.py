from os import getenv
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values


def configuration():
    env = dotenv_values(Path(__file__).resolve().parents[1] / ".env")
    base = getenv("DASHBOARD_API_URL", env.get("DASHBOARD_API_URL") or "http://127.0.0.1:8000")
    url = urlsplit(base)
    if (
        url.scheme != "http"
        or url.hostname not in {"localhost", "127.0.0.1"}
        or url.username
        or url.query
        or url.fragment
    ):
        raise ValueError("Loopback API required")
    return base.rstrip("/"), getenv("OPERATOR_TOKEN", env.get("OPERATOR_TOKEN"))

"""Create a private local demo configuration once. Never echo credentials."""

import socket
from pathlib import Path
from secrets import token_hex
from uuid import uuid4

from dotenv import dotenv_values, set_key

ROOT = Path(__file__).resolve().parents[1]


def check_port(port: int) -> None:
    with socket.socket() as sock:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", port))


def available(start: int) -> int:
    for port in range(start, start + 100):
        try:
            check_port(port)
            return port
        except OSError:
            continue
    raise SystemExit(f"No free local port near {start}. Check Windows port reservations.")


def configure(root: Path = ROOT) -> None:
    path = root / ".env"
    if not path.exists():
        template = (root / ".env.example").read_text(encoding="utf8")
        template = template.replace("=56438", f"={available(35432)}").replace(
            "=58018", f"={available(37019)}"
        )
        with path.open("x", encoding="utf8") as file:
            file.write(template)
            file.write(f"\nCOMPOSE_PROJECT_NAME=shramii_demo_{token_hex(6)}\n")
    values = dotenv_values(path)
    for name in ("COORD_PG_PASSWORD", "COORD_MONGO_PASSWORD", "OPERATOR_TOKEN", "API_COHORT"):
        if not values.get(name):
            value = str(uuid4()) if name == "API_COHORT" else token_hex(24)
            set_key(path, name, value, quote_mode="never")


if __name__ == "__main__":
    configure()

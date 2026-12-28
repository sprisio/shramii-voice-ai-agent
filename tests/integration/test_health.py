import socket

from fastapi.testclient import TestClient


def test_startup_and_health_without_network(monkeypatch):
    connect = socket.socket.connect

    def deny_connection(sock, address):
        # Windows asyncio creates a loopback socket pair for its event loop.
        if address[0] in {"127.0.0.1", "::1"} and address[1] not in {5432, 27017}:
            return connect(sock, address)
        raise AssertionError("Unexpected external connection")

    monkeypatch.setattr(socket.socket, "connect", deny_connection)
    from app.main import app

    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "service": "shramii-ai"}
        assert client.post("/health").status_code == 405
        assert client.get("/").status_code == 404

import hashlib
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
import requests

from app.rag import model


@pytest.mark.parametrize("status", [200, 206, 503])
def test_interrupted_weights(tmp_path, monkeypatch, status):
    monkeypatch.setattr(model, "CACHE", tmp_path)
    monkeypatch.setattr(model, "FILES", ("model.safetensors",))
    monkeypatch.setattr(model, "WEIGHTS", hashlib.sha256(b"abcdef").hexdigest())
    (tmp_path / "model.partial").write_bytes(b"abc")

    def get(url, *, headers, **kwargs):
        assert headers == {"Range": "bytes=3-"}
        return nullcontext(
            SimpleNamespace(
                status_code=status,
                headers={"Content-Range": "bytes 3-5/6"},
                iter_content=lambda size: [b"def" if status == 206 else b"abcdef"],
            )
        )

    monkeypatch.setattr(requests, "get", get)
    target = tmp_path / "model.safetensors"
    if status == 503:
        with pytest.raises(RuntimeError, match="503"):
            model.download()
        assert not target.exists()
    else:
        model.download()
        assert target.read_bytes() == b"abcdef"

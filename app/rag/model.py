"""Explicit download, then local-only CPU inference."""

import hashlib
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REVISION = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
CACHE = ROOT / ".cache" / "minilm" / REVISION
FILES = (
    "modules.json",
    "1_Pooling/config.json",
    "config.json",
    "config_sentence_transformers.json",
    "sentence_bert_config.json",
    "special_tokens_map.json",
    "tokenizer_config.json",
    "tokenizer.json",
    "sentencepiece.bpe.model",
    "model.safetensors",
)
WEIGHTS = "eaa086f0ffee582aeb45b36e34cdd1fe2d6de2bef61f8a559a1bbc9bd955917b"


def download():
    import requests

    for name in FILES:
        target = CACHE / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file():
            if name != "model.safetensors" or checksum(target) == WEIGHTS:
                continue
        temp = target.with_suffix(".partial")
        # Resume only the digest-pinned weights. Some servers ignore Range.
        offset = temp.stat().st_size if name == "model.safetensors" and temp.exists() else 0
        if offset >= 470_641_600:
            offset = 0
        with requests.get(
            f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{name}",
            headers={"Range": f"bytes={offset}-"} if offset else {},
            stream=True,
            timeout=(45, 90),
        ) as response:
            resumed = (
                offset > 0
                and response.status_code == 206
                and response.headers.get("Content-Range", "").startswith(f"bytes {offset}-")
            )
            if response.status_code != 200 and not resumed:
                raise RuntimeError(
                    f"Model download failed for {name}: HTTP {response.status_code}"
                )
            with temp.open("ab" if resumed else "wb") as dest:
                for block in response.iter_content(1024 * 512):
                    dest.write(block)
        if name == "model.safetensors" and checksum(temp) != WEIGHTS:
            raise RuntimeError("Model checksum mismatch")
        temp.replace(target)
        print("Downloaded", name, flush=True)


def checksum(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


@lru_cache(maxsize=1)
def encoder():
    if not all((CACHE / name).is_file() for name in FILES):
        raise RuntimeError("Missing local model. Run python -m scripts.rag download")
    if checksum(CACHE / "model.safetensors") != WEIGHTS:
        raise RuntimeError("Invalid local model weights")
    import torch
    from sentence_transformers import SentenceTransformer

    torch.set_num_threads(min(4, torch.get_num_threads()))
    return SentenceTransformer(
        str(CACHE), device="cpu", local_files_only=True, trust_remote_code=False
    )

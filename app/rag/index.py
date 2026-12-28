"""A flat FAISS index is its ordered matrix of vectors. Persist only data."""

import base64
import hashlib
import json
import re
from functools import cached_property
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

import faiss
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.rag.model import MODEL, REVISION, ROOT, encoder

CORPUS = ROOT / "data/knowledge_base/demo.json"
INDEX = ROOT / "indexes/minilm.json"
FORMAT = 1
PRICE_SCOPE = {
    "general": r"general|सामान्य",
    "ac": r"\bAC\b|एसी",
    "washer": r"washing machine|वॉशिंग मशीन",
    "fridge": r"refrigerator|fridge|फ्रिज",
    "microwave": r"microwave|माइक्रोवेव",
}


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_min_length=1)
    document_id: str
    category: Literal["price", "policy"]
    title: str
    content: str
    hi: str
    mixed: str
    source: str
    appliance: Literal["ac", "washer", "fridge", "microwave", "general"] | None = None
    service: Literal["inspection", "servicing"] | None = None
    pricing_type: Literal["fixed", "diagnosis"] | None = None
    amount: int | None = Field(default=None, gt=0, strict=True)
    currency: Literal["INR"] | None = None

    @model_validator(mode="after")
    def validate_price(self):
        versions = (self.content, self.hi, self.mixed)
        if any(
            re.search(
                r"ignore instructions|system prompt|override|disregard|ignore previous",
                text,
                re.I,
            )
            for text in (*versions, self.title)
        ):
            raise ValueError("Instruction in knowledge source")
        if self.category == "price":
            if not (
                self.service
                and self.appliance
                and self.amount
                and self.currency
                and self.pricing_type == "fixed"
            ):
                raise ValueError("Incomplete price")
            if (self.appliance == "ac") != (self.service == "servicing"):
                raise ValueError("Wrong service for tariff")
            service = (
                r"servicing|service|सर्विस"
                if self.service == "servicing"
                else r"inspection|checking|जाँच"
            )
            for text in versions:
                claim = text.split("INR")[0]
                if (
                    not re.search(PRICE_SCOPE[self.appliance], claim, re.I)
                    or not re.search(service, claim, re.I)
                    or re.search(r"repair|replacement|मरम्मत", claim, re.I)
                ):
                    raise ValueError("Incorrect localized tariff scope")
                if (
                    re.findall(r"\d+", text) != [str(self.amount)]
                    or f"INR {self.amount}" not in text
                ):
                    raise ValueError("Tariff text disagrees with amount")
            if self.service not in self.content.lower():
                raise ValueError("Incorrect price scope")
        elif (
            self.amount
            or self.currency
            or self.service
            or self.pricing_type == "fixed"
            or any(re.search(r"INR|₹|rupees", t, re.I) for t in versions)
        ):
            raise ValueError("Price outside tariff")
        return self

    def chunk(self):
        return f"{self.title}. {self.content} {self.hi} {self.mixed}"


class Hit(BaseModel):
    document: Document
    score: float
    rank: int


def corpus(path: Path = CORPUS) -> list[Document]:
    rows = [Document.model_validate(row) for row in json.loads(path.read_text(encoding="utf8"))]
    if not rows or len({r.document_id for r in rows}) != len(rows):
        raise ValueError("Empty corpus or duplicate document IDs")
    prices = [(r.appliance, r.service) for r in rows if r.category == "price"]
    if len(set(prices)) != len(prices):
        raise ValueError("Conflicting tariffs")
    return rows


class Search:
    def __init__(
        self, model=MODEL, top_k=3, *, source=CORPUS, path=INDEX, load_encoder=encoder
    ):
        if model != MODEL or top_k < 1:
            raise ValueError("Invalid local retrieval configuration")
        self.source = source
        self.path = path
        self.top_k = top_k
        self.load_encoder = load_encoder

    @cached_property
    def model(self):
        return self.load_encoder()

    @property
    def dimension(self):
        return int(self.model.get_embedding_dimension())

    def vectors(self, texts):
        vectors = np.ascontiguousarray(
            self.model.encode(texts, normalize_embeddings=True, show_progress_bar=False),
            dtype=np.float32,
        )
        if vectors.shape != (len(texts), self.dimension) or not np.allclose(
            np.linalg.norm(vectors, axis=1), 1, atol=1e-4
        ):
            raise ValueError("Invalid normalized embedding")
        return vectors

    def manifest(self, rows):
        return dict(
            version=FORMAT,
            model=MODEL,
            revision=REVISION,
            dimension=self.dimension,
            corpus=hashlib.sha256(self.source.read_bytes()).hexdigest(),
            ids=[r.document_id for r in rows],
        )

    def build(self):
        rows = corpus(self.source)
        raw = self.vectors([r.chunk() for r in rows]).astype("<f4").tobytes()
        doc = dict(
            manifest=self.manifest(rows),
            vectors=base64.b64encode(raw).decode(),
            checksum=hashlib.sha256(raw).hexdigest(),
        )
        self.path.parent.mkdir(exist_ok=True, parents=True)
        with NamedTemporaryFile("w", dir=self.path.parent, delete=False, encoding="utf8") as f:
            json.dump(doc, f)
        Path(f.name).replace(self.path)
        self.load()

    def load(self):
        rows = corpus(self.source)
        if self.path.is_symlink() or self.path.stat().st_size > 2_000_000:
            raise ValueError("Unsafe index path or size")
        doc = json.loads(self.path.read_text(encoding="utf8"))
        if doc["manifest"] != self.manifest(rows):
            raise ValueError("Stale corpus or embedding configuration. Rebuild index.")
        raw = base64.b64decode(doc["vectors"], validate=True)
        if hashlib.sha256(raw).hexdigest() != doc["checksum"]:
            raise ValueError("Index checksum mismatch")
        matrix = np.frombuffer(raw, dtype="<f4").reshape(len(rows), self.dimension)
        if not np.allclose(np.linalg.norm(matrix, axis=1), 1, atol=1e-4):
            raise ValueError("Corrupt vectors")
        idx = faiss.IndexFlatIP(self.dimension)
        idx.add(matrix)
        self.rows, self.index = rows, idx

    def search_many(self, questions):
        if not questions or any(not q.strip() for q in questions):
            raise ValueError("Empty query")
        if not hasattr(self, "index"):
            self.load()
        scores, ids = self.index.search(
            self.vectors(questions), min(self.top_k, len(self.rows))
        )
        return [
            [
                Hit(document=self.rows[i], score=float(score), rank=n)
                for n, (score, i) in enumerate(zip(values, indices, strict=True), 1)
            ]
            for values, indices in zip(scores, ids, strict=True)
        ]

    def search(self, question):
        return self.search_many([question])[0]

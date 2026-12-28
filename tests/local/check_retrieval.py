"""Explicit CPU model check outside the default pytest discovery pattern."""

import numpy as np

from app.rag.answer import THRESHOLD, ask
from app.rag.evaluation import evaluate
from app.rag.index import Search
from scripts.rag import M7, QUESTIONS


def test_real_cpu(tmp_path):
    search = Search(path=tmp_path / "test.json")
    search.build()
    assert search.index.ntotal == 18
    assert search.model.device.type == "cpu"
    vectors = search.vectors(QUESTIONS[:3])
    assert vectors.shape == (3, 384)
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1)
    other = Search(path=search.path)
    assert other.model is search.model
    for question, key in zip(QUESTIONS, ["ac", "washer", "fridge", "cancel"], strict=True):
        assert ask(other, question).supporting_document_ids == [key]
    for q in [M7, "मरम्मत की कुल कीमत क्या है?", "Fridge repair ka total charge kya hai?"]:
        result = ask(other, q)
        assert result.hits and result.requires_human_review and "INR" not in result.answer
    measured = evaluate(other, THRESHOLD)["metrics"]["held_out"]["overall"]
    assert measured["false_acceptance"]["correct"] == 0
    assert measured["pricing"]["rate"] == 1

"""Evaluate retrieval and deterministic evidence selection without generation."""

import json

from app.rag.evidence import decide
from app.rag.index import Search
from app.rag.model import ROOT

DATA = ROOT / "data/samples/retrieval.json"


def summarize(rows):
    yes = [r for r in rows if r["expected"]]
    no = [r for r in rows if not r["expected"]]
    prices = [r for r in yes if r["expected_amount"] is not None]

    def measure(group, success):
        count = sum(bool(success(r)) for r in group)
        return {
            "correct": count,
            "total": len(group),
            "rate": round(count / len(group), 4) if group else None,
        }

    return {
        "top1": measure(yes, lambda r: r["hits"][0]["id"] == r["expected"]),
        "recall3": measure(yes, lambda r: any(h["id"] == r["expected"] for h in r["hits"][:3])),
        "correct_evidence": measure(yes, lambda r: r["expected"] == r["accepted"]),
        "abstention": measure(no, lambda r: not r["accepted"]),
        "false_acceptance": measure(no, lambda r: r["accepted"]),
        "pricing": measure(
            prices,
            lambda r: r["expected"] == r["accepted"] and r["amount"] == r["expected_amount"],
        ),
    }


def evaluate(search: Search, threshold: float, calibration_only=False):
    if search.top_k != 3:
        raise ValueError("Use top_k=3 for evaluation")
    data = json.loads(DATA.read_text(encoding="utf8"))
    if calibration_only:
        data = [r for r in data if r["split"] == "calibration"]
    rankings = search.search_many([r["question"] for r in data])
    rows = []
    for sample, hits in zip(data, rankings, strict=True):
        doc, reason = decide(sample["question"], hits, threshold)
        rows.append(
            {
                **sample,
                "expected_amount": sample.get("expected_amount"),
                "hits": [
                    dict(id=h.document.document_id, score=round(h.score, 6)) for h in hits
                ],
                "accepted": doc.document_id if doc else None,
                "reason": reason,
                "amount": doc.amount if doc else None,
            }
        )
    metrics = {}
    for split in ["all", "calibration", "held_out"]:
        group = [r for r in rows if split == "all" or r["split"] == split]
        if group:
            metrics[split] = {
                "overall": summarize(group),
                **{
                    lang: summarize([r for r in group if r["language"] == lang])
                    for lang in ["en", "hi", "mixed"]
                },
            }
    return dict(
        manifest=search.manifest(search.rows), threshold=threshold, metrics=metrics, rows=rows
    )

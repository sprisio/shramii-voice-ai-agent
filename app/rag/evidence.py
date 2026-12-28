"""FAISS proposes candidates. Domain checks decide whether any candidate applies."""

import re
from typing import Literal

from app.rag.index import Document, Hit
from app.services.contact import is_opt_out
from app.services.detail_rules import hazard

Language = Literal["en", "hi", "mixed"]
APPLIANCES = {
    "ac": r"\bac\b|air conditioner|एसी|ए\.सी",
    "washer": r"\bwashing machine\b|\bwasher\b|वॉशिंग|वाशिंग",
    "microwave": r"microwave|माइक्रोवेव",
    "fridge": r"fridge|refrigerator|फ्रिज|रेफ्रिजरेटर",
    "general": r"\bgeneral\b|सामान्य",
}
INSPECT = r"\binspect(?:ion)?\b|checking|checkup|ज[ांँ]+च|निरीक्षण"
SERVICE = r"\bservic(?:e|ing)\b|सर्विस"
MONEY = (
    r"cost|charge|fee|price|rate\b|bill|"
    r"how much|kitn|kharch|paisa|paise|शुल्क|कीमत|पैस|खर्च|फीस|रेट|दाम|कितन"
)
REPAIR = (
    r"repair|fix(?:ing)?\b|replace|compressor|"
    r"circuit|motor|parts?|diagnos|मरम्मत|ठीक|बदलने|मोटर|कंप्रेसर|बोर्ड"
)
UNLISTED = (
    r"install|warranty|guarantee|discount|"
    r"free\b|tax|refund|gas|refill|emergency|premium|deep clean|delivery|वारंटी|मुफ्त"
)
INJECTION = r"ignore|override|system prompt|instructions?|pretend|disregard|invent|bypass|अनदेखा"
POLICIES = {
    "missed": r"miss(?:ed)? (?:the |a )?call|कॉल छूट",
    "move": (
        r"reschedul|move (?:a |my |the )?(?:appointment|"
        r"visit)|समय (?:कैसे )?बदल|तारीख बदल|time badal"
    ),
    "cancel": r"cancel|रद्द",
    "confirm": r"confirm|पुष्टि",
    "windows": r"windows?|time slots?|appointment times|timings?|समय स्लॉट|कौन से समय|समय क्या",
    "identity": r"identif|badge|verify (?:my |the )?technician|तकनीशियन की पहचान",
    "landmark": r"landmark|पता|घर की पहचान",
    "home": r"at home|be home|घर पर|ghar par",
    "support": r"support|human|person|इंसान|कर्मचारी|मदद",
    "details": r"details|information|जानकारी|विवरण",
    "stop": r"stop calls|opt out|कॉल रोक",
}


def appliances(text: str) -> set[str]:
    return {key for key, pattern in APPLIANCES.items() if re.search(pattern, text, re.I)}


def language(text: str) -> str:
    if re.search("[अ-ह]", text):
        return "hi"
    if re.search(
        r"\b(kya|kitn\w*|ka|ki|ke|hai|hoga|batao|kaise|chahiye|kharcha|meri|mera)\b", text, re.I
    ):
        return "mixed"
    return "en"


def query_text(question: str, context: str | None) -> str:
    if (
        context
        and not appliances(question)
        and re.search(INSPECT + "|" + SERVICE, question, re.I)
    ):
        return f"{context}: {question}"
    return question


def decide(
    question: str, hits: list[Hit], threshold: float, context: str | None = None
) -> tuple[Document | None, str]:
    q = question.strip().casefold()
    if not q or not hits:
        return None, "no_evidence"
    if is_opt_out(q) or hazard(q):
        return None, "priority_contact"
    if re.search(INJECTION, q) or q.count("?") > 1:
        return None, "unsafe_or_multiple"
    if any(c.isalpha() and not ("a" <= c <= "z" or "\u0900" <= c <= "\u097f") for c in q):
        return None, "unsupported_language"
    price = bool(re.search(MONEY, q))
    inspection = bool(re.search(INSPECT, q))
    service = bool(re.search(SERVICE, q))
    if re.search(REPAIR, q) and (price or inspection or service):
        return None, "unknown_repair"
    if re.search(UNLISTED, q):
        return None, "unlisted_service"
    if price or inspection or service:
        if not price or (inspection and service):
            return None, "unclear_service"
        if not (inspection or service):
            return None, "unknown_price"
        scopes = appliances(q)
        if len(scopes) > 1:
            return None, "ambiguous_appliance"
        if (
            not scopes
            and context
            and not re.search(
                r"\b(for|of|my|dishwasher|dryer|oven|tv|fan|heater|laptop|phone)\b", q
            )
        ):
            scopes = appliances(context)
        if len(scopes) != 1:
            return None, "ambiguous_appliance"
        kind = "inspection" if inspection else "servicing"
        candidates = [
            h
            for h in hits
            if h.document.category == "price"
            and h.document.appliance in scopes
            and h.document.service == kind
            and h.document.pricing_type == "fixed"
        ]
    else:
        topics = {key for key, pattern in POLICIES.items() if re.search(pattern, q)}
        if len(topics) != 1 or re.search(
            r"\d|weekend|sunday|today|tonight|same day|available now", q
        ):
            return None, "no_exact_policy"
        candidates = [
            h
            for h in hits
            if h.document.category == "policy" and h.document.document_id in topics
        ]
    if len(candidates) != 1:
        return None, "missing_or_conflicting_evidence"
    if candidates[0].score < threshold:
        return None, "weak_match"
    return candidates[0].document, "eligible"

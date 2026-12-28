"""Conservative validation of quoted facts. No availability or allocation here."""

import re
import unicodedata

from app.db.seed import SLOTS
from app.schemas.detail import MAX_TURNS, DetailResult, Extraction

WINDOWS = ", ".join(f"{h:02}:00-{h + 2}:00" for h in SLOTS)
DANGER = re.compile(
    r"burning (?:smell|odou?r)|smell of burning|\bsmoke\b|\bspark(?:s|ing)\b|"
    r"जलने की (?:गंध|बदबू)|धुआ[ँं]?|चिंगारी|jalne ki (?:smell|badbu)",
    re.I,
)
VAGUE = re.compile(
    r"maybe|perhaps|around|sometime|after lunch|लगभग|शायद|shayad|(?:^|\s)or\s", re.I
)
RANGE = re.compile(
    r"(?<![\d:])(\d{1,2})(?::00)?\s*(am|pm)?\s*"
    r"(?:to|and|से|se|[-–])\s*(\d{1,2})(?::00)?\s*(am|pm)?(?![\d:])"
)
OTHER_DATE = re.compile(
    r"day after tomorrow|\btoday\b|परसों|\bparso\b|"
    r"\b(?:next )?(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|"
    r"\b\d{4}-\d\d-\d\d\b",
    re.I,
)


def hazard(reply: str) -> str | None:
    matches = list(DANGER.finditer(reply))
    if not matches:
        return None
    for match in matches:
        before = reply[: match.start()].lower()
        after = reply[match.end() :].lower()
        if (
            not re.search(
                r"\b(?:no|not|never|without|maybe|possible|possibly|unsure)\b[^.,!?]{0,30}$",
                before,
            )
            and not re.match(r".{0,16}(?:नहीं|nahi|not present)", after)
            and "?" not in reply
        ):
            return "urgent"
    return "uncertain"


def slot_for(raw: str) -> int | None:
    text = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in raw.lower())
    for word, digit in {"नौ": "9", "ग्यारह": "11", "दो": "2", "चार": "4", "छह": "6"}.items():
        text = text.replace(word, digit)
    matches = RANGE.findall(text)
    if len(matches) != 1 or VAGUE.search(text):
        return None
    a, am, b, bm = matches[0]
    start, end = int(a), int(b)
    if (am and start > 12) or (bm and end > 12):
        return None
    if am == "pm" or (not am and bm == "pm" and start < end):
        start += 12 if start < 12 else 0
    if bm == "pm" or (not bm and am == "pm"):
        end += 12 if end < 12 else 0
    if not am and not bm and start in (2, 4) and not re.search("morning|सुबह|subah", text):
        start += 12
        end += 12
    if re.search("morning|सुबह|subah", text) and start >= 12:
        return None
    if re.search("night|रात|raat", text):
        return None
    if re.search("evening|शाम|shaam", text) and start < 16:
        return None
    if start in SLOTS and end == start + 2:
        return start
    return None


def route(
    state: DetailResult, status: str, destination: str, reason: str, prompt: str | None = None
):
    state.status = status
    state.next_route = destination
    state.reason = reason
    state.prompt = prompt
    state.human_handoff = destination == "human_handoff"
    state.requires_clarification = status == "clarify"
    return DetailResult.model_validate(state.model_dump())


def follow_up(state: DetailResult, issue: str | None, language: str):
    hindi = language == "hi"
    if state.turn >= MAX_TURNS:
        return route(state, "review", "human_handoff", "Conversation limit reached")
    if issue:
        if state.clarifications:
            return route(state, "review", "human_handoff", "Unresolved: " + issue)
        state.clarifications = 1
    if issue and issue != "missing":
        prompts = {
            "availability": (
                "Would you like to cancel or reschedule?",
                "क्या आप बुकिंग रद्द करना चाहते हैं या समय बदलना चाहते हैं?",
            ),
            "time": ("Which exact window works for you? ", "कौन सा समय ठीक रहेगा? "),
            "conflict": (
                "Please clarify which details are correct.",
                "कृपया सही जानकारी स्पष्ट करें।",
            ),
        }
        prompt = prompts[issue][hindi] + (WINDOWS if issue == "time" else "")
        return route(state, "clarify", "detail_agent", issue, prompt)
    names = {
        "problem": ("appliance problem", "उपकरण की समस्या"),
        "landmark": ("nearby landmark", "नज़दीकी पहचान"),
        "preferred_slot": ("preferred window", "पसंदीदा समय"),
    }
    prompt = ("कृपया बताएं: " if hindi else "Please provide: ") + ", ".join(
        names[field][hindi] for field in state.missing_fields
    )
    if "preferred_slot" in state.missing_fields:
        prompt += " (" + WINDOWS + ")"
    return route(
        state, "clarify" if issue else "collecting", "detail_agent", "Missing details", prompt
    )


def merge(state: DetailResult, reply: str, obs: Extraction) -> DetailResult:
    previous_missing = state.missing_fields
    previous_intent = state.effective_intent
    language = obs.language
    if re.search("[अ-ह]", reply) and not re.search("[a-zA-Z]", reply):
        language = "hi"
    if obs.urgency != "normal":
        state.observed = obs
        state.urgency = obs.urgency
        return route(state, "review", "human_handoff", "Potential safety issue")
    facts = state.collected
    conflict = False
    for field in (
        "appliance",
        "problem",
        "landmark",
        "preferred_time_text",
        "requested_date",
        "customer_question",
        "evidence",
    ):
        value = getattr(obs, field)
        if value and value.casefold() not in reply.casefold():
            raise ValueError("Ungrounded extraction")
    state.observed = obs
    state.urgency = obs.urgency
    if obs.intent == "opt_out":
        return route(state, "review", "human_handoff", "Possible stop request needs review")
    for field in ("appliance", "problem", "landmark"):
        value = getattr(obs, field)
        old = getattr(facts, field)
        if value and old and value.casefold() != old.casefold() and not obs.correction:
            conflict = True
            setattr(facts, field, None)
        elif value:
            setattr(facts, field, value)
    raw = obs.preferred_time_text
    if raw:
        selected = slot_for(raw)
        if (
            obs.ambiguous
            or VAGUE.search(reply)
            or len(RANGE.findall(reply.lower())) > 1
            or (
                facts.preferred_slot and selected != facts.preferred_slot and not obs.correction
            )
        ):
            selected = None
        facts.preferred_time_text = raw
        facts.preferred_slot = selected
    date_match = OTHER_DATE.search(reply)
    requested = date_match.group() if date_match else obs.requested_date
    if requested:
        facts.requested_date = requested
    if obs.intent in {"cancel", "reschedule", "unavailable", "confirm"}:
        state.effective_intent = obs.intent
    state.missing_fields = [
        f for f in ("problem", "landmark", "preferred_slot") if not getattr(facts, f)
    ]
    state.customer_question = obs.customer_question or (
        reply if obs.intent == "question" or "?" in reply else None
    )
    if obs.ambiguous and obs.intent in {"cancel", "reschedule", "confirm"}:
        state.effective_intent = previous_intent
        return follow_up(state, "conflict", language)
    if state.effective_intent == "cancel":
        return route(state, "ready", "decision_agent", "Cancellation requested")
    if state.customer_question:
        return route(state, "question", "rag", "Question needs grounded retrieval")
    if state.effective_intent == "unavailable":
        return follow_up(state, "availability", language)
    if requested and requested.casefold() not in {
        "tomorrow",
        "कल",
        "kal",
        str(state.business_date),
    }:
        return route(state, "review", "human_handoff", "Date outside supported visit day")
    if conflict:
        return follow_up(state, "conflict", language)
    if facts.preferred_time_text and not facts.preferred_slot:
        return follow_up(state, "time", language)
    if obs.ambiguous or obs.intent == "unclear" or language == "unknown":
        return follow_up(state, "conflict", language)
    if state.missing_fields:
        if (
            state.turn > 1
            and state.missing_fields == previous_missing
            and previous_intent == state.effective_intent
            and not obs.correction
            and state.reason == "Missing details"
        ):
            return follow_up(state, "missing", language)
        return follow_up(state, None, language)
    return route(state, "ready", "decision_agent", "Details collected, capacity unchecked")

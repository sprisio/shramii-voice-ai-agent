"""Explicit offline examples. No language model or general extraction capability."""

from app.schemas.detail import DetailResult, Extraction

EN = "My washing machine is leaking water. My house is near City Mall. Come between 2 and 4 PM."
HI = "मेरा फ्रिज ठंडा नहीं कर रहा है। मेरा घर शिव मंदिर के पास है। सुबह 9 से 11 बजे आ जाना।"
MIX = (
    "Meri washing machine se paani leak ho raha hai, ghar SBI bank ke paas hai, "
    "kal 2 se 4 baje aa jana."
)
VAGUE = "Come sometime after lunch, maybe."
AWAY = "Actually, I will not be home."
EXAMPLES = {
    "My AC is not cooling. How much does servicing cost?": dict(
        intent="question",
        appliance="AC",
        problem="not cooling",
        customer_question="How much does servicing cost?",
    ),
    "How much will the repair cost?": dict(
        intent="question", customer_question="How much will the repair cost?"
    ),
    EN: dict(
        appliance="washing machine",
        problem="leaking water",
        landmark="City Mall",
        preferred_time_text="between 2 and 4 PM",
    ),
    HI: dict(
        language="hi",
        appliance="फ्रिज",
        problem="ठंडा नहीं कर रहा है",
        landmark="शिव मंदिर",
        preferred_time_text="सुबह 9 से 11 बजे",
    ),
    MIX: dict(
        language="mixed",
        appliance="washing machine",
        problem="paani leak ho raha hai",
        landmark="SBI bank",
        preferred_time_text="2 se 4 baje",
        requested_date="kal",
    ),
    VAGUE: dict(preferred_time_text="sometime after lunch, maybe", ambiguous=True),
    AWAY: dict(intent="unavailable", correction=True),
    "My AC is not cooling.": dict(appliance="AC", problem="not cooling"),
    "I live near SBI Bank.": dict(landmark="SBI Bank"),
    "Actually not SBI Bank, it is near City Mall.": dict(landmark="City Mall", correction=True),
    "Come between 2 and 4 PM.": dict(preferred_time_text="between 2 and 4 PM"),
    "Actually cancel tomorrow's appointment.": dict(intent="cancel", requested_date="tomorrow"),
    "I need to change the appointment.": dict(intent="reschedule"),
    "I cannot be there tomorrow.": dict(intent="unavailable"),
    "कल मैं घर पर नहीं रहूंगा।": dict(intent="unavailable", language="hi"),
    "Kal main ghar par nahi rahunga.": dict(intent="unavailable", language="mixed"),
    "My AC is not cooling. How much will it cost?": dict(
        intent="question", problem="not cooling", customer_question="How much will it cost?"
    ),
}


class FixtureProvider:
    name = "offline_fixture"
    model = None

    def extract(self, reply: str, state: DetailResult):
        values = {"intent": "provide_details", "language": "en", "urgency": "normal"}
        values.update(EXAMPLES.get(reply, {"intent": "unclear"}))
        return Extraction(**values), {}

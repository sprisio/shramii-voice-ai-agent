# Bilingual extraction samples

[Ten fictional records](../data/fine_tuning/repair_extraction.jsonl) · [Extraction contract](../app/schemas/detail.py) · [Validator](../scripts/validate_training_data.py) · [Tests](../tests/unit/test_training_data.py)

These are supervised chat examples for labeling the latest customer reply. No training was requested or performed. There is no measured accuracy gain. A provider may require different roles, message formatting or training metadata.

Each UTF-8 line is an independent object with a messages list. The system message states the extraction task, the user supplies a reply and the assistant content is a **string** containing a JSON object. Parse the line first, then parse the assistant string. Row 7 includes a preceding confirmation and a separately marked latest reply. Only the latest reply supplies new facts.

| Row | Language | Scenario | Key target |
|---|---|---|---|
| 1 | English | AC blowing warm air beside Lotus Arch | 9 to 11 AM |
| 2 | Hindi | Refrigerator not cooling near नीलकमल पुस्तकालय | सुबह नौ से ग्यारह बजे |
| 3 | English | Washing machine leaks during rinse | Between 2 and 4 PM |
| 4 | Hindi | Explicit request to change the appointment | reschedule, कल, शाम चार से छह बजे |
| 5 | English | Microwave does not heat food | landmark null |
| 6 | Hindi | Tentative after-lunch visit | ambiguous true, no precise time |
| 7 | English | Previously confirmed, now away | unavailable, correction true |
| 8 | Hindi | Washing machine burning smell | urgent, जलने की गंध |
| 9 | English | Refrigerator noise and repair-cost question | question, verbatim question, no price |
| 10 | Hindi | Microwave turntable stopped near पलाश उद्यान | दो से चार बजे |

## Labels

All 12 fields come from Extraction. intent, language and urgency are enums. appliance, problem, landmark, preferred_time_text, requested_date, customer_question and evidence are verbatim spans or null. correction marks a revision and ambiguous marks uncertainty. Example 6 keeps the customer's hedge. The deterministic slot parser verifies exact windows separately. No target includes a technician, booking decision, model metadata or explanation. Urgent wording triggers a label, while the application enforces the safety hold.

## Read-only validation

```powershell
& .\.venv\Scripts\python.exe -m scripts.validate_training_data
& .\.venv\Scripts\python.exe -m pytest -q tests/unit/test_training_data.py
```

The validator checks ten ordered examples, independent JSON parsing, unique keys, roles, strict Pydantic types, duplicate replies, five English and five Devanagari Hindi inputs, quoted spans, supported windows and scenario-specific semantics. It rejects common contact and credential patterns. Pattern screening supplements manual review and cannot certify anonymity. The scenario checks are specific to this small ordered set. No invalid line is rewritten.

## What would scale

Prompt engineering changes instructions at inference time. Retrieval-augmented generation retrieves evidence such as the service tariff before answering. Supervised fine-tuning adjusts model weights using labeled input and output pairs. This dataset illustrates the third process only.

Ten samples cannot measure robustness to dialects, spelling, code-switching, unusual faults or adversarial replies. A larger project would obtain consent, minimize collection, replace personal details consistently in inputs and labels, use bilingual reviewers and adjudicate disagreements. Split by customer and conversation before creating paraphrases to prevent leakage. Compare against a prompt-only baseline using held-out span accuracy, intent and urgency recall, false time inference, abstention and schema validity by language. Keep all scheduling and contact decisions under deterministic controls.

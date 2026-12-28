"""Local vector layout. See docs/diagrams/README.md for optional Windows tooling."""

import os
import sys
import xml.etree.ElementTree as ET
from math import hypot
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".cache/diagram-tools"))
import pymupdf as pdf  # noqa: E402

DEST = ROOT / "docs/diagrams"
PREVIEW = ROOT / ".cache/diagram-previews"
W, H = 297 * 72 / 25.4, 210 * 72 / 25.4
NAVY = "101828"
INK = "344054"
GRAY = "475467"
RULE = "D0D5DD"
FAINT = "F6F8FC"
WHITE = "FFFFFF"
BLUE = "3445BB"
INDIGO = "4F46E5"
LILAC = "EEF2FF"
TEAL = "0F766E"
MINT = "EAF9F6"
AMBER = "984908"
CREAM = "FFF6E2"
RED = "B42318"
ROSE = "FEF0EE"
FONT = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
FONTS = {
    k: pdf.Font(fontfile=str(FONT / (v + ".ttf")))
    for k, v in dict(body="segoeui", bold="segoeuib", semi="seguisb", mono="consola").items()
}


def rgb(color):
    return tuple(b / 255 for b in bytes.fromhex(color)) if color else None


class Sheet:
    def __init__(self, name, title, scope, subtitle):
        self.name = name
        self.doc = pdf.open()
        self.doc.set_metadata({"title": title, "author": "Shramii AI"})
        self.page = self.doc.new_page(width=W, height=H)
        self.lines = []
        for k, font in FONTS.items():
            self.page.insert_font(fontname=k, fontbuffer=font.buffer)
        self.rect(27, 18, 17, 17, INDIGO, r=4)
        for j, height in enumerate([5, 10, 7]):
            self.rect(31 + j * 3.5, 26.5 - height / 2, 2, height, WHITE, r=0.95)
        self.txt(51, 31, "Shramii AI", 12, NAVY, "bold")
        self.txt(123, 30, "/    REPAIR VISIT OPERATIONS", 8.5, GRAY, "semi")
        self.txt(815, 30, scope, 9, BLUE, "bold", align="right")
        self.txt(27, 60, title, 21, NAVY, "bold")
        self.txt(28, 78, subtitle, 10, GRAY, limit=786)
        self.line([(27, 89), (815, 89)], RULE, 0.8)
        self.line([(27, 552), (815, 552)], RULE, 0.8)

    def rect(self, x, y, w, h, fill, stroke=None, r=0):
        self.page.draw_rect(
            (x, y, x + w, y + h),
            color=rgb(stroke),
            fill=rgb(fill),
            width=0.7,
            radius=r / min(w, h) if r else None,
        )

    def txt(self, x, y, s, size=10, color=INK, font="body", limit=None, align="left"):
        length = FONTS[font].text_length(s, fontsize=size)
        if limit and length > limit + 0.1:
            raise ValueError((s, round(length, 1), limit))
        x -= length * {"left": 0, "center": 0.5, "right": 1}[align]
        assert x >= 13 and x + length < W - 13 and 12 < y < H - 12, s
        self.page.insert_text((x, y), s, fontname=font, fontsize=size, color=rgb(color))
        self.lines.append(s)

    def line(self, pts, c=GRAY, width=1, dash=False):
        self.page.draw_polyline(
            pts, color=rgb(c), width=width, dashes="[3 2.5] 0" if dash else None, lineJoin=1
        )

    def arrow(self, pts, c=INDIGO, dash=False):
        self.line(pts, c, 1.15, dash)
        (a, b), (x, y) = pts[-2:]
        norm = hypot(x - a, y - b)
        u, v = (x - a) / norm, (y - b) / norm
        self.page.draw_polyline(
            [
                (x, y),
                (x - 5 * u + 2.7 * v, y - 5 * v - 2.7 * u),
                (x - 5 * u - 2.7 * v, y - 5 * v + 2.7 * u),
            ],
            fill=rgb(c),
            color=None,
            closePath=True,
        )

    def card(self, x, y, w, h, title, lines, tone=BLUE, fill=LILAC, step=13, fs=9.6):
        self.rect(x, y, w, h, fill, r=7)
        self.txt(x + 10, y + 17, title, 11, tone, "bold", limit=w - 19)
        for i, s in enumerate(lines):
            self.txt(x + 10, y + 32 + i * step, s, fs, limit=w - 18)
        assert 32 + (len(lines) - 1) * step <= h - 7, title

    def note(self, x, y, text, color=GRAY):
        self.txt(x, y, text, 8.5, color, "semi", align="center")

    def legend(self, solid, dashed, right):
        self.arrow([(28, 571), (52, 571)])
        self.txt(60, 574, solid, 9, GRAY, "semi")
        self.arrow([(198, 571), (222, 571)], TEAL, True)
        self.txt(230, 574, dashed, 9, GRAY, "semi")
        self.txt(814, 574, right, 9, NAVY, "semi", align="right")

    def export(self):
        path = DEST / self.name
        self.doc.subset_fonts()
        self.doc.save(str(path) + ".pdf", garbage=4, deflate=True)
        self.doc.close()
        with pdf.open(str(path) + ".pdf") as doc:
            assert len(doc) == 1
            page = doc[0]
            assert abs(page.rect.width - W) < 0.01 and abs(page.rect.height - H) < 0.01
            assert all(doc.extract_font(f[0])[3] for f in page.get_fonts())
            text = " ".join(page.get_text().replace("\u2010", "-").split())
            for line in self.lines:
                assert " ".join(line.split()) in text, line
            for word in page.get_text("words"):
                assert page.rect.contains(pdf.Rect(word[:4]))
            svg = page.get_svg_image(text_as_path=True)
            assert ET.fromstring(svg).tag.endswith("svg")
            path.with_suffix(".svg").write_text(svg, encoding="utf8")
            pix = page.get_pixmap(dpi=300)
            pix.save(str(path) + ".png")
            assert pix.width >= 3500 and pix.height >= 2480
            page.get_pixmap(dpi=116).save(str(PREVIEW / (self.name + ".png")))
            print(
                self.name, "1 page", page.rect, len(self.lines), "labels", pix.width, pix.height
            )


def workflow():
    s = Sheet(
        "AGENT_FLOW",
        "Repair visit coordination",
        "01    /    IMPLEMENTED WORKFLOW",
        "Streamlit starts a FastAPI workflow for one visit. "
        "LangGraph follows the customer’s replies and pauses when input is missing.",
    )
    a, b, c = 28, 222, 416
    w = 172
    s.card(
        a,
        103,
        w,
        70,
        "01   Load visit",
        ["Match customer and visit IDs.", "Check tomorrow’s date and", "booking eligibility."],
        NAVY,
        FAINT,
    )
    s.card(
        b,
        103,
        w,
        70,
        "02   Calling Agent",
        [
            "Text keypad simulation only.",
            "Check opt-out before contact.",
            "Log each attempt and reply.",
        ],
    )
    s.card(
        c,
        103,
        w,
        70,
        "03   Customer input",
        [
            "1  Confirm    /    3  Reschedule",
            "Collect the next reply or wait",
            "for input on this same run.",
        ],
        NAVY,
        FAINT,
    )
    s.arrow([(200, 137), (222, 137)])
    s.arrow([(394, 127), (416, 127)])
    s.arrow([(416, 151), (394, 151)], TEAL, True)
    s.card(
        c,
        218,
        w,
        85,
        "04   Detail Agent",
        [
            "English or Hindi via LangChain",
            "and Gemini, or offline fixtures.",
            "Validate with Pydantic. Track",
            "fault, landmark, time and intent.",
        ],
    )
    s.card(
        b,
        218,
        w,
        85,
        "05   RAG lookup",
        [
            "On a question, search the local",
            "FAQ and prices with FAISS.",
            "Answer from evidence or flag",
            "an unsupported request.",
        ],
        TEAL,
        MINT,
    )
    s.card(
        a,
        218,
        w,
        85,
        "06   Decision Agent",
        [
            "Check consent, version and",
            "capacity. Confirm, cancel, move",
            "or hold in a SQL transaction.",
            "Record a one-line reason.",
        ],
    )
    s.arrow([(251, 173), (251, 193), (106, 193), (106, 218)])
    s.note(167, 188, "2 Cancel, opt-out or retries spent", BLUE)
    s.arrow([(488, 173), (488, 218)])
    s.arrow([(563, 218), (563, 173)], TEAL, True)
    s.note(527, 199, "Clarify", TEAL)
    s.arrow([(338, 218), (338, 193), (448, 193), (448, 173)], TEAL, True)
    s.note(388, 188, "Answer + more input", TEAL)
    s.arrow([(416, 260), (394, 260)])
    s.arrow([(222, 260), (200, 260)])
    s.arrow([(501, 303), (501, 318), (177, 318), (177, 303)])
    s.note(358, 331, "Details ready, changed intent, safety risk or unresolved ambiguity", BLUE)
    s.card(
        a,
        357,
        w,
        69,
        "07   Human review",
        [
            "Unclear or unsupported cases",
            "pause for an operator. Urgent",
            "hazards block dispatch.",
        ],
        AMBER,
        CREAM,
    )
    s.card(
        b,
        357,
        w,
        69,
        "08   Alternative approval",
        [
            "Full slot? Keep the booking.",
            "Only an explicit customer yes",
            "can authorize an offered time.",
        ],
        AMBER,
        CREAM,
    )
    s.card(
        c,
        357,
        w,
        69,
        "09   Apply resolution",
        [
            "Check case, token and capacity.",
            "Stale offer or silence returns",
            "to human review at step 07.",
        ],
        NAVY,
        FAINT,
    )
    s.arrow([(105, 303), (105, 357)], AMBER)
    s.note(66, 340, "Review", AMBER)
    s.arrow([(144, 303), (144, 342), (304, 342), (304, 357)], AMBER)
    s.note(193, 338, "Slot full", AMBER)
    s.arrow([(394, 391), (416, 391)], TEAL, True)
    s.arrow([(108, 426), (108, 443), (462, 443), (462, 426)], TEAL, True)
    s.note(280, 439, "Operator resolves a non-urgent case", TEAL)
    s.arrow([(50, 303), (50, 315), (18, 315), (18, 490), (28, 490)])
    s.arrow([(542, 426), (542, 454), (249, 454), (249, 466)])
    s.note(509, 450, "Resolved", BLUE)
    s.card(
        28,
        466,
        252,
        70,
        "10   Finalize this run",
        [
            "Direct decision or completed resolution.",
            "A closed case does not by itself make",
            "a reserved visit ready for dispatch.",
        ],
        NAVY,
        FAINT,
    )
    s.card(
        300,
        466,
        288,
        70,
        "11   Separate batch reconciliation",
        [
            "After the batch, fill released slots in queue order.",
            "Require eligibility and an approved time window.",
            "GET /schedule shows assignments and holds.",
        ],
        TEAL,
        MINT,
    )
    s.arrow([(280, 499), (300, 499)], TEAL, True)
    s.rect(605, 103, 210, 433, FAINT, r=8)
    s.txt(619, 124, "WORKFLOW SAFEGUARDS", 9, BLUE, "bold")
    for y, title, lines, col in [
        (
            148,
            "Simulated IVR retry",
            [
                "Wrong key or no answer? Retry",
                "once at most, then flag follow-up.",
                "Opt-out stops calls, not bookings.",
            ],
            NAVY,
        ),
        (
            227,
            "PostgreSQL",
            [
                "Unique active slots prevent double",
                "booking. Interrupt and resume",
                "a thread via saved checkpoints.",
            ],
            TEAL,
        ),
        (
            306,
            "MongoDB",
            [
                "Store transcripts, extracted fields,",
                "retrievals, decisions and human",
                "cases under stable identifiers.",
            ],
            TEAL,
        ),
        (
            385,
            "LangSmith",
            [
                "Optional private traces capture",
                "stage timing, model usage and",
                "sanitized errors.",
            ],
            BLUE,
        ),
        (
            464,
            "Failure and recovery",
            [
                "Reject invalid or expired state.",
                "Resume recoverable steps using",
                "checkpoints and SQL receipts.",
            ],
            RED,
        ),
    ]:
        s.txt(619, y, title, 11, col, "bold")
        for j, label in enumerate(lines):
            s.txt(619, y + 16 + 13 * j, label, 9.7, limit=182)
        if y < 460:
            s.line([(619, y + 59), (801, y + 59)], RULE, 0.6)
    s.legend(
        "Conditional route",
        "Return, resume or later batch",
        "Amber steps pause for a person. Only applicable branches run.",
    )
    s.export()


def integration():
    s = Sheet(
        "INTEGRATION_DESIGN",
        "Integration with an existing booking platform",
        "02    /    PROPOSED INTEGRATION",
        "Shramii coordinates the visit. The booking platform owns availability and "
        "must accept a change before Shramii reports it as confirmed.",
    )
    for x, w, tag, title, fg, bg, lines in [
        (
            28,
            214,
            "IMPLEMENTED   /   LOCAL",
            "Shramii AI",
            BLUE,
            LILAC,
            [
                "FastAPI and LangGraph run Calling,",
                "Detail and Decision Agents with text",
                "keypad simulation, local FAISS retrieval,",
                "scheduling and human review.",
            ],
        ),
        (
            307,
            225,
            "PROPOSED   /   ADAPTER",
            "Booking adapter",
            TEAL,
            MINT,
            [
                "Authenticate services over HTTPS.",
                "Map IDs, check versions and queue events.",
                "A separate telephony adapter would",
                "replace text input after consent checks.",
            ],
        ),
        (
            597,
            218,
            "EXTERNAL   /   AUTHORITATIVE",
            "Booking platform",
            NAVY,
            FAINT,
            [
                "Own customer records, contact choices,",
                "technicians, bookings and open slots.",
                "Recheck capacity and booking version",
                "atomically before accepting a change.",
            ],
        ),
    ]:
        s.rect(x, 100, w, 101, bg, r=7)
        s.txt(x + 11, 115, tag, 8.2, fg, "bold")
        s.txt(x + 11, 134, title, 13, fg, "bold")
        for i, line in enumerate(lines):
            s.txt(x + 11, 149 + i * 13, line, 9.6, limit=w - 19)
    for x in [242, 532]:
        s.arrow([(x + 65, 129), (x, 129)])
        s.arrow([(x, 151), (x + 65, 151)])
        s.arrow([(x + 65, 180), (x, 180)], TEAL, True)
    s.note(274, 124, "Start", BLUE)
    s.note(274, 146, "Result", BLUE)
    s.note(274, 175, "Updates", TEAL)
    s.note(564, 124, "Reply", BLUE)
    s.note(564, 146, "Request", BLUE)
    s.note(564, 175, "Events", TEAL)
    s.arrow([(532, 192), (597, 192)], TEAL, True)

    def title(x, y, n, label, tone=BLUE):
        s.txt(x, y, n, 10, tone, "bold")
        s.txt(x + 20, y, label, 12.5, NAVY, "bold")

    title(28, 224, "01", "API contracts")
    title(438, 224, "02", "Webhooks and delivery", TEAL)
    s.line([(421, 215), (421, 354)], RULE, 0.7)
    s.txt(28, 241, "EXISTING   /   CLIENT TO FASTAPI", 8.4, BLUE, "bold")
    s.txt(28, 304, "PROPOSED   /   ADAPTER TO PLATFORM", 8.4, TEAL, "bold")
    for y, path, meaning in [
        (255, "POST /workflows", "Start or replay one visit."),
        (268, "POST /workflows/{run_id}/input", "Resume a reply or approval."),
        (281, "POST /workflows/{run_id}/resolve", "Operator records a review."),
        (318, "GET /bookings/{id}", "Read booking and version."),
        (331, "GET /availability", "Refresh candidate slots."),
        (344, "POST /changes", "Submit a versioned change."),
        (357, "GET /operations/{id}", "Check the authoritative result."),
    ]:
        s.txt(28, y, path, 9.45, NAVY, "mono", limit=197)
        s.txt(231, y, meaning, 9.6, limit=180)
    s.txt(438, 241, "PROPOSED   /   SIGNED HTTPS EVENTS", 8.4, TEAL, "bold")
    for y, who, events in [
        (256, "Platform sends", "booking.updated, booking.cancelled"),
        (271, "Adapter sends", "visit.confirmed, review.created, contact.opted_out"),
    ]:
        s.txt(438, y, who, 9.5, NAVY, "semi")
        s.txt(523, y, events, 9.35, INK, "mono", limit=292)
    s.rect(438, 281, 377, 76, FAINT, r=6)
    for i, line in enumerate(
        [
            "Send event ID, booking ID, run ID, timestamp and schema version.",
            "Verify the signature and timestamp. Reject replays by event ID.",
            "Acknowledge with 2xx after durable receipt. Process asynchronously.",
            "Use the operation ID as the idempotency key for booking writes.",
            "A delivery receipt alone does not confirm the appointment.",
        ]
    ):
        s.txt(448, 296 + 13 * i, line, 9.45, limit=358)

    s.line([(27, 369), (815, 369)], RULE, 0.75)
    title(28, 389, "03", "Data ownership", TEAL)
    title(352, 389, "04", "Failure and recovery", RED)
    s.line([(337, 382), (337, 538)], RULE, 0.7)
    for y, heading, color, lines in [
        (
            407,
            "PostgreSQL   /   implemented",
            TEAL,
            [
                "visits, assignments, schedule_slots, waiting_list,",
                "call_responses and operation_receipts protect local",
                "writes. Checkpoints persist in workflow_checkpoints.",
            ],
        ),
        (
            464,
            "MongoDB   /   implemented",
            TEAL,
            [
                "call_transcripts, extracted_details, decision_logs,",
                "handoff_events and retrieval_events retain context.",
            ],
        ),
        (
            507,
            "Adapter tables   /   proposed",
            BLUE,
            [
                "booking_map links external booking, visit and run IDs.",
                "event_inbox and event_outbox record durable delivery.",
            ],
        ),
    ]:
        s.txt(28, y, heading, 10, color, "bold")
        for j, label in enumerate(lines):
            s.txt(28, y + 13 + 12 * j, label, 9.5, limit=303)
    for i, (kind, issue, action) in enumerate(
        [
            ("Local", "Wrong key or silence", "Retry once at most, then hold for follow-up."),
            ("Local", "Gemini unavailable", "Bound transient retries, then route to review."),
            ("Local", "Unknown price", "Abstain and create a human case."),
            ("Local", "Appliance hazard", "Flag urgent review and block dispatch."),
            ("Local", "SQL write fails", "Roll back the transaction. Keep the prior booking."),
            ("Local", "MongoDB write fails", "Repair from the receipt without rebooking."),
            ("Local", "Restart", "Resume the saved LangGraph checkpoint."),
            (
                "New",
                "Duplicate message",
                "Reuse the operation result or deduplicate event IDs.",
            ),
            ("New", "Platform timeout", "Pending. Check status. Limit retries with backoff."),
            (
                "New",
                "Stale slot or version",
                "Keep the original. Refresh slots and ask for approval.",
            ),
            ("New", "Retries exhausted", "Dead-letter the event for manual reconciliation."),
        ]
    ):
        y = 395 + i * 13.5
        if i % 2 == 0:
            s.rect(351, y, 464, 13.5, FAINT)
        s.txt(356, y + 10, kind, 8.4, BLUE if kind == "Local" else TEAL, "bold")
        s.txt(392, y + 10, issue, 9.1, NAVY, "semi", limit=113)
        s.txt(506, y + 10, action, 9.1, limit=306)
    s.legend(
        "Synchronous API",
        "Asynchronous event",
        "LangSmith traces are optional and private. All platform links are proposed.",
    )
    s.export()


if __name__ == "__main__":
    DEST.mkdir(exist_ok=True)
    PREVIEW.mkdir(exist_ok=True)
    workflow()
    integration()

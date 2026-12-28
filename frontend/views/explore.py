from uuid import UUID

import streamlit as st

from frontend.components import S, e, head, label, panel, pill, table

QUESTIONS = [
    "How much does AC servicing cost?",
    "What is the refrigerator inspection fee?",
    "AC servicing ka charge kya hai?",
    "वॉशिंग मशीन की जाँच का कितना शुल्क है?",
    "How much will the repair cost?",
    "Can I reschedule my appointment?",
]


def knowledge(api, data):
    with panel("search"):
        head(
            "Ask the knowledge base",
            "Check a customer question against the indexed service policies.",
        )
        q = st.selectbox("Example question", QUESTIONS)
        with st.form("ask"):
            question = st.text_input("Customer question", q, key=q, max_chars=800)
            if st.form_submit_button("Find answer", type="primary", icon=":material/search:"):
                if question.strip():
                    S.answer = api.request("/knowledge/ask", {"question": question})
                else:
                    st.warning("Enter a question.")
    if a := S.get("answer"):
        with panel("answer"):
            st.html(
                pill("Supported", "green") if a["supported"] else pill("Unsupported", "amber")
            )
            head(a["question"])
            st.write(a["answer"])
            if a["human_review"]:
                st.warning("Human review recommended.")
            st.caption(
                f"{a['provider']} · {a['status']} · {label(a['reason'])} · References: "
                + (", ".join(a["sources"]) or "None")
            )
            with st.expander("Retrieval evidence", expanded=True):
                st.caption(
                    "Similarity measures how closely the text matches. It is not a "
                    "confidence probability."
                )
                table(
                    ["Document", "Similarity", "Cited"],
                    [
                        (
                            x["id"],
                            round(x["score"], 4),
                            "Yes" if x["id"] in a["sources"] else "No",
                        )
                        for x in a["hits"]
                    ],
                )


def traces(api, data):
    with panel("lookup"):
        if st.button("Use last workflow", disabled=not S.get("last")):
            S.query = S.last
            S.trace_id = S.last
        with st.form("lookup_run"):
            S.setdefault("query", S.get("trace_id", ""))
            run = st.text_input("Workflow run ID", key="query")
            if st.form_submit_button("Inspect execution", type="primary"):
                try:
                    S.trace_id = str(UUID(run.strip()))
                except ValueError:
                    st.warning("Enter a valid workflow UUID.")
                    return
    if not S.get("trace_id"):
        st.info("Run a simulated call or enter a saved workflow ID from this cohort.")
        return
    t = api.operator("/trace/" + S.trace_id)
    with panel("timeline"):
        head("Local execution history", t["run"])
        st.html(
            pill(label(t["status"]))
            + " "
            + e(t["reason"] or t["decision"] or "No decision recorded")
        )
        st.caption(" → ".join(map(label, t["history"])))
        if t["case_id"]:
            st.write("Review · " + t["case_id"])
        if t["sources"]:
            st.write("Evidence · " + ", ".join(t["sources"]))
        if t["error"]:
            st.error(t["error"])
        if not t["executions"]:
            st.info("Stage timings unavailable.")
        for i, x in enumerate(t["executions"], 1):
            head(f"Execution {i} · {x['provider']}", x["model"] or "No model recorded")
            for event in x["events"]:
                usage = event.get("usage_metadata") or {}
                tokens = (
                    f"{usage.get('input_tokens')} in · {usage.get('output_tokens')} out"
                    if usage
                    else ""
                )
                st.html(f"""<div class="row flex"><span>{e(label(event["name"]))}</span>
                <span class="muted">{e(tokens)} &nbsp; {e(event["ms"])} ms &nbsp;
                {pill(event["status"], "red" if event["error"] else "gray")}</span></div>""")
            st.caption(
                "LangSmith submission recorded · Hosted URL unavailable"
                if x["submitted_run"]
                else "Local execution · No hosted submission recorded"
            )
        with st.expander("Trace JSON"):
            st.json(t)

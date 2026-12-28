from uuid import uuid4

import streamlit as st

from frontend.components import S, describe, details, head, identity, outcome, panel, pick, slot

LEAK = "It leaks near City Mall. Come 09:00-11:00"
AWAY = "Actually, I will not be home."
VAGUE = "Come sometime after lunch, maybe."
SMELL = "There is a burning smell from the appliance."
STOP = "Do not call me again."
PRICE = "How much will the repair cost?"
EXAMPLES = [
    LEAK,
    "My AC is not cooling.",
    "I live near SBI Bank.",
    "Actually not SBI Bank, it is near City Mall.",
    "Come between 2 and 4 PM.",
    VAGUE,
    AWAY,
    "मेरा फ्रिज ठंडा नहीं कर रहा है। मेरा घर शिव मंदिर के पास है। सुबह 9 से 11 बजे आ जाना।",
    "Meri washing machine se paani leak ho raha hai, ghar SBI bank ke paas hai, kal "
    "2 se 4 baje aa jana.",
    "My AC is not cooling. How much does servicing cost?",
    PRICE,
    SMELL,
    STOP,
]
SCENARIOS = {
    "M1 · Invalid keypad": ("V003", ["7", "7"], []),
    "M2 · No answer": ("V004", [None, None], []),
    "M3 · Confirmation changed": ("V005", ["1"], [AWAY, AWAY]),
    "M4 · Ambiguous time": ("V006", ["1"], [VAGUE, VAGUE]),
    "M5 · Full window": ("V007", ["3"], [LEAK]),
    "M6 · Burning smell": ("V008", ["1"], [SMELL]),
    "M7 · Unknown repair price": ("V009", ["1"], ["My AC is not cooling.", PRICE]),
    "M8 · Do not call": ("V010", ["1"], [STOP]),
}


def changed():
    for key in ["reconciled", "reconcile_id"]:
        S.pop(key, None)


def resume(api, w, **values):
    api.request("/workflows/" + w["run"] + "/input", {"token": w["pending"]["token"], **values})
    changed()
    st.rerun()


def interact(api, w, fixture):
    p = w["pending"]
    if not p:
        return
    k = p["kind"]
    token = p["token"]
    if p.get("prompt"):
        st.info(p["prompt"])
    if k == "ivr":
        buttons = {
            "1 · Confirm": "1",
            "2 · Cancel": "2",
            "3 · Reschedule": "3",
            "Invalid key · 7": "7",
            "No answer": None,
            "Opt out": STOP,
        }
        cols = st.columns(3)
        for i, (name, value) in enumerate(buttons.items()):
            if cols[i % 3].button(
                name,
                key=token + name,
                width="stretch",
                type="primary" if not i else "secondary",
            ):
                resume(api, w, reply=value)
    elif k == "customer":
        if fixture:
            st.caption(
                "Offline fixture · Use exact example replies. Other text may fail extraction."
            )
            example = st.selectbox("Example customer response", EXAMPLES, key="sample" + token)
        else:
            example = ""
        with st.form("reply" + token):
            reply = st.text_area("Customer reply", example, max_chars=800, key=token + example)
            if st.form_submit_button("Send reply", type="primary") and reply.strip():
                resume(api, w, reply=reply)
    elif k == "approval":
        st.info(p["reason"])
        for n in p["options"]:
            if st.button("Accept " + slot(n), key=token + str(n), type="primary"):
                resume(
                    api,
                    w,
                    case_id=p["case_id"],
                    action="accept",
                    slot=n,
                    reply="I accept " + slot(n),
                )
        for action in ["decline", "no_response"]:
            if st.button(action.replace("_", " ").title(), key=token + action):
                resume(api, w, case_id=p["case_id"], action=action)
    elif k == "human":
        st.warning("Waiting for Human Review · " + p["reason"])


def calls(api, data):
    visits = {v["visit_id"]: v for v in api.request("/visits")}
    if not visits:
        st.info("No visits in this cohort.")
        return
    fixture = S.mode == "fixture"
    a, b = st.columns([1.25, 1])
    w = api.request("/workflows/" + S.run) if S.get("run") else None
    with a, panel("call"):
        if not w:
            head("Set up a call", "Simulated inputs only. No phone call is placed.")
            scenario = pick("Simulation", ["Interactive call", *SCENARIOS], "scenario")
            if scenario in SCENARIOS:
                v, keys, replies = SCENARIOS[scenario]
                st.caption(
                    "Scripted customer inputs · "
                    + " → ".join([x or "No answer" for x in keys] + replies)
                )
                if v not in visits:
                    st.warning("Scenario visit unavailable.")
                    return
                st.write(v)
            else:
                v = pick(
                    "Customer visit",
                    list(visits),
                    "selected_visit",
                    lambda x: f"{x} · {visits[x]['customer_id']} · {visits[x]['appliance']}",
                )
                keys, replies = [], []
            describe(data, visits[v])
            if st.button(
                "Start simulated call",
                icon=":material/call:",
                type="primary",
                disabled=visits[v]["suppressed"] or visits[v]["status"] == "cancelled",
            ):
                run = identity("start_id")
                S.last = run
                api.request(
                    "/workflows",
                    dict(visit_id=v, workflow_run_id=run, keys=keys, replies=replies),
                )
                S.run = run
                changed()
                st.rerun()
        else:
            st.caption("VISIT  /  " + w["visit"])
            describe(data, visits[w["visit"]])
            interact(api, w, fixture)
            details(api, w)
    with b, panel("workflow"):
        head("Workflow inspector")
        if w:
            outcome(w)
        else:
            st.info("Start a call to see the current agent, execution path and decision.")
            st.caption(
                "Select Interactive call to enter keypad responses yourself, or "
                "choose M1–M8 for scripted inputs. Start with a fresh cohort."
            )
            if S.get("start_id"):
                st.caption("Last submitted ID · " + S.start_id)
        if st.button(
            "New simulation",
            icon=":material/add:",
            help="Clear this view only. Bookings and saved runs remain.",
        ):
            S.pop("run", None)
            S.start_id = str(uuid4())
            st.rerun()


def review(api, data):
    rows = api.operator("/reviews")
    cols = st.columns(4)
    filters = {}
    for col, (name, field, values) in zip(
        cols,
        [
            ("Status", "resolution_status", ["pending", "resolved", "All"]),
            ("Priority", "priority", ["All", "urgent", "normal"]),
            ("Category", "category", ["All", *sorted({r["category"] for r in rows})]),
            ("Visit", "visit_id", ["All", *sorted({r["visit_id"] for r in rows})]),
        ],
        strict=True,
    ):
        with col:
            filters[field] = pick(name, values, "filter_" + field)
    cases = {
        x["case_id"]: x
        for x in sorted(rows, key=lambda r: r["priority"] != "urgent")
        if all(v == "All" or v == x[k] for k, v in filters.items())
    }
    if S.get("resolved"):
        with st.expander("Latest operator result · " + S.resolved["status"], expanded=True):
            outcome(S.resolved)
    if not cases:
        st.info("No matching review cases.")
        return
    left, right = st.columns([1, 1.35])
    with left, panel("queue"):
        head("Support queue", f"{len(cases)} matching cases · Urgent first")
        for cid, r in cases.items():
            active = cid == S.get("case", next(iter(cases)))
            if st.button(
                f"{r['visit_id']} · {r['priority']} · {r['category'].replace('_', ' ')}",
                key="review_" + cid,
                width="stretch",
                type="primary" if active else "secondary",
            ):
                S.case = cid
                S.pop("resolved", None)
                st.rerun()
            st.caption(
                f"{r['customer_id']} · {r['resolution_status']} · {r['created_at'][:16]} UTC"
            )
            st.write(r["reason"])
            st.caption(cid)
    with right, panel("inspect"):
        cid = S.get("case")
        if cid not in cases:
            cid = next(iter(cases))
        S.case = cid
        case = api.operator("/reviews/" + cid)
        run = case["workflow_run_id"]
        w = api.request("/workflows/" + run)
        p = w["pending"] or {}
        describe(data, api.request("/visits/" + case["visit_id"]))
        outcome(w)
        if case["priority"] == "urgent":
            st.error(
                "Safety hold · Specialist clearance required. Generic resolution is blocked."
            )
        elif p.get("kind") == "approval":
            if st.button("Open customer approval"):
                S.run = S.last = run
                S.page = "Call Simulator"
                st.rerun()
        elif (
            case["resolution_status"] == "pending"
            and p.get("kind") == "human"
            and p["case_id"] == cid
        ):
            with st.form("resolve" + cid):
                reason = st.text_input("Resolution note", max_chars=180)
                if st.form_submit_button("Record review", type="primary"):
                    if not reason.strip():
                        st.warning("Enter a resolution note.")
                    else:
                        S.resolved = api.operator(
                            "/workflows/" + run + "/resolve",
                            dict(
                                token=p["token"],
                                case_id=cid,
                                operator="reviewer",
                                reason=reason,
                            ),
                        )
                        S.last = run
                        changed()
                        st.rerun()
        else:
            st.info("Resolved or no longer actionable. Refresh for the current state.")
        details(api, w)

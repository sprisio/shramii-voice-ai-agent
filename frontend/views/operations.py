from collections import Counter

import streamlit as st

from frontend.components import (
    S,
    cards,
    colors,
    e,
    head,
    identity,
    label,
    panel,
    slot,
    table,
)


def metrics(m, total):
    use = m.get("utilization")
    return [
        ("Customer visits", total, 0, "purple"),
        ("Dispatch ready", m.get("dispatch_ready"), 1, "green"),
        ("Pending reviews", m.get("pending_cases"), 2, "amber"),
        ("Available slots", m.get("available"), 3, "blue"),
        ("Utilization", None if use is None else f"{use:g}%", 4, "purple"),
        ("Waitlist filled", m.get("allocated"), 5, "green"),
    ]


def waiting_rows(queue):
    return [
        (
            r["position"],
            r["customer_id"],
            r["appliance"],
            ", ".join(map(slot, r["windows"])),
            label(r["status"]),
        )
        for r in queue
    ]


def tag(r):
    if r["urgent"]:
        return "Safety hold", "red"
    if not r["visit"]:
        return "Available", "gray"
    if r["review"]:
        # A resolved support case can still leave the booking on a dispatch hold.
        return "Review hold", "amber"
    if r["source"] == "move":
        return "Rescheduled", "blue"
    if r["source"] not in ("seed", None):
        return "Waitlist", "purple"
    if r["confirmed"]:
        return "Confirmed", "green"
    return "Reserved", "purple"


def grid(rows, compact=False):
    techs = {r["technician"]: r["name"] for r in rows}
    windows = list(dict.fromkeys(r["window"] for r in rows))
    if not techs:
        st.info("No technician positions for this date.")
        return
    lookup = {(r["technician"], r["window"]): r for r in rows}
    html = '<div class="muted">Time window</div>'
    for t, name in techs.items():
        html += f'<div><b>{e(name)}</b> <span class="muted"> · {e(t)}</span></div>'
    for win in windows:
        html += f'<div style="align-self:center;color:#475467">{e(win)}</div>'
        for t in techs:
            r = lookup.get((t, win))
            if not r:
                html += "<div>Unavailable</div>"
                continue
            text, c = tag(r)
            fg, bg = colors[c]
            desc = f"{r['customer']} · {r['appliance']}" if r["visit"] else "Open position"
            extra = ""
            if not compact and r["visit"]:
                ready = "Dispatch ready" if r["dispatch_ready"] else "Not dispatch ready"
                extra = f"<small>{e(r['visit'])} · {e(r['source'])} · {ready}</small>"
            html += f"""<div class="cell" style="background:{bg};color:{fg};border-color:{fg}">
            <div class="flex"><b>{e(desc)}</b><small>{e(text)}</small></div>{extra}</div>"""
    st.html(f"""<div class="tablewrap"><div class="grid"
        style="grid-template-columns:108px repeat({len(techs)},minmax(150px,1fr))">
        {html}</div></div>""")


def charts(rows, visits):
    left, right = st.columns([1, 1.15])
    with left, panel("booking"):
        head("Booking status", "All customer visits")
        counts = Counter(v["status"] for v in visits)
        stops, legend = [], ""
        x = 0
        for i, (status, n) in enumerate(counts.most_common()):
            color = {
                "confirmed": "#059669",
                "cancelled": "#dc2626",
                "booked": "#6256ed",
                "review": "#d97706",
            }.get(status, ["#478aea", "#9e70db", "#788799"][i % 3])
            end = x + 100 * n / len(visits)
            stops.append(f"{color} {x}% {end}%")
            x = end
            legend += f"""<div class="flex row"><span><i class="dot"
                style="background:{color}"></i>{e(label(status))}</span><b>{n}</b></div>"""
        if counts:
            st.html(f"""<div class="flex" style="margin:6px 10px;gap:28px">
                <div class="ring" style="background:conic-gradient({",".join(stops)})">
                <div class="hole"><b style="font-size:26px">{len(visits)}</b>
                <span class="muted">Visits</span></div></div>
                <div style="flex:1">{legend}</div></div>""")
        else:
            st.info("No customer visits.")
    with right, panel("load"):
        head("Technician occupancy", "Reserved and confirmed positions")
        html = ""
        for t in dict.fromkeys(r["technician"] for r in rows):
            group = [r for r in rows if r["technician"] == t]
            n = sum(bool(r["visit"]) for r in group)
            html += f"""<div class="flex" style="font-size:13px"><b>{e(group[0]["name"])}</b>
                <span class="muted">{n} / {len(group)} occupied</span></div>
                <div class="track"><div class="bar" style="width:{100 * n / len(group)}%"></div>
                </div>"""
        if html:
            st.html(html)
        else:
            st.info("No positions.")


@st.dialog("Run confirmation batch")
def confirm():
    st.write(
        "Run ten simulated calls and refill eligible openings. This changes bookings "
        "and creates review cases. Use a fresh demo cohort."
    )
    if st.button("Run 10 simulated calls", type="primary"):
        job = identity("batch_id")
        with st.spinner("Running workflows and reconciling positions…"):
            from frontend.api_client import Client, Problem
            from frontend.config import configuration

            api = Client(*configuration())

            try:
                api.operator("/batches", {"operation_id": job})
                S.batch = job
            except Problem as exc:
                st.error(str(exc))
                st.caption("Operation ID: " + job)
                return
            finally:
                api.http.close()
        st.rerun()


def overview(api, data):
    m = data["metrics"]
    visits = api.request("/visits")
    cards(metrics(m, len(visits)))
    if S.get("batch"):
        b = api.operator("/batches/" + S.batch)
        c = b["counts"]
        st.info(
            f"Batch · {c['completed']} completed · {c['customer'] + c['human']} "
            f"pending · {c['failed']} failed · {b['job']}"
        )
        with st.expander("Batch workflow identifiers"):
            st.json(b["workflows"])
    if m.get("urgent_cases"):
        st.error(
            f"Urgent safety cases · {m['urgent_cases']} · Check Human Review before dispatch."
        )
    charts(data["positions"], visits)
    with panel("preview"):
        head(
            "Schedule preview",
            f"{m['occupied']} occupied · {m['available']} available · {m['waiting']} "
            f"waiting for allocation",
        )
        grid(data["positions"], True)


def schedule(api, data):
    m = data["metrics"]
    cards(
        [
            ("Capacity", m.get("capacity"), 0, "purple"),
            ("Occupied", m.get("occupied"), 1, "blue"),
            ("Confirmed", m.get("confirmed"), 1, "green"),
            *metrics(m, None)[3:],
        ]
    )
    with panel("calendar"):
        head(
            "Assignments",
            f"{m['dispatch_ready']} dispatch ready · {m['preserved_unconfirmed']} "
            f"held without confirmation",
        )
        grid(data["positions"])
    with panel("queue"):
        head("Waiting list", "Only approved windows are eligible for allocation.")
        q = api.request("/waiting-list?include_allocated=true")
        if q:
            table(
                ["Order", "Customer", "Service", "Approved windows", "Status"],
                waiting_rows(q),
            )
        else:
            st.info("No waiting-list entries.")
        if st.button(
            "Reconcile released positions",
            icon=":material/sync:",
            disabled=bool(S.get("reconciled")),
        ):
            S.reconciled = api.operator(
                "/schedule/reconcile", {"operation_id": identity("reconcile_id")}
            )
            st.rerun()
        if S.get("reconciled"):
            result = S.reconciled
            st.info(
                label(result["processing_status"])
                + " · Allocations: "
                + (", ".join(result["allocations"]) or "None")
            )

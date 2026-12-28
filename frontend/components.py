from base64 import b64encode
from datetime import date
from html import escape
from uuid import uuid4

import streamlit as st

S = st.session_state
colors = {
    "purple": ("#4f46e5", "#efefff"),
    "green": ("#047857", "#e5f8ee"),
    "amber": ("#a15306", "#fff4df"),
    "red": ("#b42318", "#ffebea"),
    "blue": ("#1d63b6", "#eaf4ff"),
    "gray": ("#526175", "#eff3f8"),
}
paths = [
    "M6 3v4m12-4v4M3 10h18M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2",
    "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M8 12l3 3 5-6",
    "M14 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0M3 20q0-6 7-6t7 6M20 6v5m0 3v.2",
    "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM17 14v7m-3-3h7",
    "M3 18V9m6 9V5m6 13v-7m6 7V3",
    "M3 6h12M3 12h9M3 18h7m4-2 3 3 5-6",
]


def e(v):
    return escape(str(v if v is not None else "Unavailable"))


def label(v):
    return str(v or "Unavailable").replace("_", " ").capitalize()


def pill(v, c="purple"):
    fg, bg = colors[c]
    return f'<span class="pill" style="background:{bg};color:{fg}">{e(v)}</span>'


def head(v, sub=""):
    st.html(f'<div class="heading">{e(v)}</div><div class="sub">{e(sub)}</div>')


def panel(name):
    return st.container(key="panel_" + name)


def day(v):
    return date.fromisoformat(v).strftime("%A, %d %B %Y")


def table(headers, rows):
    cells = "".join("<th>" + e(v) + "</th>" for v in headers)
    body = "".join(
        "<tr>" + "".join("<td>" + e(v) + "</td>" for v in row) + "</tr>" for row in rows
    )
    st.html(f'<div class="tablewrap"><table class="data"><tr>{cells}</tr>{body}</table></div>')


def cards(items):
    html = ""
    for name, value, i, c in items:
        fg, bg = colors[c]
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="19" height="19"
        viewBox="0 0 24 24" fill="none" stroke="{fg}" stroke-width="1.8"
        stroke-linecap="round" stroke-linejoin="round"><path d="{paths[i]}"/></svg>"""
        icon = b64encode(svg.encode()).decode()
        html += f"""<div class="kpi"><div class="tile" style="background:{bg}">
        <img alt="" src="data:image/svg+xml;base64,{icon}"/></div>
        <div class="num">{e(value)}</div>
        <div class="muted">{e(name)}</div></div>"""
    st.html(f'<div class="cards">{html}</div>')


def slot(n):
    return f"{n:02}:00-{n + 2:02}:00"


def identity(key):
    return S.setdefault(key, str(uuid4()))


def pick(title, options, key, fmt=str):
    if not options:
        return None
    current = S.get(key)
    idx = options.index(current) if current in options else 0
    S[key] = st.selectbox(title, options, index=idx, format_func=fmt, key="_" + key)
    return S[key]


def appointment(data, visit):
    return next((r for r in data["positions"] if r["visit"] == visit), None)


def describe(data, v):
    r = appointment(data, v["visit_id"])
    where = (
        f"{r['window']}  ·  {r['name']} ({r['technician']})" if r else "No active assignment"
    )
    head(
        f"{v['customer_id']}  ·  {v['appliance']}  ·  {label(v['status'])}",
        f"{v['day']}  ·  {where}",
    )
    if v["suppressed"]:
        st.warning("Contact suppressed. No further simulated calls.")


def details(api, w):
    if not api.token:
        st.caption("Recorded conversation requires operator access.")
        return
    info = api.operator(f"/workflows/{w['run']}/conversation")
    html = ""
    for line in info["messages"]:
        cls = "mine" if line.startswith("Customer:") else ""
        html += f'<div class="bubble {cls}">{e(line)}</div>'
    if html:
        st.html(html)
    for a in w["answers"]:
        st.info(a["answer"])
    if info["fields"]:
        head("Extracted information")
        for k, v in info["fields"].items():
            if v is not None:
                st.html(f'<div class="flex row"><span>{e(label(k))}</span><b>{e(v)}</b></div>')


def outcome(w):
    st.html(pill(label(w["status"]), "green" if w["status"] == "completed" else "amber"))
    head(label(w["stage"]), " → ".join(map(label, w["history"])))
    if w["error"]:
        st.error(label(w["error"]))
    d = w["decision"]
    if d:
        head(label(d.get("decision_type")), d.get("reason"))
        if d.get("case_id"):
            st.caption("Review · " + d["case_id"])
        if "original" in d:
            before, after = d["original"], d.get("resulting")
            st.write("Assignment preserved" if before == after else "Assignment changed")
    st.caption("Run · " + w["run"])
    with st.expander("Workflow JSON"):
        st.json(
            {
                **w,
                "pending": {k: v for k, v in w["pending"].items() if k != "token"}
                if w["pending"]
                else None,
            }
        )

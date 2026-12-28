"""Run with python -m streamlit run frontend/app.py from the project root."""

from pathlib import Path

import streamlit as st

from frontend.api_client import Client, Problem
from frontend.components import S, day, e
from frontend.config import configuration
from frontend.views.calls import calls, review
from frontend.views.explore import knowledge, traces
from frontend.views.operations import confirm, overview, schedule

PAGES = {
    "Operations Overview": ("space_dashboard", overview),
    "Call Simulator": ("call", calls),
    "Technician Schedule": ("calendar_month", schedule),
    "Human Review": ("support_agent", review),
    "Knowledge Base": ("menu_book", knowledge),
    "Execution Traces": ("account_tree", traces),
}


def navigate(page):
    S.page = page


def render(api):
    page = S.setdefault("page", next(iter(PAGES)))
    with st.sidebar:
        st.html("""<div class="brand"><div class="mark"><i style="height:9px"></i>
        <i style="height:19px"></i><i style="height:26px"></i><i style="height:15px"></i>
        <i style="height:8px"></i></div><div><b>Shramii AI</b>
        <small>Repair Visit Operations</small></div></div>
        <div class="sidehead">WORKSPACE</div>""")
        for name, (icon, _) in PAGES.items():
            st.button(
                name,
                icon=f":material/{icon}:",
                type="primary" if page == name else "secondary",
                width="stretch",
                on_click=navigate,
                args=(name,),
            )
    try:
        ready = api.request("/ready")
        if not ready["ready"]:
            failed = [k for k, v in ready["checks"].items() if not v]
            raise Problem(
                "Unavailable dependencies · " + (", ".join(failed) or "Gemini configuration")
            )
        data = api.request("/schedule")
    except Problem:
        st.sidebar.error("Backend unavailable")
        st.button("Refresh")
        raise
    S.mode = ready["provider"]
    live = S.mode == "gemini"
    mode = (
        "Live Gemini" if live else "Offline fixture" if S.mode == "fixture" else "Unknown mode"
    )
    date = day(data["day"])
    st.sidebar.html(f"""<div class="connection"><b>
        <i class="dot" style="background:#38d6a0"></i>
        API connected</b><br>{mode}<br>Visit date · {e(data["day"])}<br>
        Tracing · {"Enabled" if ready["tracing_enabled"] else "Disabled"}</div>""")
    if live:
        st.warning("Live Gemini enabled · Calls and questions can consume model quota.")
    if not api.token:
        st.warning(
            "Operator credential missing. Protected views and actions require OPERATOR_TOKEN."
        )
    is_home = page == next(iter(PAGES))
    used = any(
        data["metrics"].get(key)
        for key in ("confirmed", "cancelled", "pending_cases", "rescheduled", "allocated")
    )
    cols = st.columns([5, 1.35, 2.7] if is_home else [7, 1.35], vertical_alignment="center")
    cols[0].html(
        f'<div class="title">{page}</div><div class="sub">Visit date · {e(date)}</div>'
    )
    cols[1].button("Refresh", icon=":material/refresh:", width="stretch")
    if is_home and cols[2].button(
        "Run Confirmation Batch",
        icon=":material/play_arrow:",
        width="stretch",
        type="primary",
        disabled=bool(used or S.get("batch") or not api.token),
        help="Requires operator access and ten untouched bookings in a fresh cohort.",
    ):
        confirm()
    PAGES[page][1](api, data)


st.set_page_config(
    page_title="Shramii AI · Operations",
    page_icon=":material/headset_mic:",
    layout="wide",
    initial_sidebar_state="expanded",
)
st.html(Path(__file__).with_name("styles.css"))
try:
    client = Client(*configuration())
    try:
        render(client)
    finally:
        client.http.close()
except Problem as exc:
    st.error(str(exc))
except (ValueError, KeyError, TypeError, IndexError):
    st.error(
        "Configuration or response format unavailable. Check the API version and "
        "local settings."
    )

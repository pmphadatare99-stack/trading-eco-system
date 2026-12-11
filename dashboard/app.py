"""BestLoser - entry point and navigation. Run:  streamlit run dashboard/app.py

Signed out: the only page is the Zerodha login. Signed in (today's token valid): Holdings first,
then the journal and analytics. Each page lives in its own file.
"""
import sys
import time
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import kite_client as kc  # noqa: E402

CHECK_EVERY = 300  # seconds between live token checks (profile() is a network call)


def signed_in() -> bool:
    cached = st.session_state.get("auth_check")
    if cached and time.time() - cached[1] < CHECK_EVERY:
        return cached[0]
    ok = kc.current_profile() is not None
    st.session_state["auth_check"] = (ok, time.time())
    return ok


if signed_in():
    pages = [
        st.Page("holdings.py", title="Holdings", icon="📊", default=True),
        st.Page("positions.py", title="Positions", icon="📌"),
        st.Page("pages/1_Trade_Journal.py", title="Trade journal", icon="📓"),
        st.Page("pages/2_Journal_Analytics.py", title="Analytics", icon="📈"),
    ]
    if st.session_state.pop("welcome", None):
        st.toast("Logged in to Zerodha.", icon="✅")
    nav = st.navigation(pages)
    if st.sidebar.button("Log out", key="logout"):
        kc.logout()
        st.session_state.pop("auth_check", None)
        st.rerun()
else:
    # Zerodha redirects back here with ?request_token=... - the login page finishes it.
    nav = st.navigation([st.Page("login_page.py", title="Zerodha login", icon="🔐", default=True)])
nav.run()

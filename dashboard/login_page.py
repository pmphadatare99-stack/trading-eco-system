"""Zerodha login page. Run:  streamlit run dashboard/login_page.py

Flow: enter user id + API key + secret -> click 'Log in on Zerodha' (password and 2FA are entered
on Zerodha's own site) -> Zerodha redirects back here with a request_token -> token is saved.

One-time setup: in your Kite developer app set the Redirect URL to  http://localhost:8501/
"""
import sys
from pathlib import Path

import streamlit as st
from kiteconnect import KiteConnect

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import kite_client as kc  # noqa: E402

st.set_page_config(page_title="Zerodha Login", page_icon="🔐", layout="centered")
st.title("🔐 Zerodha Login")

key, secret, user_id = kc.load_credentials()

# 1) Coming back from Zerodha with ?request_token=...
params = st.query_params
if params.get("status") == "failed":
    st.error("Zerodha reported a failed login. Try again.")
    st.query_params.clear()
elif params.get("request_token"):
    token = params["request_token"]
    st.query_params.clear()  # tokens are single-use; remove from the URL
    if not (key and secret):
        st.error("API key/secret not saved yet. Fill the form below, then log in again.")
    else:
        try:
            session = kc.complete_login(token)
            who = session.get("user_id", "")
            if user_id and who and who.upper() != user_id.upper():
                st.warning(f"You entered user ID {user_id} but logged in as {who}.")
            st.session_state["just_logged_in"] = session.get("user_name", who)
        except Exception as e:
            st.error(f"Login failed: {e}")

# 2) Already logged in today?
profile = kc.current_profile()
if profile:
    if st.session_state.pop("just_logged_in", None):
        st.balloons()
    st.success(f"Logged in as **{profile.get('user_name')}** ({profile.get('user_id')}). "
               "Token is valid for today.")
    st.caption("Next: run the holdings dashboard (Task 3), or press Log out to switch account.")
    if st.button("Log out"):
        kc.logout()
        st.rerun()
    st.stop()

# 3) Credentials form
st.write("Enter your Kite Connect details. Your Zerodha **password and 2FA are NOT asked here** - "
         "you enter them on Zerodha's own page.")
with st.form("creds"):
    uid = st.text_input("Zerodha user ID", value=user_id, placeholder="e.g. AB1234")
    k = st.text_input("API key", value=key, max_chars=16)
    s = st.text_input("API secret", type="password", max_chars=32,
                      placeholder="saved - leave blank to keep" if secret else "32 characters")
    submitted = st.form_submit_button("Save and continue", type="primary")

if submitted:
    try:
        kc.save_credentials(k.strip(), (s.strip() or secret), uid.strip().upper())
        st.rerun()
    except ValueError as e:
        st.error(str(e))

key, secret, user_id = kc.load_credentials()
if key and secret:
    st.info("Credentials saved locally (API secret stored, hidden). "
            "Now log in on Zerodha - you'll be sent back here automatically.")
    st.link_button("Log in on Zerodha →", KiteConnect(api_key=key).login_url(), type="primary")
    st.caption("Redirect URL in your Kite app must be exactly  http://localhost:8501/")
    with st.expander("Redirect didn't come back here? Paste the request_token manually"):
        manual = st.text_input("request_token")
        if st.button("Complete login") and manual.strip():
            try:
                kc.complete_login(manual.strip())
                st.rerun()
            except Exception as e:
                st.error(f"Login failed: {e}")

st.divider()
st.caption("Stored only in your local .env file (git-ignored). Tokens expire daily.")

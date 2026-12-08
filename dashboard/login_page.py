"""Zerodha login page. Run:  streamlit run dashboard/login_page.py

Flow: enter user ID + API key + API secret -> 'Log in on Zerodha' (password and 2FA are entered ONLY
on Zerodha's own site) -> Zerodha redirects back here with a one-time request_token -> the token is
exchanged server-side for today's access token.

One-time setup: in your Kite developer app set the Redirect URL to  http://localhost:8501/

Security notes
- Password / TOTP are never collected or stored by this app.
- Every input is validated against a strict pattern before it is saved or sent anywhere.
- API secret is never rendered back to the page; the API key is shown masked.
- .env and access_token.json are written atomically with owner-only permissions and are git-ignored.
- request_token is removed from the URL immediately (single-use) and checked for format.
- Repeated failures lock the form for a few minutes; raw exception text is never shown to the user.
- Server binds to 127.0.0.1 with XSRF protection (see .streamlit/config.toml).
"""
import logging
import sys
import time
from pathlib import Path

import streamlit as st
from kiteconnect import KiteConnect

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import kite_client as kc  # noqa: E402
from dashboard import ui  # noqa: E402

log = logging.getLogger("login_page")
MAX_FAILS, LOCK_SECONDS = 5, 300

ui.setup("Zerodha Login", "🔐", layout="centered")
_logo = Path(__file__).resolve().parent.parent / "assets" / "logo.png"
if _logo.exists():
    _l, _m, _r = st.columns([1, 2, 1])
    _m.image(str(_logo), width="stretch")
ui.header("Zerodha login", "Sign in once a day to load your data")


# ---------- simple per-session brute-force guard ----------
def _locked_for() -> int:
    until = st.session_state.get("lock_until", 0)
    return max(int(until - time.time()), 0)


def _fail():
    st.session_state["fails"] = st.session_state.get("fails", 0) + 1
    if st.session_state["fails"] >= MAX_FAILS:
        st.session_state["lock_until"] = time.time() + LOCK_SECONDS
        st.session_state["fails"] = 0


def _ok():
    st.session_state["fails"] = 0
    st.session_state.pop("lock_until", None)


if remaining := _locked_for():
    st.error(f"Too many failed attempts. Try again in {remaining // 60 + 1} min.")
    st.stop()

key, secret, user_id = kc.load_credentials()

# ---------- 1) Coming back from Zerodha with ?request_token=... ----------
params = st.query_params
if params.get("status") == "failed":
    st.query_params.clear()
    st.error("Zerodha reported a failed login. Please try again.")
elif params.get("request_token"):
    raw_token = params["request_token"]
    st.query_params.clear()  # single-use; get it out of the URL/history
    if not (key and secret):
        st.error("API credentials are not saved yet. Fill the form below, then log in again.")
    else:
        try:
            session = kc.complete_login(raw_token)
            who = (session.get("user_id") or "").upper()
            if user_id and who and who != user_id:
                kc.logout()  # wrong account: do not keep the token
                _fail()
                st.error(f"You entered user ID {user_id} but Zerodha logged in as a different "
                         "account. The session was discarded.")
            else:
                _ok()
                st.session_state.pop("auth_check", None)  # app.py re-checks and reveals the other pages
                st.session_state["welcome"] = True
                st.rerun()
        except ValueError as e:  # our own validation message, safe to show
            _fail()
            st.error(str(e))
        except Exception as e:  # network/API error: log type only, show generic text
            _fail()
            log.warning("Login exchange failed: %s", type(e).__name__)
            st.error("Login failed. The request token may have expired (they last a few minutes "
                     "and work once) or the API key/secret is wrong. Start the login again.")

# ---------- 2) Already logged in today? ----------
profile = kc.current_profile()
if profile:
    st.success(f"Logged in as **{profile.get('user_name')}** ({profile.get('user_id')}). "
               "Token is valid for today only.")
    st.caption("Next: open the holdings dashboard (Task 3), or log out to switch account.")
    if st.button("Log out"):
        kc.logout()
        st.session_state.pop("auth_check", None)
        st.rerun()
    st.stop()

# ---------- 3) Credentials form ----------
st.write("Enter your Kite Connect details. Your Zerodha **password and 2FA are NOT asked here** - "
         "you enter them on Zerodha's own page.")

with st.form("creds", clear_on_submit=False):
    uid = st.text_input("Zerodha user ID", value=user_id, max_chars=8, placeholder="e.g. AB1234",
                        help="Your Zerodha client ID (5-8 letters/digits).")
    k = st.text_input("API key", value="", max_chars=16,
                      placeholder=f"saved: {kc.mask(key)}" if key else "16 characters",
                      help="From the Kite Connect developer console. Leave blank to keep the saved key.")
    s = st.text_input("API secret", type="password", max_chars=32, autocomplete="off",
                      placeholder="saved - leave blank to keep" if secret else "32 characters",
                      help="Never shown again after saving. Leave blank to keep the saved secret.")
    submitted = st.form_submit_button("Save and continue", type="primary")

if submitted:
    errors = []
    new_uid = new_key = new_secret = None
    for label, fn, val in (
        ("User ID", kc.validate_user_id, uid),
        ("API key", kc.validate_api_key, k.strip() or key),
        ("API secret", kc.validate_api_secret, s.strip() or secret),
    ):
        try:
            result = fn(val)
            if label == "User ID":
                new_uid = result
            elif label == "API key":
                new_key = result
            else:
                new_secret = result
        except ValueError as e:
            errors.append(str(e))
    if errors:
        for e in errors:
            st.error(e)
    else:
        try:
            kc.save_credentials(new_key, new_secret, new_uid)
            st.rerun()
        except OSError:
            st.error("Could not save credentials to the local .env file (check folder permissions).")

key, secret, user_id = kc.load_credentials()
if key and secret and user_id:
    st.info(f"Credentials saved locally for **{user_id}** (API key {kc.mask(key)}; secret hidden). "
            "Now log in on Zerodha - you'll be sent back here automatically.")
    st.link_button("Log in on Zerodha →", KiteConnect(api_key=key).login_url(), type="primary")
    st.caption("Redirect URL in your Kite app must be exactly  http://localhost:8501/")

    with st.expander("Redirect didn't come back here? Paste the request_token manually"):
        with st.form("manual"):
            manual = st.text_input("request_token", type="password", max_chars=64, autocomplete="off")
            go = st.form_submit_button("Complete login")
        if go:
            try:
                kc.complete_login(manual)
                _ok()
                st.rerun()
            except ValueError as e:
                _fail()
                st.error(str(e))
            except Exception as e:
                _fail()
                log.warning("Manual login failed: %s", type(e).__name__)
                st.error("Login failed. Check the token is fresh and the API key/secret are correct.")

    if st.button("Forget saved credentials"):
        kc.clear_credentials()
        st.rerun()

st.divider()
st.caption("Stored only in your local .env file (git-ignored, owner-only). Tokens expire daily.")

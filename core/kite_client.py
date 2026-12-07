"""Handles Kite login. Zerodha needs a fresh login every day (by design)."""
import getpass
import json
import os
from datetime import date
from pathlib import Path

from dotenv import load_dotenv
from kiteconnect import KiteConnect

ROOT = Path(__file__).resolve().parent.parent
TOKEN_FILE = ROOT / "access_token.json"
load_dotenv(ROOT / ".env")


def _keys():
    """Read keys from .env; if missing, ask in the terminal and save them."""
    key, secret = os.getenv("KITE_API_KEY"), os.getenv("KITE_API_SECRET")
    if key and secret and "your_api" not in key:
        return key, secret
    print("Zerodha API credentials not found. Let's save them (stored only in your local .env file).")
    key = input("Enter your Kite API key: ").strip()
    secret = getpass.getpass("Enter your Kite API secret (hidden as you type): ").strip()
    if not key or not secret:
        raise SystemExit("API key and secret are required.")
    if len(secret) != 32:
        raise SystemExit(f"The API secret should be 32 characters but you entered {len(secret)}. "
                         "Likely a wrong value or a double paste. Nothing was saved - run login.py again.")
    if len(key) != 16:
        raise SystemExit(f"The API key should be 16 characters but you entered {len(key)}. "
                         "Nothing was saved - run login.py again.")
    lines = [f"KITE_API_KEY={key}", f"KITE_API_SECRET={secret}"]
    (ROOT / ".env").write_text("\n".join(lines) + "\n")
    os.environ["KITE_API_KEY"], os.environ["KITE_API_SECRET"] = key, secret
    print("Saved to .env")
    return key, secret


def get_kite() -> KiteConnect:
    """Return a ready-to-use KiteConnect object using today's saved token."""
    key, _ = _keys()
    if TOKEN_FILE.exists():
        saved = json.loads(TOKEN_FILE.read_text())
        if saved.get("date") == str(date.today()):
            kite = KiteConnect(api_key=key)
            kite.set_access_token(saved["access_token"])
            return kite
    raise SystemExit("No valid token for today. Run:  python login.py")


def login_interactive():
    """Open login URL, user pastes back the request_token, save access token."""
    key, secret = _keys()
    kite = KiteConnect(api_key=key)
    print("\n1. Open this URL in your browser and log in to Zerodha:\n")
    print(kite.login_url())
    print("\n2. After login you'll land on a redirect page (it may show an error - fine).")
    print("   Copy the 'request_token=XXXX' value from the address bar.\n")
    request_token = input("Paste request_token here: ").strip()
    data = kite.generate_session(request_token, api_secret=secret)
    TOKEN_FILE.write_text(json.dumps(
        {"date": str(date.today()), "access_token": data["access_token"]}))
    print(f"\nLogged in as {data.get('user_name')}. Token saved for today.")


# ---------- helpers used by the Streamlit login page ----------
def load_credentials():
    """Fresh read of (api_key, api_secret, user_id) from .env. Missing values come back as ''."""
    from dotenv import dotenv_values
    v = dotenv_values(ROOT / ".env")
    return v.get("KITE_API_KEY") or "", v.get("KITE_API_SECRET") or "", v.get("KITE_USER_ID") or ""


def save_credentials(api_key: str, api_secret: str, user_id: str):
    """Validate and save to the local .env (git-ignored)."""
    if len(api_key) != 16:
        raise ValueError(f"API key should be 16 characters (got {len(api_key)}).")
    if len(api_secret) != 32:
        raise ValueError(f"API secret should be 32 characters (got {len(api_secret)}).")
    lines = [f"KITE_API_KEY={api_key}", f"KITE_API_SECRET={api_secret}", f"KITE_USER_ID={user_id}"]
    (ROOT / ".env").write_text("\n".join(lines) + "\n")


def complete_login(request_token: str) -> dict:
    """Exchange the one-time request_token for today's access token and save it."""
    key, secret, _ = load_credentials()
    session = KiteConnect(api_key=key).generate_session(request_token, api_secret=secret)
    TOKEN_FILE.write_text(json.dumps(
        {"date": str(date.today()), "access_token": session["access_token"]}))
    return session


def current_profile():
    """Profile dict if today's token is saved and still valid, else None."""
    key, secret, _ = load_credentials()
    if not (key and secret):
        return None  # never fall into the terminal prompt inside a web page
    try:
        load_dotenv(ROOT / ".env", override=True)
        return get_kite().profile()
    except BaseException:  # SystemExit (no token) or API error (expired)
        return None


def logout():
    TOKEN_FILE.unlink(missing_ok=True)

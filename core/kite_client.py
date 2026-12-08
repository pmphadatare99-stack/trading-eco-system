"""Handles Kite login. Zerodha needs a fresh login every day (by design)."""
import getpass
import json
import os
import re
import tempfile
from datetime import date
from pathlib import Path

from dotenv import load_dotenv
from kiteconnect import KiteConnect

ROOT = Path(__file__).resolve().parent.parent
TOKEN_FILE = ROOT / "access_token.json"
load_dotenv(ROOT / ".env")

# ---------- validation & secure file helpers ----------
USER_ID_RE = re.compile(r"^[A-Z0-9]{5,8}$")        # Zerodha client id, e.g. AB1234
API_KEY_RE = re.compile(r"^[A-Za-z0-9]{16}$")      # Kite Connect api_key: 16 alphanumerics
API_SECRET_RE = re.compile(r"^[A-Za-z0-9]{32}$")   # Kite Connect api_secret: 32 alphanumerics
REQUEST_TOKEN_RE = re.compile(r"^[A-Za-z0-9]{16,64}$")


def validate_user_id(v: str) -> str:
    v = (v or "").strip().upper()
    if not USER_ID_RE.fullmatch(v):
        raise ValueError("User ID must be 5-8 letters/digits (e.g. AB1234).")
    return v


def validate_api_key(v: str) -> str:
    v = (v or "").strip()
    if not API_KEY_RE.fullmatch(v):
        raise ValueError("API key must be exactly 16 letters/digits.")
    return v


def validate_api_secret(v: str) -> str:
    v = (v or "").strip()
    if not API_SECRET_RE.fullmatch(v):
        raise ValueError("API secret must be exactly 32 letters/digits.")
    return v


def validate_request_token(v: str) -> str:
    v = (v or "").strip()
    if not REQUEST_TOKEN_RE.fullmatch(v):
        raise ValueError("That doesn't look like a valid request_token.")
    return v


def mask(v: str, keep: int = 4) -> str:
    """Show only the last few characters of a secret-ish value."""
    return "*" * max(len(v) - keep, 0) + v[-keep:] if v else ""


def _write_private(path: Path, text: str) -> None:
    """Atomic write (temp file + rename) with owner-only permissions where the OS supports it."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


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
    try:
        key, secret = validate_api_key(key), validate_api_secret(secret)
    except ValueError as e:
        raise SystemExit(f"{e} Nothing was saved - run login.py again.")
    _write_private(ROOT / ".env", f"KITE_API_KEY={key}\nKITE_API_SECRET={secret}\n")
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
    _write_private(TOKEN_FILE, json.dumps(
        {"date": str(date.today()), "access_token": data["access_token"]}))
    print(f"\nLogged in as {data.get('user_name')}. Token saved for today.")


# ---------- helpers used by the Streamlit login page ----------
def load_credentials():
    """Fresh read of (api_key, api_secret, user_id) from .env. Missing values come back as ''."""
    from dotenv import dotenv_values
    v = dotenv_values(ROOT / ".env")
    return v.get("KITE_API_KEY") or "", v.get("KITE_API_SECRET") or "", v.get("KITE_USER_ID") or ""


def save_credentials(api_key: str, api_secret: str, user_id: str):
    """Validate and save to the local .env (git-ignored, owner-only, written atomically)."""
    api_key = validate_api_key(api_key)
    api_secret = validate_api_secret(api_secret)
    user_id = validate_user_id(user_id)
    lines = [f"KITE_API_KEY={api_key}", f"KITE_API_SECRET={api_secret}", f"KITE_USER_ID={user_id}"]
    _write_private(ROOT / ".env", "\n".join(lines) + "\n")


def complete_login(request_token: str) -> dict:
    """Exchange the one-time request_token for today's access token and save it."""
    request_token = validate_request_token(request_token)
    key, secret, _ = load_credentials()
    session = KiteConnect(api_key=key).generate_session(request_token, api_secret=secret)
    _write_private(TOKEN_FILE, json.dumps(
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


def clear_credentials():
    """Forget saved API credentials and today's token."""
    (ROOT / ".env").unlink(missing_ok=True)
    TOKEN_FILE.unlink(missing_ok=True)

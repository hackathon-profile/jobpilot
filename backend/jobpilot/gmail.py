"""Google OAuth connection for Gmail; tokens are encrypted at rest in Supabase."""
from __future__ import annotations
import base64, hashlib, hmac, json, os, secrets, time, urllib.parse, urllib.request, urllib.error
from typing import Any
from fastapi import Header, HTTPException, Request
from fastapi.responses import RedirectResponse
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from .webapp import app

SCOPES = "https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/gmail.readonly"

def _cfg(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise HTTPException(status_code=503, detail=f"Server configuration missing: {name}")
    return value

def _user(authorization: str | None) -> dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Sign in first.")
    token = authorization[7:].strip()
    req = urllib.request.Request(_cfg("SUPABASE_URL").rstrip("/") + "/auth/v1/user",
        headers={"apikey": _cfg("SUPABASE_ANON_KEY"), "Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read(100000))
        if not data.get("id"): raise ValueError("No user id")
        return data
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Your session is invalid. Sign in again.") from exc

def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")

def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))

def _state(user_id: str) -> str:
    payload = _b64(json.dumps({"uid": user_id, "exp": int(time.time()) + 600, "nonce": secrets.token_urlsafe(18)}).encode())
    sig = _b64(hmac.new(_cfg("GMAIL_STATE_SECRET").encode(), payload.encode(), hashlib.sha256).digest())
    return payload + "." + sig

def _check_state(value: str) -> str:
    try:
        payload, signature = value.split(".", 1)
        expected = _b64(hmac.new(_cfg("GMAIL_STATE_SECRET").encode(), payload.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(signature, expected): raise ValueError()
        data = json.loads(_unb64(payload))
        if int(data["exp"]) < time.time(): raise ValueError()
        return str(data["uid"])
    except Exception as exc:
        raise HTTPException(status_code=400, detail="OAuth state is invalid or expired. Start Gmail connection again.") from exc

def _encrypt(value: str) -> str:
    key = _unb64(_cfg("GMAIL_TOKEN_ENCRYPTION_KEY"))
    if len(key) != 32: raise HTTPException(status_code=503, detail="GMAIL_TOKEN_ENCRYPTION_KEY must be a base64-encoded 32-byte key.")
    nonce = secrets.token_bytes(12)
    return _b64(nonce + AESGCM(key).encrypt(nonce, value.encode(), b"jobpilot-gmail-v1"))

def _db(method: str, path: str, payload: dict | None = None) -> Any:
    base = _cfg("SUPABASE_URL").rstrip("/") + "/rest/v1/" + path
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(base, data=data, method=method, headers={
        "apikey": _cfg("SUPABASE_SERVICE_ROLE_KEY"),
        "Authorization": "Bearer " + _cfg("SUPABASE_SERVICE_ROLE_KEY"),
        "Content-Type": "application/json", "Prefer": "resolution=merge-duplicates,return=representation",
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read(200000)
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read(1000).decode("utf-8", "replace")
        raise HTTPException(status_code=502, detail="Secure Gmail connection storage failed: " + detail[:300]) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Supabase is temporarily unavailable.") from exc

@app.post("/api/gmail/connect")
def gmail_connect(authorization: str | None = Header(default=None)):
    user = _user(authorization)
    params = {
        "client_id": _cfg("GOOGLE_CLIENT_ID"),
        "redirect_uri": _cfg("GMAIL_REDIRECT_URI"),
        "response_type": "code",
        "scope": SCOPES + " https://www.googleapis.com/auth/userinfo.email",
        "access_type": "offline", "prompt": "consent",
        "include_granted_scopes": "true", "state": _state(user["id"]),
    }
    return {"authorization_url": "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params)}

@app.get("/api/gmail/callback")
def gmail_callback(code: str = "", state: str = "", error: str = ""):
    if error:
        return RedirectResponse("/?gmail=denied", status_code=303)
    user_id = _check_state(state)
    if not code: raise HTTPException(status_code=400, detail="Google did not return an authorization code.")
    form = urllib.parse.urlencode({
        "code": code, "client_id": _cfg("GOOGLE_CLIENT_ID"),
        "client_secret": _cfg("GOOGLE_CLIENT_SECRET"),
        "redirect_uri": _cfg("GMAIL_REDIRECT_URI"), "grant_type": "authorization_code",
    }).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=form,
        headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r: token = json.loads(r.read(100000))
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Google token exchange failed. Check OAuth credentials and redirect URI.") from exc
    refresh = token.get("refresh_token")
    if not refresh:
        raise HTTPException(status_code=502, detail="Google did not return a refresh token. Reconnect and grant consent again.")
    access = token.get("access_token", "")
    profile_req = urllib.request.Request("https://gmail.googleapis.com/gmail/v1/users/me/profile",
        headers={"Authorization": "Bearer " + access})
    try:
        with urllib.request.urlopen(profile_req, timeout=15) as r: profile = json.loads(r.read(50000))
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Could not verify the connected Gmail mailbox.") from exc
    _db("POST", "gmail_connections?on_conflict=user_id", {
        "user_id": user_id, "gmail_address": profile.get("emailAddress", ""),
        "encrypted_refresh_token": _encrypt(refresh), "scopes": SCOPES,
        "connected_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })
    return RedirectResponse("/?gmail=connected", status_code=303)

@app.get("/api/gmail/status")
def gmail_status(authorization: str | None = Header(default=None)):
    user = _user(authorization)
    rows = _db("GET", "gmail_connections?select=gmail_address,connected_at&user_id=eq." + urllib.parse.quote(user["id"]), None)
    row = rows[0] if isinstance(rows, list) and rows else None
    return {"connected": bool(row), "gmail_address": row.get("gmail_address") if row else None,
            "connected_at": row.get("connected_at") if row else None}

@app.delete("/api/gmail/disconnect")
def gmail_disconnect(authorization: str | None = Header(default=None)):
    user = _user(authorization)
    _db("DELETE", "gmail_connections?user_id=eq." + urllib.parse.quote(user["id"]), None)
    return {"disconnected": True}

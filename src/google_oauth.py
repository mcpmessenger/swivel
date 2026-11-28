"""Swivel Google OAuth 2.0 Module for Gmail Read-Only Access.

Uses standard library only. Implements PKCE authorization code flow with loopback redirect server.
"""
import os
import json
import base64
import hashlib
import secrets
import threading
import urllib.parse
import urllib.request
import urllib.error
import http.server
import webbrowser
from typing import Dict, Any, Tuple, Optional, Callable

GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GMAIL_PROFILE_ENDPOINT = "https://gmail.googleapis.com/gmail/v1/users/me/profile"

# Type definition for HTTP transport:
# (method, url, headers, body) -> (status_code, response_headers, response_bytes)
HttpTransport = Callable[[str, str, Dict[str, str], Optional[bytes]], Tuple[int, Dict[str, str], bytes]]


def generate_pkce_pair() -> Tuple[str, str]:
    """Generates PKCE code_verifier and code_challenge (S256)."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def build_authorize_url(
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    login_hint: Optional[str] = None,
) -> str:
    """Builds the Google OAuth 2.0 authorization URL with PKCE and read-only Gmail scope."""
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": GMAIL_READONLY_SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if login_hint:
        params["login_hint"] = login_hint

    return f"{AUTH_ENDPOINT}?{urllib.parse.urlencode(params)}"


def default_http_transport(
    method: str,
    url: str,
    headers: Dict[str, str],
    body: Optional[bytes] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    """Default standard library HTTP transport using urllib.request."""
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            status = resp.status
            resp_headers = dict(resp.headers)
            content = resp.read()
            return status, resp_headers, content
    except urllib.error.HTTPError as exc:
        status = exc.code
        resp_headers = dict(exc.headers)
        content = exc.read()
        return status, resp_headers, content
    except Exception as exc:
        raise RuntimeError(f"Network error during HTTP {method} to {url}: {exc}") from exc


def exchange_code(
    client_id: str,
    client_secret: str,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    transport: Optional[HttpTransport] = None,
) -> Dict[str, Any]:
    """Exchanges authorization code for access and refresh tokens."""
    http = transport or default_http_transport
    payload = {
        "client_id": client_id,
        "client_secret": client_secret,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri,
        "code_verifier": code_verifier,
    }
    encoded_body = urllib.parse.urlencode(payload).encode("utf-8")
    headers = {"Content-Type": "application/x-www-form-urlencoded"}

    status, _, content = http("POST", TOKEN_ENDPOINT, headers, encoded_body)
    try:
        data = json.loads(content.decode("utf-8", errors="ignore"))
    except Exception:
        data = {}

    if status != 200:
        err_msg = data.get("error_description") or data.get("error") or f"HTTP {status}"
        raise RuntimeError(f"OAuth token exchange failed ({err_msg})")

    return data


def fetch_access_token(
    client_id: str,
    client_secret: str,
    refresh_token: str,
    transport: Optional[HttpTransport] = None,
) -> Dict[str, Any]:
    """Fetches a fresh access token using a refresh token."""
    http = transport or default_http_transport
    payload = {
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    encoded_body = urllib.parse.urlencode(payload).encode("utf-8")
    headers = {"Content-Type": "application/x-www-form-urlencoded"}

    status, _, content = http("POST", TOKEN_ENDPOINT, headers, encoded_body)
    try:
        data = json.loads(content.decode("utf-8", errors="ignore"))
    except Exception:
        data = {}

    if status != 200:
        err_msg = data.get("error_description") or data.get("error") or f"HTTP {status}"
        raise RuntimeError(f"OAuth token refresh failed ({err_msg})")

    return data


def gmail_profile(
    access_token: str,
    transport: Optional[HttpTransport] = None,
) -> Dict[str, Any]:
    """Fetches user profile (emailAddress and messagesTotal) from Gmail API."""
    http = transport or default_http_transport
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
    }

    status, _, content = http("GET", GMAIL_PROFILE_ENDPOINT, headers, None)
    try:
        data = json.loads(content.decode("utf-8", errors="ignore"))
    except Exception:
        data = {}

    if status != 200:
        err_msg = data.get("error", {}).get("message") if isinstance(data.get("error"), dict) else data.get("error") or f"HTTP {status}"
        raise RuntimeError(f"Gmail profile lookup failed ({err_msg})")

    return data


class _OAuthCallbackHandler(http.server.BaseHTTPRequestHandler):
    """Internal HTTP handler for OAuth loopback redirect."""

    def log_message(self, format: str, *args: Any) -> None:
        """Suppress standard HTTP server request logging."""
        pass

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)

        self.server.callback_params = {k: v[0] for k, v in query.items() if v}

        # Check state parameter
        received_state = self.server.callback_params.get("state")
        expected_state = getattr(self.server, "expected_state", None)
        error = self.server.callback_params.get("error")

        self.send_response(200 if (not error and received_state == expected_state) else 400)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()

        if error:
            html = f"""<!DOCTYPE html>
<html>
<head><title>Swivel - Sign-In Failed</title></head>
<body style="font-family: system-ui, sans-serif; text-align: center; padding: 50px;">
  <h2 style="color: #e53e3e;">Google Sign-In Failed</h2>
  <p>Error: {error}</p>
  <p>You can close this window and return to the terminal.</p>
</body>
</html>"""
        elif received_state != expected_state:
            html = """<!DOCTYPE html>
<html>
<head><title>Swivel - Verification Error</title></head>
<body style="font-family: system-ui, sans-serif; text-align: center; padding: 50px;">
  <h2 style="color: #e53e3e;">State Verification Mismatch</h2>
  <p>The state parameter did not match. Please return to the terminal and retry.</p>
</body>
</html>"""
        else:
            html = """<!DOCTYPE html>
<html>
<head><title>Swivel - Sign-In Complete</title></head>
<body style="font-family: system-ui, sans-serif; text-align: center; padding: 50px;">
  <h2 style="color: #38a169;">Sign-In Complete</h2>
  <p>Your Google account has been connected to Swivel.</p>
  <p>You can close this tab and return to the terminal.</p>
</body>
</html>"""

        self.wfile.write(html.encode("utf-8"))


def run_signin(
    inbox_email: Optional[str] = None,
    client_id: Optional[str] = None,
    client_secret: Optional[str] = None,
    open_browser: bool = True,
    timeout: int = 120,
    transport: Optional[HttpTransport] = None,
) -> Dict[str, Any]:
    """Runs local PKCE OAuth sign-in flow via loopback server, opening browser and waiting for callback."""
    from src.oauth_client import client_credentials, oauth_configured

    if not client_id or not client_secret:
        cid, csec = client_credentials()
        client_id = client_id or cid
        client_secret = client_secret or csec

    if not client_id or not client_secret:
        raise ValueError("Google OAuth client credentials are not configured.")

    verifier, challenge = generate_pkce_pair()
    state = secrets.token_urlsafe(32)

    # Start loopback HTTP server on random ephemeral port
    server = http.server.HTTPServer(("127.0.0.1", 0), _OAuthCallbackHandler)
    server.timeout = timeout
    server.expected_state = state
    server.callback_params = {}

    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/oauth2callback"

    auth_url = build_authorize_url(
        client_id=client_id,
        redirect_uri=redirect_uri,
        state=state,
        code_challenge=challenge,
        login_hint=inbox_email,
    )

    print("\n   Opening browser for Google Sign-In...")
    print(f"   If your browser doesn't open automatically, visit:\n   {auth_url}\n")

    if open_browser:
        try:
            webbrowser.open(auth_url)
        except Exception:
            pass

    try:
        server.handle_request()
    finally:
        server.server_close()

    params = server.callback_params
    if not params:
        raise RuntimeError("Google Sign-In timed out waiting for browser authorization.")

    if "error" in params:
        raise RuntimeError(f"Google Sign-In was rejected or cancelled ({params['error']}).")

    if params.get("state") != state:
        raise RuntimeError("Google Sign-In failed security check: state mismatch.")

    code = params.get("code")
    if not code:
        raise RuntimeError("Google Sign-In response did not contain an authorization code.")

    tokens = exchange_code(
        client_id=client_id,
        client_secret=client_secret,
        code=code,
        redirect_uri=redirect_uri,
        code_verifier=verifier,
        transport=transport,
    )

    return tokens

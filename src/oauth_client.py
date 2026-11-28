"""Swivel Google OAuth Client identity configuration."""
import os
from typing import Tuple

# Default client identity constants (Desktop-app client).
# Placeholders: filled from the Swivel Google Cloud project.
CLIENT_ID: str = ""
CLIENT_SECRET: str = ""

def client_credentials() -> Tuple[str, str]:
    """Returns (client_id, client_secret) from environment variables if set, else constants."""
    cid = os.getenv("SWIVEL_OAUTH_CLIENT_ID", "").strip() or CLIENT_ID.strip()
    csec = os.getenv("SWIVEL_OAUTH_CLIENT_SECRET", "").strip() or CLIENT_SECRET.strip()
    return cid, csec

def oauth_configured() -> bool:
    """Returns True only when both CLIENT_ID and CLIENT_SECRET are non-empty."""
    cid, csec = client_credentials()
    return bool(cid and csec)

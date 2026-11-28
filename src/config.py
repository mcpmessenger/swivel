"""Swivel Configuration Manager: loads, saves, and redacts persistent local credentials."""
import os
import json
from typing import Dict, Any

def config_dir() -> str:
    """Returns the config directory: env SWIVEL_HOME if set, else ~/.swivel."""
    swivel_home = os.getenv("SWIVEL_HOME")
    if swivel_home:
        return os.path.abspath(swivel_home)
    return os.path.expanduser("~/.swivel")

def config_path() -> str:
    """Returns the full path to config.json."""
    return os.path.join(config_dir(), "config.json")

def load_config() -> Dict[str, Any]:
    """Returns the parsed JSON dict, or {} if no file exists. Never raises on a missing file."""
    path = config_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}

def save_config(cfg: Dict[str, Any]) -> str:
    """Writes JSON with owner-only permissions (0600 where OS supports), creating directory if needed."""
    directory = config_dir()
    os.makedirs(directory, exist_ok=True)
    path = config_path()
    
    data = json.dumps(cfg, indent=2)
    with open(path, "w", encoding="utf-8") as f:
        f.write(data)

    # Set owner-only permissions (0600) where OS supports it
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass

    return path

def redacted(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Returns a copy safe to print — password and API key replaced with '(saved)' or '(not set)'.
    Nothing anywhere in this build ever prints a secret value, including in errors and test output.
    """
    out: Dict[str, Any] = {}
    for k, v in (cfg or {}).items():
        k_low = k.lower()
        if any(secret_term in k_low for secret_term in ("password", "api_key", "secret", "token")):
            out[k] = "(saved)" if bool(v) else "(not set)"
        else:
            out[k] = v

    # Ensure canonical security fields are always represented in redacted view
    if "imap_password" not in out:
        out["imap_password"] = "(not set)"
    if "gemini_api_key" not in out:
        out["gemini_api_key"] = "(not set)"
    if "oauth_refresh_token" not in out:
        out["oauth_refresh_token"] = "(not set)"

    return out

"""Keep credentials out of prompts, settings, subprocess arguments and MCP traffic."""

from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from .catalog import CLOUD

SCOPES = {key: f"https://www.googleapis.com/auth/{key}.readonly" for key in ("gmail", "drive")}
TOKEN_URI = "https://oauth2.googleapis.com/token"
PROJECT = sha256(str(Path(__file__).resolve().parents[2]).casefold().encode()).hexdigest()[:16]


def _target(server):
    if server not in CLOUD and server not in {"ai-openai", "ai-gemini"}:
        raise ValueError("Unknown cloud connection.")
    return f"AutoPilotAI/{PROJECT}/{server}"


def vault(server, action="read", value=None):
    """Use a Windows per-user generic credential distinct for each project and service."""
    target = _target(server)
    if sys.platform != "win32":
        if action == "read":
            return None
        raise ValueError("Saving account access requires Windows Credential Manager.")
    try:
        import win32cred as cred
        if action == "save":
            blob = json.dumps(value, separators=(",", ":"))
            cred.CredWrite({"Type": cred.CRED_TYPE_GENERIC, "TargetName": target,
                            "CredentialBlob": blob, "UserName": "AutoPilot",
                            "Persist": cred.CRED_PERSIST_LOCAL_MACHINE}, 0)
        elif action == "delete":
            cred.CredDelete(target, cred.CRED_TYPE_GENERIC, 0)
        else:
            return json.loads(cred.CredRead(target, cred.CRED_TYPE_GENERIC, 0)["CredentialBlob"])
    except Exception as exc:
        if getattr(exc, "winerror", None) == 1168 and action != "save":
            return None
        raise ValueError("Cannot access Windows Credential Manager. Check your Windows session.") from None


def authorize_account(server, data):
    if server == "github":
        token = data.get("token")
        if not isinstance(token, str) or not re.fullmatch(r"github_pat_[A-Za-z0-9_]{30,240}", token):
            raise ValueError("Use a fine-grained GitHub personal access token.")
        return {"token": token}

    # Only use the client ID and secret. A supplied JSON file cannot select endpoints.
    client = data.get("installed")
    if not isinstance(client, dict):
        raise ValueError("Choose the downloaded Google Desktop app OAuth client JSON.")
    identity = client.get("client_id")
    secret = client.get("client_secret")
    if (not isinstance(identity, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,200}\.apps\.googleusercontent\.com", identity)
            or not isinstance(secret, str) or not re.fullmatch(r"[A-Za-z0-9_-]{5,200}", secret)):
        raise ValueError("Invalid Google Desktop app client details.")
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow

        config = {"client_id": identity, "client_secret": secret, "token_uri": TOKEN_URI,
                  "auth_uri": "https://accounts.google.com/o/oauth2/v2/auth"}
        flow = InstalledAppFlow.from_client_config({"installed": config}, [SCOPES[server]],
                                                   autogenerate_code_verifier=True)
        credentials = flow.run_local_server(
            host="127.0.0.1", port=0, timeout_seconds=120, prompt="consent",
            authorization_prompt_message=None, success_message="Return to AutoPilot to check your connection.")
        if not credentials.refresh_token:
            raise ValueError
        return {"client_id": identity, "client_secret": secret, "refresh_token": credentials.refresh_token}
    except Exception:
        raise ValueError("Google sign-in was cancelled or failed. Check the Desktop client, consent and API access.") from None


class Access:
    """Read the vault on each operation so an existing CLI session observes sign-out."""

    def __init__(self, server):
        self.server = server
        self.saved = self.credentials = None

    def token(self):
        saved = vault(self.server)
        if self.server == "github":
            return saved["token"] if saved else None
        if not saved:
            self.saved = self.credentials = None
            raise ValueError("Sign in first.")
        if saved != self.saved:
            from google.oauth2.credentials import Credentials

            self.credentials = Credentials(None, token_uri=TOKEN_URI,
                                           scopes=[SCOPES[self.server]], **saved)
            self.saved = saved
        if not self.credentials.valid:
            from google.auth.transport.requests import Request

            request = Request()
            self.credentials.refresh(lambda **kw: request(**{**kw, "timeout": 8}))
        return self.credentials.token

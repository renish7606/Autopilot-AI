"""User-controlled local MCP configuration, permissions and lifecycle."""

import atexit
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
from threading import RLock
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from .catalog import CLOUD, SERVERS, TOOLS
from . import cloud_auth
from .client import Connection, ConnectionErrorMCP, ROOT
from .git_reader import repository
from ..browser import _validate_public_url
from ..policy import PathPolicy


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool = False
    allowed_tools: list[str] = Field(default_factory=list, max_length=16)
    repository: str = Field(default="", max_length=1024)


@dataclass(frozen=True)
class Authorization:
    root: str = ""
    target: Path | None = None
    source: Path | None = None


class Manager:
    def __init__(self, directory: Path):
        self.directory = directory
        self.connections = {name: Connection(name) for name in SERVERS}
        self.locks = {name: RLock() for name in SERVERS}
        self.logs = {name: deque(maxlen=20) for name in SERVERS}
        self.errors = {}

    def _log(self, server, event):
        self.logs[server].appendleft({"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event})

    def _file(self, server):
        if server not in SERVERS:
            raise ValueError("Unknown MCP server.")
        return self.directory / (server + ".json")

    def settings(self, server):
        file = self._file(server)
        try:
            return Settings.model_validate_json(file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return Settings()
        except (ValueError, OSError) as exc:
            raise ValueError("Cannot read MCP settings. Save new permissions to repair them.") from exc

    def configure(self, server: str, settings: Settings, policy: PathPolicy | None):
        file = self._file(server)
        if any(t not in TOOLS or TOOLS[t].server != server for t in settings.allowed_tools):
            raise ValueError("Choose only tools from the server's trusted catalog.")
        if settings.enabled:
            self.require_account(server)
        if settings.enabled and not settings.allowed_tools:
            raise ValueError("Select at least one tool to enable this connection.")
        if server != "git" and settings.repository:
            raise ValueError("Only Git accepts a repository.")
        if server == "git" and settings.enabled and settings.repository:
            if policy is None:
                raise ValueError("Cannot verify the repository without approved folders.")
            repository(policy, settings.repository)
        with self.locks[server]:
            file.parent.mkdir(parents=True, exist_ok=True)
            temp = file.with_suffix("." + uuid4().hex + ".tmp")
            try:
                temp.write_text(settings.model_dump_json(indent=2), encoding="utf-8")
                os.replace(temp, file)
            finally:
                temp.unlink(missing_ok=True)
            self.connections[server].close()
            self.errors.pop(server, None)
            self._log(server, "Permissions saved" if settings.enabled else "Disabled")

    def set_account(self, server, data):
        if server not in CLOUD:
            raise ValueError("Unknown cloud service.")
        with self.locks[server]:
            credentials = cloud_auth.authorize_account(server, data) if data is not None else None
            self.connections[server].close()
            if credentials is None:
                self.configure(server, Settings(), None)
                cloud_auth.vault(server, "delete")
            else:
                cloud_auth.vault(server, "save", credentials)
            self.errors.pop(server, None)
            self._log(server, "Account saved" if credentials else "Account removed")

    @staticmethod
    def require_account(server):
        if server in {"gmail", "drive"} and not cloud_auth.vault(server):
            raise ValueError(f"Sign in to {CLOUD[server]} in MCP connections first.")

    def describe(self, server):
        conn = self.connections[server]
        error = self.errors.get(server)
        try:
            settings = self.settings(server)
            signed_in = server in CLOUD and bool(cloud_auth.vault(server))
        except ValueError as exc:
            signed_in = False
            settings, error = Settings(), str(exc)
        status = "disabled" if not settings.enabled else "error" if error else "connected" if conn.connected else "ready"
        return {"id": server, "signed_in": signed_in, "name": SERVERS[server], **settings.model_dump(), "status": status,
                "error": error, "logs": list(self.logs[server]), "idle_seconds": conn.idle_seconds,
                "tools": [{"name": name, "description": spec.description, "example": spec.example,
                           "approval": spec.approval, "discovered": name.removeprefix("mcp_") in conn.catalog}
                          for name, spec in TOOLS.items() if spec.server == server]}

    def check_permission(self, name):
        spec = TOOLS[name]
        settings = self.settings(spec.server)
        if not settings.enabled or name not in settings.allowed_tools:
            action = "Save permissions" if settings.enabled else "Enable connection"
            raise ValueError(f"Open MCP connections → {SERVERS[spec.server]}, select “{spec.description}” "
                             f"and click “{action}”. Then retry your request.")
        return settings

    def authorize(self, policy, name, arguments, *, published=False) -> Authorization:
        spec = TOOLS[name]
        settings = self.check_permission(name)
        if spec.server in CLOUD:
            self.require_account(spec.server)
            if spec.server == "github" and arguments["repo"].split("/")[-1] in {".", ".."}:
                raise ValueError("Supply a GitHub owner/repository name.")
            return Authorization()
        if spec.server == "git":
            return Authorization(str(repository(policy, settings.repository)))
        if spec.server == "office":
            from .office import prepare
            root, target, source = prepare(policy, name, arguments, published=published)
            return Authorization(str(root), target, source)
        if spec.server == "windows":
            from .windows import available, bind_window
            available()
            if spec.approval:
                bind_window(arguments)
            return Authorization()
        _validate_public_url(arguments["url"])
        return Authorization()

    def invoke(self, policy, name, arguments, *, approved=False):
        spec = TOOLS[name]
        if spec.approval and not approved:
            raise ValueError("Review this MCP action before allowing it.")
        args = spec.schema.model_validate(arguments).model_dump()
        with self.locks[spec.server]:
            root = self.authorize(policy, name, args).root
            return self._call(spec.server, root, name, args)

    def test(self, server, policy):
        with self.locks[server]:
            settings = self.settings(server)
            if not settings.enabled:
                raise ValueError("Enable the connection before testing it.")
            self.require_account(server)
            root = ""
            if server == "git":
                try:
                    root = str(repository(policy, settings.repository))
                    if not shutil.which("git"):
                        raise ValueError("Git is unavailable. Install Git for Windows.")
                except (OSError, RuntimeError, ValueError) as exc:
                    self.errors[server] = str(exc)
                    self._log(server, "Repository check failed")
                    raise
            if server == "office":
                root = str(policy.approved_root)
            if server == "windows":
                from .windows import available
                available()
            return self._call(server, root, None, {})

    def _call(self, server, root, tool, args):
        action = tool or "Connection test"
        try:
            data = self.connections[server].call(root, tool, args)
        except ConnectionErrorMCP as exc:
            self.errors[server] = str(exc)
            self._log(server, action + " failed")
            raise
        self.errors.pop(server, None)
        self._log(server, action + (" returned a result" if tool else " succeeded"))
        return data

    def close(self):
        for connection in self.connections.values():
            connection.close()


manager = Manager(ROOT / "data" / "mcp")
atexit.register(manager.close)

"""A single SDK session per server. Its stdio contexts live in one async task."""

import asyncio
from concurrent.futures import Future, TimeoutError as FutureTimeout
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
from threading import RLock, Thread, Timer, current_thread

from .catalog import CLOUD, TOOLS

ROOT = Path(__file__).resolve().parents[2]


class ConnectionErrorMCP(RuntimeError):
    pass


class Connection:
    def __init__(self, server: str, idle_seconds: float = 120):
        self.server = server
        self.idle_seconds = idle_seconds
        self.lock = RLock()
        self.thread = None
        self.timer = None
        self.catalog = []
        self.repository = ""
        self.connected = False

    def _parameters(self):
        from mcp import StdioServerParameters

        args = ["-B", "-m", "autopilot_ai.connectors.server", self.server]
        if self.server in {"git", "office"}:
            args.append(self.repository)
        env = {"PYTHONUTF8": "1", "PLAYWRIGHT_BROWSERS_PATH": os.environ.get(
            "PLAYWRIGHT_BROWSERS_PATH", str(ROOT / "down" / "playwright-browsers"))}
        if self.server == "office":
            env["OPENBLAS_NUM_THREADS"] = "1"
        return StdioServerParameters(command=sys.executable, args=args, cwd=ROOT, env=env)

    async def _serve(self, ready: Future):
        from mcp import ClientSession
        from mcp.client.stdio import stdio_client

        self.loop = asyncio.get_running_loop()
        self.stop = asyncio.Event()
        with open(os.devnull, "w") as log:
            async with stdio_client(self._parameters(), errlog=log) as streams:
                async with ClientSession(*streams, read_timeout_seconds=timedelta(seconds=35)) as session:
                    await asyncio.wait_for(session.initialize(), 20)
                    listing = await asyncio.wait_for(session.list_tools(), 8)
                    allowed = {name.removeprefix("mcp_"): spec for name, spec in TOOLS.items()
                               if spec.server == self.server}
                    discovered = {tool.name: tool for tool in listing.tools}
                    if not allowed.keys() <= discovered.keys():
                        raise ConnectionErrorMCP("Server is missing a required tool.")
                    for name, spec in allowed.items():
                        fields = discovered[name].inputSchema.get("properties", {})
                        if set(fields) != set(spec.schema.model_fields):
                            raise ConnectionErrorMCP("Tool arguments do not match the trusted catalog.")
                    if ready.cancelled():
                        return
                    self.catalog = sorted(allowed)
                    self.session = session
                    self.connected = True
                    ready.set_result(True)
                    await self.stop.wait()

    def _run(self, ready):
        try:
            asyncio.run(self._serve(ready))
        except Exception as exc:
            if not ready.done():
                ready.set_exception(exc)
        finally:
            self.connected = False

    async def _request(self, tool, arguments):
        if tool is None:
            await self.session.send_ping()
            if self.server not in CLOUD:
                return {"tools": self.catalog}
        name = tool.removeprefix("mcp_") if tool else "cloud_probe"
        if tool and name not in self.catalog:
            raise ConnectionErrorMCP("The requested tool was not discovered.")
        reply = await self.session.call_tool(name, arguments)
        if reply.isError:
            hints = {
                "git": "Check the repository, permissions and commit history.",
                "playwright": "Check the page and exact label.",
                "office": "Check that the Office file is readable, supported and not encrypted. Check the destination before retrying.",
                "windows": "Check the exact title, control and current window state. Windows may restrict focus changes.",
            }
            raise ConnectionErrorMCP(hints.get(self.server, "The cloud provider did not complete this request."))
        data = reply.structuredContent
        if not isinstance(data, dict) or len(json.dumps(data, ensure_ascii=False).encode()) > 128000:
            raise ConnectionErrorMCP("Invalid or oversized MCP result.")
        if self.server in CLOUD:
            from .cloud import ERRORS
            if "error" in data:
                raise ConnectionErrorMCP(ERRORS.get(data["error"], ERRORS["network"]))
            if not tool:
                if data != {"ok": True}:
                    raise ConnectionErrorMCP("Cloud connection test failed.")
                return {"tools": self.catalog}
        return data

    def call(self, repository="", tool=None, arguments=None):
        with self.lock:
            if self.timer:
                self.timer.cancel()
            try:
                if not self.connected or repository != self.repository:
                    self.close()
                    if self.thread and self.thread.is_alive():
                        raise ConnectionErrorMCP("The previous MCP process is still stopping. Try again shortly.")
                    self.repository = repository
                    ready = Future()
                    self.thread = Thread(target=self._run, args=(ready,), daemon=True, name="mcp-" + self.server)
                    self.thread.start()
                    try:
                        ready.result(timeout=40)
                    except FutureTimeout:
                        ready.cancel()
                        raise
                request = asyncio.run_coroutine_threadsafe(self._request(tool, arguments or {}), self.loop)
                result = request.result(timeout=38)
            except Exception as exc:
                self.close()
                if isinstance(exc, ConnectionErrorMCP):
                    raise
                hint = {"git": "Git", "playwright": "Playwright Chromium", "windows": "pywin32",
                        "office": "Office document libraries"}.get(self.server, "cloud connector")
                raise ConnectionErrorMCP(f"Connection failed or timed out. Check the MCP SDK and {hint} installation.") from exc
            self.timer = Timer(self.idle_seconds, self._expire, args=(self.thread,))
            self.timer.daemon = True
            self.timer.start()
            return result

    def _expire(self, thread):
        with self.lock:
            if self.thread is thread and self.timer is current_thread():
                self.close()

    def close(self):
        with self.lock:
            if self.timer:
                self.timer.cancel()
                self.timer = None
            if self.thread and self.thread.is_alive():
                try:
                    self.loop.call_soon_threadsafe(self.stop.set)
                except (AttributeError, RuntimeError):
                    pass
                self.thread.join(timeout=6)
            self.connected = False
            self.catalog = []

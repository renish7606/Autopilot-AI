"""Measure a built dashboard on loopback with disposable sessions and no provider calls."""

import os
from pathlib import Path
import socket
from statistics import median
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter, sleep
from unittest.mock import patch

import uvicorn
from fastapi.staticfiles import StaticFiles
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from autopilot_ai.connectors.client import Connection
from autopilot_ai.memory import TaskMemory
from autopilot_ai.web import server


def measure(root):
    server.DEFAULT_WORKSPACE = root
    server._memory = TaskMemory(root / "test.db")
    server.load_approved_dirs = lambda: []
    server.credentials.describe = lambda name: {"id": name, "configured": False, "model": ""}
    server._model_status = lambda: {"model": "fixture", "ollama_available": False, "model_ready": False}
    server.app.mount("/", StaticFiles(directory=ROOT / "frontend/dist", html=True))
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / "down/playwright-browsers"))
    planning, startup, response, requests = [], [], [], []
    from autopilot_ai.tools import ToolRegistry
    original = ToolRegistry.execute
    run = server.run_goal

    def timed_goal(*args, **kwargs):
        start = perf_counter()
        def execute(*a, **kw):
            planning.append((perf_counter()-start)*1000)
            return original(*a, **kw)
        with patch.object(ToolRegistry, "execute", execute):
            return run(*args, **kwargs)

    with socket.socket() as sock, sync_playwright() as playwright:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server._ALLOWED_ORIGINS = {url}
        server.run_goal = timed_goal
        service = uvicorn.Server(uvicorn.Config(server.app, log_level="error"))
        thread = Thread(target=service.run, kwargs={"sockets":[sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if service.started:
                    break
                sleep(.05)
            start = perf_counter()
            browser = playwright.chromium.launch(headless=True)
            print("Chromium launch ms", round((perf_counter()-start)*1000))
            for _ in range(5):
                page = browser.new_page()
                page.add_init_script("""
                    window.WebSocket = class extends WebSocket {
                        constructor(...args) { super(...args); window.agentSocket = this; }
                    };
                """)
                calls = []
                page.on("request", lambda req: calls.append(req.url) if "/api/" in req.url else None)
                start = perf_counter()
                page.goto(url)
                page.get_by_text("Connected", exact=True).wait_for()
                startup.append((perf_counter()-start)*1000)
                box = page.get_by_label("What should I do?")
                box.fill("List files in workspace")
                start = perf_counter()
                box.press("Enter")
                page.get_by_text("Task finished", exact=True).wait_for()
                response.append((perf_counter()-start)*1000)
                page.wait_for_load_state("networkidle")
                requests.append(len(calls))
                page.evaluate("""() => new Promise(resolve => {
                    const socket = window.agentSocket;
                    if (socket.readyState === WebSocket.CLOSED) return resolve();
                    socket.addEventListener("close", resolve, {once:true});
                    socket.close();
                })""")
                page.close()
            browser.close()
        finally:
            service.should_exit = True
            thread.join(5)
    print("Five-run medians", {name:round(median(values),2) for name,values in
          [("dashboard_ms",startup),("first_result_ms",response),("planning_ms",planning),("api_requests",requests)]})
    conn = Connection("office")
    try:
        for name in ("Office MCP cold", "Office MCP reused"):
            start = perf_counter()
            conn.call(str(root),None,{})
            print(name, "ms", round((perf_counter()-start)*1000,2))
    finally:
        conn.close()


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        measure(Path(temp))

"""First run and upgrade using only the standard library before venv setup."""

import argparse
from datetime import datetime
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser


ROOT = Path(__file__).resolve().parents[1]


def backup(root):
    db = root / "data/autopilot_memory.db"
    if not db.is_file():
        return None
    dest = db.parent / "backups" / datetime.now().strftime("history-%Y%m%d-%H%M%S-%f.db")
    dest.parent.mkdir(exist_ok=True)
    from contextlib import closing
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as source, \
            closing(sqlite3.connect(dest)) as target:
        source.backup(target)
        if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise RuntimeError("History backup failed. Check the database before upgrading.")
    print("History backup:", dest)
    return dest


def prepare(root, upgrade=False):
    python = root / ".venv/Scripts/python.exe"
    ui = root / "frontend"
    fresh = not python.is_file()
    packages = upgrade or fresh or subprocess.run(
        [str(python), "-B", "-c",
         "from importlib.util import find_spec; import sys; "
         "sys.exit(any(find_spec(n) is None for n in "
         "'fastapi uvicorn pydantic httpx playwright mcp openai google.genai win32api pypdf'.split()))"],
        cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ).returncode != 0
    build = upgrade or not (ui / "dist/index.html").is_file()
    if build or packages:
        npm = shutil.which("npm.cmd")
        if build and not npm:
            raise RuntimeError("Install Node.js with npm, then start AutoPilot again.")
        if input("Install or refresh project dependencies and dashboard as needed? Downloads may be required [y/N] ").strip().lower() != "y":
            raise RuntimeError("Setup cancelled.")
        backup(root)
        if fresh:
            subprocess.run([sys.executable, "-m", "venv", str(root / ".venv")], check=True)
        if packages:
            subprocess.run([str(python), "-m", "pip", "install", "-r", "requirements.txt",
                            "--cache-dir", "down/pip-cache"], cwd=root, check=True)
        if build:
            subprocess.run([npm, "ci", "--cache", str(root / "down/npm-cache")], cwd=ui, check=True)
            subprocess.run([npm, "run", "build"], cwd=ui, check=True)
        if input("Install optional Chromium for browser tasks? [y/N] ").strip().lower() == "y":
            subprocess.run([str(python), "-m", "playwright", "install", "chromium"], cwd=root, check=True)
    for folder in ("workspace", "data"):
        (root / folder).mkdir(exist_ok=True)
    return python


def open_dashboard():
    url = "http://127.0.0.1:8000/"
    local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(60):
        try:
            with local.open(url + "api/readiness", timeout=1) as response:
                if b'"checks"' in response.read(8192):
                    webbrowser.open(url)
                    return
        except OSError:
            pass
        time.sleep(.5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--upgrade", action="store_true")
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    if sys.version_info < (3, 10):
        raise RuntimeError("Install Python 3.10 or later.")
    with socket.socket() as probe:
        if not args.prepare_only and probe.connect_ex(("127.0.0.1", 8000)) == 0:
            raise RuntimeError("Port 8000 is in use. Close the previous server first.")
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / "down/playwright-browsers"))
    python = prepare(ROOT, args.upgrade)
    if args.prepare_only:
        print("Setup complete.")
        return 0
    threading.Thread(target=open_dashboard, daemon=True).start()
    return subprocess.call([str(python), "-B", "-m", "autopilot_ai.web"], cwd=ROOT)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, sqlite3.Error, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))

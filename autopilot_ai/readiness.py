"""Cheap local checks for the dashboard. No installation or model calls."""

import os
from pathlib import Path
import sys


def checks(root: Path, workspace: Path):
    browser_dir = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", root / "down/playwright-browsers"))
    data = root / "data"
    checks = [
        ("Windows", sys.platform == "win32", False, "Use Windows 10 or 11 for desktop actions."),
        ("Python", sys.version_info >= (3, 10), False, "Install Python 3.10 or later and restart."),
        ("Dashboard", (root / "frontend/dist/index.html").is_file(), False,
         "Run Update AutoPilot.cmd to build the dashboard."),
        ("Local history", data.is_dir() and os.access(data, os.W_OK), False,
         "Use a project folder where your Windows account can write data."),
        ("Workspace", workspace.is_dir() and os.access(workspace, os.W_OK), False,
         "Create the workspace folder or grant your account write access."),
        ("Chromium", any(browser_dir.glob("chromium*/**/chrome.exe")), True,
         "Run Update AutoPilot.cmd and choose Chromium for browser tools."),
    ]
    return [dict(name=name, ready=ready, optional=optional, hint=hint)
            for name, ready, optional, hint in checks]

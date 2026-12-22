"""Opt-in MCP integration on a separate Win32 desktop. Never switch desktops."""

import os
from pathlib import Path
import subprocess
import sys
import traceback
from uuid import uuid4

import pytest


@pytest.mark.mcp_integration
@pytest.mark.skipif(sys.platform != "win32" or os.getenv("AUTOPILOT_RUN_PRIVATE_DESKTOP") != "1",
                    reason="enable the private Windows test desktop")
def test_private_windows_desktop(tmp_path):
    import pywintypes
    import win32con
    import win32event
    import win32process
    import win32service

    name = "AutoPilotTest" + uuid4().hex
    desktop = win32service.CreateDesktop(name, 0, win32con.MAXIMUM_ALLOWED, pywintypes.SECURITY_ATTRIBUTES())
    try:
        startup = win32process.STARTUPINFO()
        startup.lpDesktop = name
        command = subprocess.list2cmdline([sys.executable, "-B", "-c",
            "import runpy; runpy.run_path('tests/test_windows_desktop.py', run_name='__main__')", name, str(tmp_path)])
        process, thread, *_ = win32process.CreateProcess(
            sys.executable, command, None, None, False, win32con.CREATE_NO_WINDOW,
            None, str(Path(__file__).resolve().parents[1]), startup)
        thread.Close()
        try:
            if win32event.WaitForSingleObject(process, 75000) != 0:
                win32process.TerminateProcess(process, 1)
                pytest.fail("Private desktop test timed out")
            assert win32process.GetExitCodeProcess(process) == 0, (tmp_path / "error").read_text()
        finally:
            process.Close()
    finally:
        desktop.CloseDesktop()


def exercise(desktop, root):
    from threading import Event, Thread
    import win32api
    import win32con as con
    import win32gui
    import win32service
    from autopilot_ai.agent import run_goal
    from autopilot_ai.approvals import resume_preview
    from autopilot_ai.connectors import manager as runtime
    from autopilot_ai.connectors.catalog import TOOLS
    from autopilot_ai.policy import PathPolicy

    current = win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
    assert win32service.GetUserObjectInformation(current, con.UOI_NAME) == desktop
    ready = Event()
    handles = []

    def fixture():
        cls = win32gui.WNDCLASS()
        cls.hInstance = win32api.GetModuleHandle(None)
        cls.lpszClassName = desktop
        cls.lpfnWndProc = {con.WM_DESTROY: lambda *_: win32gui.PostQuitMessage(0)}
        win32gui.RegisterClass(cls)
        handle = win32gui.CreateWindow(desktop, desktop, con.WS_OVERLAPPEDWINDOW | con.WS_VISIBLE,
                                       0, 0, 400, 300, 0, 0, cls.hInstance, None)
        checkbox = win32gui.CreateWindow("Button", "Wrap text", con.WS_CHILD | con.WS_VISIBLE | con.BS_AUTOCHECKBOX,
                                         12, 12, 140, 28, handle, 100, cls.hInstance, None)
        handles.extend([handle, checkbox])
        ready.set()
        win32gui.PumpMessages()

    thread = Thread(target=fixture, daemon=True)
    thread.start()
    assert ready.wait(5)
    manager = runtime.manager = runtime.Manager(root / "config")
    try:
        tools = [name for name, spec in TOOLS.items() if spec.server == "windows"]
        manager.configure("windows", runtime.Settings(enabled=True, allowed_tools=tools), PathPolicy(root))
        # Ensure the MCP process also inherited the isolated desktop before listing anything.
        connection = manager.connections["windows"]
        params = connection._parameters()
        params.args = ["-B", "-c", "import win32service as w,win32con,win32api; "
                       "d=w.GetThreadDesktop(win32api.GetCurrentThreadId()); "
                       f"assert w.GetUserObjectInformation(d,win32con.UOI_NAME)=={desktop!r}; "
                       "from autopilot_ai.connectors.server import windows_server; windows_server().run(transport='stdio')"]
        connection._parameters = lambda: params
        for action in ("List open windows", f'Inspect window "{desktop}"', f'Check "Wrap text" in window "{desktop}"',
                       f'Uncheck "Wrap text" in window "{desktop}"', f'Minimize window "{desktop}"',
                       f'Restore window "{desktop}"', f'Maximize window "{desktop}"', f'Focus window "{desktop}"'):
            report = run_goal(action, root)
            if action.startswith(("List", "Inspect")):
                assert (desktop if action.startswith("List") else "Wrap text") in str(report), report
            else:
                assert report["status"] == "approval_required", report
                report = resume_preview(report, root, [])
            if action.startswith("Focus") and win32gui.GetForegroundWindow() != handles[0]:
                # Inactive desktops cannot usually acquire foreground focus.
                assert report["status"] == "failed" and "focus" in report["message"].lower(), report
                assert report["attempts"] == 1
                continue
            assert report["status"] == "completed", report
            if action.startswith(("Check", "Uncheck")):
                assert bool(win32gui.SendMessage(handles[1], con.BM_GETCHECK, 0, 0)) == action.startswith("Check")
    finally:
        manager.close()
        win32gui.PostMessage(handles[0], con.WM_CLOSE, 0, 0)
        thread.join(3)


if __name__ == "__main__":
    folder = Path(sys.argv[2])
    try:
        exercise(sys.argv[1], folder)
    except Exception:
        (folder / "error").write_text(traceback.format_exc())
        raise

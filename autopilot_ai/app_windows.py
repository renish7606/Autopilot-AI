"""Session-local launch references and a reviewed, unsaved Notepad insertion."""

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import time

from .connectors import windows
from .contracts import PlanStep

try:
    from pywintypes import error as WindowsError
except ImportError:
    WindowsError = OSError

WINDOW_ERRORS = (ValueError, OSError, WindowsError, ImportError)


class NoNotepad(ValueError):
    """No window to target for a new, explicitly named Notepad task."""


def _identity(pid):
    """Use process creation time as well as PID to detect PID reuse."""
    import win32api
    import win32process

    handle = win32api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    try:
        path = ctypes.create_unicode_buffer(32768)
        length = wintypes.DWORD(len(path))
        query = ctypes.windll.kernel32.QueryFullProcessImageNameW
        if not query(wintypes.HANDLE(int(handle)), 0, path, ctypes.byref(length)):
            raise ValueError("The app process is no longer available.")
        created = win32process.GetProcessTimes(handle)["CreationTime"].isoformat()
        return Path(path.value), created
    finally:
        handle.Close()


def restore_reference(value):
    if (isinstance(value, dict) and isinstance(value.get("name"), str)
            and re.fullmatch(r"[a-z0-9_. -]{1,100}", value["name"])
            and type(value.get("pid")) is int and 0 < value["pid"] < 2**32
            and isinstance(value.get("created"), str) and len(value["created"]) <= 64):
        ref = {key: value[key] for key in ("name", "pid", "created")}
        if "handle" in value:
            if type(value["handle"]) is not int or value["handle"] <= 0:
                return None
            ref["handle"] = value["handle"]
        return ref
    return None


def _notepads():
    gui = windows.available()
    return [w for w in windows.windows() if gui.GetClassName(w["handle"]) == "Notepad"]


def notepad_snapshot(*, include_tabs=False):
    """Record identities only. A launch may create a tab in an existing window."""
    try:
        before = {(w["pid"], w["handle"]): None for w in _notepads()}
        if include_tabs:
            for pid, handle in before:
                try:
                    path, created = _identity(pid)
                    if _trusted_notepad(path) and "windowsapps" in str(path).casefold():
                        ids, _ = _tab_ids(handle)
                        before[pid, handle] = (created, ids)
                except WINDOW_ERRORS:
                    continue  # Cannot prove a new tab appeared in this window.
        return before
    except WINDOW_ERRORS:
        return None


def launch_snapshot(app, *, include_tabs=False):
    name = _app_name(app)
    if name == "notepad":
        return notepad_snapshot(include_tabs=include_tabs)
    if name in _EXECUTABLES:
        try:
            return {(w["pid"], w["handle"]): None for w in windows.windows()}
        except WINDOW_ERRORS:
            return None
    return None


def bind_launch(output, before):
    """Require a new matching window or tab, including Windows launcher handoffs."""
    if before is None:
        return
    name = _app_name(output.get("app_name", ""))
    if name not in _EXECUTABLES:
        return
    deadline = time.monotonic() + 1.2
    try:
        while True:
            candidates = []
            for item in (_notepads() if name == "notepad" else windows.windows()):
                key = item["pid"], item["handle"]
                if key not in before:
                    try:
                        path, _ = _identity(item["pid"])
                    except WINDOW_ERRORS:
                        continue
                    if not matches_application(name, path):
                        continue
                    candidates.append((item, None))
                elif before[key]:
                    created, old = before[key]
                    ids, selected = _tab_ids(item["handle"])
                    if ids - old == {selected} and created == _identity(item["pid"])[1]:
                        candidates.append((item, list(selected)))
            if candidates or time.monotonic() >= deadline:
                break
            time.sleep(.1)
        if len(candidates) == 1:
            item, tab = candidates[0]
            path, created = _identity(item["pid"])
            if matches_application(name, path):
                output["window_ref"] = {"name":name, "pid":item["pid"],
                                        "handle":item["handle"], "created":created}
                if tab:
                    output["new_tab"] = tab
    except WINDOW_ERRORS:
        return


_EXECUTABLES = {"notepad": "notepad.exe", "calculator": "calculatorapp.exe",
                "chrome": "chrome.exe", "edge": "msedge.exe", "paint": "mspaint.exe",
                "explorer": "explorer.exe"}


def matches_application(name, path):
    return (Path(path).name.casefold() == _EXECUTABLES.get(name)
            and (name != "notepad" or _trusted_notepad(path)))


def _app_name(value):
    name = str(value).casefold().removesuffix(".exe")
    return {"google chrome": "chrome", "calc": "calculator", "msedge": "edge", "mspaint": "paint"}.get(name, name)


def launched(output):
    name = _app_name(output.get("app_name", ""))
    if name in _EXECUTABLES and (window := restore_reference(output.get("window_ref"))):
        if window["name"] == name and window.get("handle") and window["created"]:
            return window
    ref = restore_reference({"name": name, "pid": output.get("pid"), "created": ""})
    if ref and os.name == "nt":
        try:
            path, created = _identity(ref["pid"])
            if path.name.casefold() == Path(output.get("executable_path", "")).name.casefold():
                ref["created"] = created
        except WINDOW_ERRORS:
            pass  # Some Windows launchers hand off to a separate process.
    # A pre-existing instance with the same executable is not launch evidence.
    return ref


def remembered_window(ref):
    matches = [w for w in windows.windows() if _matches_reference(w, ref)]
    if (len(matches) != 1 or not ref["created"] or _identity(ref["pid"])[1] != ref["created"]):
        raise ValueError("The app I opened is no longer uniquely identifiable. Specify the exact window title.")
    return matches[0]


def _matches_reference(window, ref):
    return window["pid"] == ref["pid"] and ("handle" not in ref or window["handle"] == ref["handle"])


def _trusted_notepad(path):
    if path.name.casefold() != "notepad.exe":
        return False
    system = Path(os.environ["SystemRoot"])
    packages = Path(os.environ["ProgramFiles"]) / "WindowsApps"
    return (path.parent in (system, system / "System32", system / "SysWOW64")
            or (path.is_relative_to(packages)
                and path.relative_to(packages).parts[0].casefold().startswith("microsoft.windowsnotepad_")))


def _edit_control(handle, pid):
    import win32con as con
    import win32process
    gui = windows.available()
    editors = []

    def collect(child, _):
        if (gui.GetClassName(child).casefold() in {"edit", "richeditd2dpt", "richedit50w"}
                and gui.IsWindowVisible(child) and gui.IsWindowEnabled(child)
                and win32process.GetWindowThreadProcessId(child)[1] == pid):
            style = gui.GetWindowLong(child, con.GWL_STYLE)
            if style & con.ES_MULTILINE and not style & (con.ES_READONLY | con.ES_PASSWORD):
                editors.append(child)
        return True

    gui.EnumChildWindows(handle, collect, None)
    if len(editors) != 1:
        raise ValueError("Open one editable, blank tab in Notepad and try again.")
    return editors[0]


def _send(editor, message, size=0, buffer=None):
    # Target only the reviewed edit control. Never send global keys or use the clipboard.
    result = ctypes.c_size_t()
    ok = ctypes.windll.user32.SendMessageTimeoutW(
        wintypes.HWND(editor), message, wintypes.WPARAM(size), buffer,
        0x0002 | 0x0020, 1500, ctypes.byref(result))  # ABORTIFHUNG | ERRORONEXIT
    if not ok:
        raise ValueError("Notepad did not respond. Check the tab before trying again.")
    return result.value


def _tab_ids(handle):
    """Return UI Automation identities without reading any document contents."""
    try:
        import pythoncom
        pythoncom.CoInitialize()
        try:
            from pywinauto import Desktop
            wrapper = Desktop(backend="uia").window(handle=handle).wrapper_object()
            tabs = wrapper.descendants(control_type="TabItem")
            ids = [tuple(t.element_info.element.GetRuntimeId()) for t in tabs]
            selected = [key for key, t in zip(ids, tabs) if t.iface_selection_item.CurrentIsSelected]
            if len(selected) == 1 and all(ids) and len(set(ids)) == len(ids):
                return set(ids), selected[0]
        finally:
            pythoncom.CoUninitialize()
    except Exception as exc:
        raise ValueError("I couldn't verify the selected Notepad tab. Check the tab and try again.") from exc
    raise ValueError("Select one blank Notepad tab and try again.")


def _selected_tab(handle, path):
    """Modern Notepad can reuse the same editor HWND for different tabs."""
    if "windowsapps" in str(path).casefold():
        return list(_tab_ids(handle)[1])
    return None


def _target(ref):
    matches = _notepads()
    if not matches and not ref:
        raise NoNotepad("No Notepad window is open.")
    if ref and not ref["created"]:
        raise ValueError("I couldn't confirm the launched Notepad process. Use Forget context and specify Notepad again.")
    if ref:
        matches = [w for w in matches if _matches_reference(w, ref)]
    elif len(matches) > 1:
        # An explicit request without remembered context may use a single
        # blank editor. Never select among multiple eligible editors.
        matches = [w for w in matches if _trusted_notepad(_identity(w["pid"])[0])
                   and not _send(_edit_control(w["handle"], w["pid"]), 0x000E)]
    if len(matches) != 1:
        raise ValueError("I need one identifiable Notepad window. Open a blank tab in a single window and try again.")
    item = matches[0]
    path, created = _identity(item["pid"])
    if not _trusted_notepad(path) or (ref and ref["created"] and created != ref["created"]):
        raise ValueError("The Notepad process changed. Request a fresh preview.")
    tab = _selected_tab(item["handle"], path)
    editor = _edit_control(item["handle"], item["pid"])
    if _send(editor, 0x000E):  # WM_GETTEXTLENGTH
        raise ValueError("The Notepad tab already contains text. Open a blank tab to avoid overwriting your work.")
    return {"title": item["title"], "handle": item["handle"], "pid": item["pid"],
            "created": created, "editor": editor, **({"tab": tab} if tab else {})}


def valid_content(content):
    return (isinstance(content, str) and 0 < len(content) <= 6000 and content.strip()
            and not re.search(r"[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069\ud800-\udfff]", content))


def preview(goal, roots, content, ref=None, *, just_launched=False, offer_launch=None):
    result = {"goal": goal, "planner": "app_task", "approved_roots": roots}
    content = content.replace("\r\n", "\n")
    if not valid_content(content):
        return dict(result, status="denied", message="Choose a shorter plain-text draft without control characters.")
    deadline = time.monotonic() + (2 if just_launched else 0)
    while True:
        try:
            target = _target(ref)
            break
        except WINDOW_ERRORS as exc:
            if isinstance(exc, NoNotepad) and offer_launch:
                return after_launch(offer_launch(), content)
            if time.monotonic() >= deadline:
                return dict(result, status="clarification_required", question=str(exc))
            time.sleep(.15)
    step = PlanStep(step_id="insert", tool_name="notepad_insert",
                    description="Insert the preview into the blank Notepad tab. Leave it unsaved.",
                    arguments={**target, "content": content}, requires_approval=True, risk_level="medium",
                    expected_result="Read back the exact text from the reviewed editor.")
    return dict(result, status="approval_required", plan=step.model_dump(),
                message="Only this blank tab will be changed. AutoPilot will not save or close it.")


def insert(step):
    import win32con as con
    args = dict(step.arguments)
    content = args.pop("content", None)
    if not valid_content(content) or not step.requires_approval:
        raise ValueError("Invalid Notepad preview.")
    ref = restore_reference({"name": "notepad", **args})
    if not ref or not ref["created"] or _target(ref) != args:
        raise ValueError("The Notepad tab changed. Ask again for a fresh preview.")
    editor = args["editor"]
    text = ctypes.create_unicode_buffer(content.replace("\n", "\r\n"))
    _send(editor, con.EM_REPLACESEL, 1, text)
    # No retries after a mutation, even when read-back fails.
    buffer = ctypes.create_unicode_buffer(len(text) + 2)
    _send(editor, con.WM_GETTEXT, len(buffer), buffer)
    actual = buffer.value.replace("\r\n", "\n").replace("\r", "\n")
    if actual != content:
        raise ValueError("Could not verify the entire insertion. Check Notepad before retrying.")
    return {"characters": len(content), "saved": False}


def after_launch(report, content):
    """Carry the draft across a launch approval without executing it or replanning."""
    if report["status"] == "approval_required":
        report["notepad_draft"] = content
        report["message"] = "Open Notepad first. The text will need separate approval."
        return report
    if report["status"] != "completed":
        return report
    ref = launched(report["tool_result"]["output"])
    if not ref or not ref["created"]:
        return {"goal": report["goal"], "planner": "app_task", "steps": [report], "status": "partially_completed",
                "message": "I couldn't identify the new Notepad window. No text was inserted."}
    next_step = preview(report["goal"], report["approved_roots"], content, ref, just_launched=True)
    next_step["steps"] = [report]
    return next_step


def resume(preview_report, step):
    result = {"goal": preview_report["goal"], "planner": "app_task",
              "plan": step.model_dump(), "attempts": 1}
    try:
        output = insert(step)
    except WINDOW_ERRORS as exc:
        return dict(result, status="failed", message=str(exc), tool_result={"status":"error", "output":{}},
                    verification={"passed": False, "summary": str(exc)})
    return dict(result, status="completed", message="Inserted the text in Notepad and left it unsaved.",
                tool_result={"status": "success", "output": output},
                verification={"passed": True, "summary": "Read back the exact text from the reviewed Notepad tab."})

"""Bounded Windows desktop operations addressed by a unique top-level title."""

from collections import deque
import sys
import time


class WindowChoices(ValueError):
    """Distinct titles that can be selected before an action is previewed."""

    def __init__(self, titles):
        super().__init__("Which window do you mean?")
        self.titles = titles


def available():
    if sys.platform != "win32":
        raise ValueError("Windows MCP requires a Windows desktop and pywin32.")
    try:
        import win32gui
    except ImportError as exc:
        raise ValueError("Install pywin32 to use Windows MCP.") from exc
    return win32gui


def _window(handle):
    gui = available()
    import win32process

    if not gui.IsWindow(handle) or not gui.IsWindowVisible(handle) or gui.GetParent(handle):
        return None
    title = gui.GetWindowText(handle)
    if not title.strip() or len(title) > 512:
        return None
    _, pid = win32process.GetWindowThreadProcessId(handle)
    placement = gui.GetWindowPlacement(handle)[1]
    return {"handle": handle, "pid": pid, "title": title,
            "state": "minimized" if gui.IsIconic(handle) else "maximized" if placement == 3 else "restored"}


def windows(title=""):
    gui = available()
    matches = []

    def collect(handle, _):
        try:
            info = _window(handle)
            if info and (not title or info["title"] == title):
                matches.append(info)
        except gui.error:
            pass  # A window can disappear during enumeration.
        return True

    try:
        gui.EnumWindows(collect, None)
    except gui.error as exc:
        raise ValueError("Could not access the current Windows desktop.") from exc
    return sorted(matches, key=lambda item: (item["title"].casefold(), item["handle"]))


def bind_window(args):
    """Pin a review to one visible window, and reject a replacement on resume."""
    matches = windows(args["title"])
    if args["handle"] and args["pid"]:
        pinned = [w for w in matches if (w["handle"], w["pid"]) == (args["handle"], args["pid"])]
        if not pinned:
            raise ValueError("The reviewed window changed. Request a fresh preview.")
        matches = pinned
    if not matches and not args["handle"] and not args["pid"] and "action" in args:
        # Resolve an app nickname only before preview. Execution still requires
        # the exact reviewed title, handle and process.
        name = args["title"].strip().casefold()
        matches = [w for w in windows() if name and name in w["title"].casefold()]
        if len(matches) == 1:
            args["title"] = matches[0]["title"]
    if len(matches) > 1 and "action" in args and not args["handle"] and not args["pid"]:
        titles = [item["title"] for item in matches]
        if len(set(titles)) == len(titles) and all(
                not any(c in title for c in '"\r\n') and 0 < len(title) <= 512 for title in titles):
            raise WindowChoices(titles[:60])
    if len(matches) != 1:
        raise ValueError("Choose an exact, unique visible window title from List open windows.")
    target = matches[0]
    if (args["handle"] or args["pid"]) and (target["handle"], target["pid"]) != (args["handle"], args["pid"]):
        raise ValueError("The reviewed window changed. Request a fresh preview.")
    args.update(handle=target["handle"], pid=target["pid"])
    return target


def _controls(handle):
    """Read only UI Automation labels, never edit values or passwords."""
    from pywinauto import Desktop

    window = Desktop(backend="uia").window(handle=handle).wrapper_object()
    controls = []
    pending = deque(window.children()[:250])
    for index in range(250):
        if not pending:
            break
        item = pending.popleft()
        try:
            info = item.element_info
            kind = info.control_type
            if kind in {"Edit", "Document"} or info.element.CurrentIsPassword:
                continue
            label = info.name.strip()
            if label:
                controls.append({"type": kind, "label": label[:120]})
            if len(controls) == 60:
                break
            remaining = 249 - index - len(pending)
            if remaining > 0:
                pending.extend(item.children()[:remaining])
        except Exception:
            continue
    return controls


def _checkbox(handle, label):
    gui = available()
    import win32con as con
    found = []

    def collect(child, _):
        if (gui.IsWindowVisible(child) and gui.IsWindowEnabled(child)
                and gui.GetClassName(child).lower() == "button"
                and (gui.GetWindowLong(child, con.GWL_STYLE) & 15) == con.BS_AUTOCHECKBOX
                and gui.GetWindowText(child) == label):
            found.append(child)
        return True

    gui.EnumChildWindows(handle, collect, None)
    if len(found) != 1:
        raise ValueError("Choose a unique, visible, enabled standard Windows checkbox.")
    child = found[0]
    _, value = gui.SendMessageTimeout(child, con.BM_GETCHECK, 0, 0, con.SMTO_ABORTIFHUNG, 1000)
    return child, bool(value)


def matches_state(info, args):
    if "checked" in args:
        return _checkbox(info["handle"], args["label"])[1] == args["checked"]
    if args["action"] == "focus":
        return available().GetForegroundWindow() == info["handle"]
    return info["state"] == {"minimize": "minimized", "maximize": "maximized", "restore": "restored"}[args["action"]]


def execute_windows(name, args):
    gui = available()
    import win32con as con

    if name == "mcp_windows_list":
        items = windows()
        return {"windows": items[:60], "truncated": len(items) > 60,
                "text": "\n".join(f"{w['title']} ({w['state']})" for w in items[:60]) or "No open windows."}
    if name == "mcp_windows_inspect":
        target = bind_window({**args, "handle": 0, "pid": 0})
        controls = _controls(target["handle"])
        return {**target, "controls": controls, "text": "\n".join(
            f"{c['type']} · {c['label']}" for c in controls) or "No labeled controls found."}

    if not args.get("handle") or not args.get("pid"):
        raise ValueError("A reviewed window is required.")
    target = bind_window(args)
    handle = target["handle"]
    if name == "mcp_windows_check":
        child, checked = _checkbox(handle, args["label"])
        if checked != args["checked"]:
            gui.SendMessageTimeout(child, con.BM_CLICK, 0, 0, con.SMTO_ABORTIFHUNG, 1500)
        detail = ("Checked " if args["checked"] else "Unchecked ") + args["label"]
    elif name == "mcp_windows_state":
        action = args["action"]
        if action == "focus":
            if target["state"] == "minimized":
                gui.ShowWindow(handle, con.SW_RESTORE)
            if gui.GetForegroundWindow() != handle:
                gui.SetForegroundWindow(handle)
        else:
            gui.ShowWindow(handle, {"minimize": con.SW_MINIMIZE, "maximize": con.SW_MAXIMIZE,
                                    "restore": con.SW_RESTORE}[action])
        detail = {"minimize": "Minimized", "maximize": "Maximized", "restore": "Restored", "focus": "Focused"}[action]
    else:
        raise ValueError("Unknown window operation.")
    for _ in range(15):
        current = bind_window(args)
        if matches_state(current, args):
            return {**current, "text": f"{detail} · {args['title']}"}
        time.sleep(.05)
    raise ValueError("Windows did not confirm the requested state.")


def verify_windows(name, args, data):
    if name == "mcp_windows_list":
        fresh = windows()
        return data.get("windows") == fresh[:60] and data.get("truncated") == (len(fresh) > 60)
    if name == "mcp_windows_inspect":
        return execute_windows(name, args) == data
    current = bind_window(args)
    return all(data.get(k) == v for k, v in current.items()) and matches_state(current, args)

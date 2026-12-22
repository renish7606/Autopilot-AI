"""Phase 6.5 regression tests use disposable documents and explicit test targets."""

import os
from zipfile import ZipFile

import pytest

from autopilot_ai.agent import run_goal
from autopilot_ai.approvals import resume_preview
from autopilot_ai.cli import format_report
from autopilot_ai.connectors import manager as runtime, office, windows
from autopilot_ai.connectors.catalog import TOOLS
from autopilot_ai.connectors.manager import Manager, Settings
from autopilot_ai.conversation import ConversationSession
from autopilot_ai.memory import TaskMemory
from autopilot_ai.policy import PathPolicy
from autopilot_ai.tools import ToolRegistry


@pytest.fixture
def setup(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    root.mkdir()
    policy = PathPolicy(root)
    manager = Manager(tmp_path / "config")
    monkeypatch.setattr(runtime, "manager", manager)
    for server in ("office", "windows"):
        tools = [n for n, spec in TOOLS.items() if spec.server == server]
        manager.configure(server, Settings(enabled=True, allowed_tools=tools), policy)
    try:
        yield manager, policy, root
    finally:
        manager.close()


@pytest.mark.parametrize("goal", [
    "Create ../outside.docx with test", "Create bad.xlsx:stream.xlsx with Test",
    "Create missing/a.pptx with Test", "Create budget.xlsx with ,,,",
    "Create report.docx with test", "Append abc to report.docx as results.xlsx",
    "Set XFD99999 in input.xlsx to value as output.xlsx",
])
def test_office_invalid_paths_and_edits_do_not_start_server(setup, goal):
    manager, _, root = setup
    (root / "report.docx").write_bytes(b"existing")
    (root / "input.xlsx").write_bytes(b"existing")
    assert run_goal(goal, root)["status"] == "denied"
    assert (root / "report.docx").read_bytes() == b"existing"
    assert manager.connections["office"].thread is None


def test_never_overwrites_or_applies_stale_preview(setup):
    manager, policy, root = setup
    plan = run_goal("Create notes.docx with words", root)
    assert plan["status"] == "approval_required"
    assert plan["resolved_path"] == str(root / "notes.docx")
    assert not (root / "notes.docx").exists()
    assert ToolRegistry(policy).execute("mcp_word_write", plan["plan"]["arguments"]).status == "denied"
    (root / "notes.docx").write_bytes(b"mine")
    assert resume_preview(plan, root, [])["status"] == "denied"
    edit = run_goal("Append text to notes.docx as update.docx", root)
    assert edit["resolved_source"] == str(root / "notes.docx")
    (root / "notes.docx").write_bytes(b"yours")
    assert resume_preview(edit, root, [])["status"] == "denied"
    assert not (root / "update.docx").exists()
    assert not manager.connections["office"].connected


def test_revocation_and_secondary_roots(setup, tmp_path):
    manager, policy, root = setup
    other = tmp_path / "other"
    other.mkdir()
    assert run_goal(f'Create "{other / "private.xlsx"}" with abc', root, approved_dirs=[other])["status"] == "denied"
    plan = run_goal("Create plan.pptx with Agenda | Meeting", root)
    manager.configure("office", Settings(enabled=True, allowed_tools=["mcp_office_read"]), policy)
    assert resume_preview(plan, root, [])["status"] == "denied"
    assert not (root / "plan.pptx").exists()


def test_package_rejects_active_and_oversized_input(tmp_path):
    path = tmp_path / "bad.docx"
    with ZipFile(path, "w") as package:
        package.writestr("[Content_Types].xml", "<Types/>")
        package.writestr("word/vbaProject.bin", "bad")
    with pytest.raises(ValueError, match="active"):
        office.read_office(path)
    with path.open("wb") as file:
        file.truncate(office.MAX_BYTES + 1)
    with pytest.raises(ValueError, match="10 MB"):
        office.read_office(path)


def test_window_approval_binds_identity(setup, monkeypatch):
    manager, _, root = setup
    current = {"title": "Demo", "handle": 100, "pid": 11, "state": "restored"}
    monkeypatch.setattr(windows, "available", lambda: True)
    monkeypatch.setattr(windows, "windows", lambda title="": [current])
    preview = run_goal('Minimize window "Demo"', root)
    assert preview["status"] == "approval_required"
    assert preview["plan"]["arguments"]["pid"] == 11
    current["pid"] = 22
    assert resume_preview(preview, root, [])["status"] == "denied"
    monkeypatch.setattr(windows, "windows", lambda title="": [current, current])
    assert run_goal('Check "Example" in window "Demo"', root)["status"] == "denied"
    assert manager.connections["windows"].thread is None


def test_window_actions_once_and_verify_state(setup, monkeypatch):
    manager, _, root = setup
    current = {"title": "Editor", "handle": 101, "pid": 22, "state": "restored"}
    monkeypatch.setattr(windows, "available", lambda: True)
    monkeypatch.setattr(windows, "windows", lambda title="": [current])
    calls = []

    def execute(repo, tool, args):
        calls.append(tool)
        if len(calls) == 1:
            current["state"] = "minimized"
        return {**current, "text": "result"}

    monkeypatch.setattr(manager.connections["windows"], "call", execute)
    assert run_goal('Minimize window "Editor"', root, approved=True)["status"] == "completed"
    assert run_goal('Restore window "Editor"', root, approved=True)["status"] == "failed"
    assert calls == ["mcp_windows_state", "mcp_windows_state"]


@pytest.mark.mcp_integration
@pytest.mark.skipif(os.getenv("AUTOPILOT_RUN_MCP_INTEGRATION") != "1", reason="enable MCP stdio integration")
def test_live_office_roundtrip(setup, tmp_path):
    from openpyxl import load_workbook
    manager, policy, root = setup
    session = ConversationSession(TaskMemory(":memory:"))
    manager.test("office", policy)
    first = manager.connections["office"].thread
    cases = [
        ('Create Word document "status report.docx" with # Weekly review\nAll done', "status report.docx", "Weekly review"),
        ('Append Next week to "status report.docx" as revised.docx', "revised.docx", "Next week"),
        ('Create Excel budget.xlsx with Vendor,Amount; "Alpha, Inc.",24; Other,=1+2', "budget.xlsx", "Alpha, Inc."),
        ('Set cell B2 in budget.xlsx to 45 as fixed.xlsx', "fixed.xlsx", "45"),
        ('Append Travel,78 to fixed.xlsx as full.xlsx', "full.xlsx", "Travel"),
        ('Create PowerPoint plan.pptx with Project | Kickoff; Review | Testing', "plan.pptx", "Testing"),
        ('Append Finish | Ship to plan.pptx as final.pptx', "final.pptx", "Ship"),
    ]
    for goal, filename, expected in cases:
        preview = session.handle(goal, lambda text: run_goal(text, root))
        assert preview["status"] == "approval_required", preview
        assert not (root / filename).exists()
        result = session.record("approve", resume_preview(preview, root, []))
        assert result["status"] == "completed", result
        assert result["verification"]["passed"] and (root / filename).is_file()
        report = session.handle("Read it", lambda text: run_goal(text, root))
        assert report["verification"]["passed"], report
        assert expected in format_report(report)
        assert manager.connections["office"].thread is first
    book = load_workbook(root / "budget.xlsx")
    assert book.active["B2"].value == 24
    assert book.active["B3"].data_type == "s"
    assert load_workbook(root / "full.xlsx").active["B2"].value == 45
    extra = tmp_path / "external"
    extra.mkdir()
    (extra / "approved.docx").write_bytes((root / "revised.docx").read_bytes())
    goal = f'Read "{extra / "approved.docx"}"'
    assert run_goal(goal, root)["status"] == "denied"
    assert run_goal(goal, root, approved_dirs=[extra])["status"] == "completed"
    assert not list(root.glob("*.autopilot-tmp"))


def test_model_can_only_read_explicit_targets(setup):
    from autopilot_ai.langgraph_agent.tools_lc import make_tools
    manager, policy, root = setup

    def available(goal):
        return {t.name: t for t in make_tools(str(root), goal=goal, policy=policy) if t.name.startswith("mcp_")}

    assert not available("Explain Windows")
    assert set(available("List open windows and count them")) == {"mcp_windows_list"}
    tools = available('Compare window "Demo" with "Budget plan.xlsx" and notes.docx')
    assert set(tools) == {"mcp_windows_inspect", "mcp_office_read"}
    assert "denied" in tools["mcp_windows_inspect"].invoke({"title": "Other"})
    assert "denied" in tools["mcp_office_read"].invoke({"path": "plan.xlsx"})
    assert manager.connections["office"].thread is None
    assert manager.connections["windows"].thread is None


def test_focus_requires_foreground_confirmation(monkeypatch):
    class Desktop:
        current = 0

        @classmethod
        def GetForegroundWindow(cls):
            return cls.current

    monkeypatch.setattr(windows, "available", lambda: Desktop)
    target = {"handle": 101, "title": "Demo", "state": "restored", "pid": 22}
    args = {**target, "action": "focus"}
    monkeypatch.setattr(windows, "windows", lambda title: [target])
    assert not windows.verify_windows("mcp_windows_state", args, target)
    Desktop.current = 101
    assert windows.verify_windows("mcp_windows_state", args, target)


def test_large_sparse_workbook_and_bounded_preview(tmp_path):
    from openpyxl import Workbook

    path = tmp_path / "sparse.xlsx"
    doc = Workbook()
    doc.active["A1"] = "x" * 14000
    doc.active["IV10000"] = 5
    doc.save(path)
    output = office.read_office(path)
    assert output["truncated"] and len(output["text"]) == office.MAX_TEXT
    doc.active["IW10000"] = 6
    doc.save(path)
    with pytest.raises(ValueError, match="256 column"):
        office.read_office(path)

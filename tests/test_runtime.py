"""Cross-planner regression tests. No live model or desktop needed."""

import json
from unittest.mock import Mock

import pytest

from autopilot_ai import agent
from autopilot_ai.agent import run_goal
from autopilot_ai.conversation import ConversationSession
from autopilot_ai.memory import TaskMemory
from autopilot_ai.policy import command_risk


def test_auto_fast_path(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "plan_with_ollama", lambda *a: pytest.fail("model called"))
    (tmp_path / "one.txt").write_text("one")
    result = run_goal("Find text files", tmp_path, planner="auto")
    assert result["status"] == "completed"
    assert result["tool_result"]["output"]["count"] == 1
    for greeting in ("Hello", "What can you do?"):
        assert run_goal(greeting, tmp_path, planner="auto")["status"] == "answered"


def test_nested_copy_verifies_only_the_requested_subfolder(tmp_path):
    folder = tmp_path / "reports"
    folder.mkdir()
    (folder / "one.txt").write_text("payment")
    (tmp_path / "unrelated.txt").write_text("payment")
    goal = "Find text files in reports, check which ones mention payment, and copy them to selected"
    assert run_goal(goal, tmp_path)["status"] == "approval_required"
    assert run_goal(goal, tmp_path, approved=True)["status"] == "completed"
    assert (tmp_path / "selected" / "one.txt").read_text() == "payment"
    assert not (tmp_path / "selected" / "unrelated.txt").exists()


def test_graph_cannot_report_unperformed_action(tmp_path, monkeypatch):
    from langchain_core.messages import AIMessage
    from autopilot_ai.langgraph_agent import graph, runner

    model = Mock()
    model.invoke.return_value = {"messages": [AIMessage(content="Created it.")], "iterations": 1}
    monkeypatch.setattr(graph, "build_graph", lambda *a, **kw: model)
    monkeypatch.setattr(runner, "load_approved_dirs", lambda: [])
    report = runner.run_langgraph_goal("Create folder absent", tmp_path)
    assert report["status"] == "failed"
    assert "Created it" not in report["message"]


def test_graph_verifies_secondary_root(tmp_path, monkeypatch):
    from autopilot_ai.langgraph_agent import tools_lc
    primary, secondary = tmp_path / "primary", tmp_path / "other"
    primary.mkdir()
    secondary.mkdir()
    (primary / "x.txt").write_text("wrong")
    path = secondary / "x.txt"
    path.write_text("correct")
    monkeypatch.setattr(tools_lc, "load_approved_dirs", lambda: [secondary])
    tools = {t.name: t for t in tools_lc.make_tools(str(primary))}
    report = json.loads(tools["read_file_contents"].invoke({"path": str(path)}))
    assert report["verification"]["passed"]
    assert report["tool_result"]["output"]["content"] == "correct"


@pytest.mark.parametrize("command", [
    "echo hello & dir", "echo %PATH%", "dir ..", "dir > output.txt",
    "git status --help", "ipconfig /release", "echo text\nmore",
])
def test_commands_with_shell_syntax_or_unapproved_options_are_never_automatic(command):
    assert command_risk(command)[1]


@pytest.mark.parametrize(("start", "reply"), [
    ("Find files containing same.txt", "Read the second one"),
    ("Read same.txt", "2"),
])
def test_follow_up_read(tmp_path, start, reply):
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "same.txt").write_text(name)
    session = ConversationSession(TaskMemory(":memory:"))
    def run(goal):
        return run_goal(goal, tmp_path, planner="auto")
    session.handle(start, run)
    result = session.handle(reply, run)
    assert result["status"] == "completed"
    assert result["tool_result"]["output"]["content"] == "two"


def test_registry_refuses_unapproved_shell_command(tmp_path):
    from autopilot_ai.tools import ToolRegistry
    from autopilot_ai.policy import PathPolicy
    result = ToolRegistry(PathPolicy(tmp_path)).execute("run_command", {"command": "python --help"})
    assert result.status == "denied"
    assert result.error_code == "command_approval_required"


def test_approved_command_runs_only_after_review(tmp_path):
    from autopilot_ai.approvals import resume_preview
    preview = run_goal("Run command python --help", tmp_path)
    assert preview["status"] == "approval_required"
    report = resume_preview(preview, tmp_path, [])
    assert report["status"] == "completed"
    assert report["verification"]["passed"]


def test_selection_is_literal_even_when_filename_contains_then(tmp_path):
    file = tmp_path / "one then list files.txt"
    file.write_text("one")
    session = ConversationSession(TaskMemory(":memory:"))
    def run(goal):
        return run_goal(goal, tmp_path)
    session.handle("Find text files", run)
    assert session.handle("Read it", run)["tool_result"]["output"]["content"] == "one"


def test_interactive_approval_resumes_without_model(tmp_path, monkeypatch, capsys):
    from autopilot_ai import cli
    answers = iter(["Create folder first", "deny", "Create folder second", "approve", "quit"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr("sys.argv", ["autopilot", "--interactive", "--workspace", str(tmp_path)])
    monkeypatch.setattr(cli, "TaskMemory", lambda: TaskMemory(":memory:"))
    monkeypatch.setattr(cli, "load_approved_dirs", lambda: [])
    cli.main()
    assert "Approval declined" in capsys.readouterr().out
    assert not (tmp_path / "first").exists()
    assert (tmp_path / "second").is_dir()


def test_model_cannot_repeat_a_tool_or_succeed_with_unrelated_evidence(tmp_path, monkeypatch):
    from langchain_core.messages import AIMessage
    from langchain_ollama import ChatOllama
    calls = []
    def respond(self, messages, config=None, **kwargs):
        calls.append(messages)
        return AIMessage(content="", tool_calls=[{"id": str(len(calls)), "name": "list_directory", "args": {}}])
    monkeypatch.setattr(ChatOllama, "invoke", respond)
    report = run_goal("Summarize the first document", tmp_path)
    assert report["status"] == "partially_completed"
    assert len(report["steps"]) == 1 and len(calls) == 2
    assert "repeating" in report["message"]

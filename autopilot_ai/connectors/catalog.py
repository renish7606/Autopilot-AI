"""Trusted tool definitions. Server advertisements never grant permissions."""

from dataclasses import dataclass
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..browser import OpenWebpageArgs
from ..contracts import PlanStep


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class HistoryArgs(NoArgs):
    limit: int = Field(5, ge=1, le=30)


class ClickArgs(OpenWebpageArgs):
    label: str = Field(min_length=1, max_length=120)


class FillArgs(ClickArgs):
    value: str = Field(min_length=1, max_length=200)


class GitHubRepo(NoArgs):
    repo: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/[a-zA-Z0-9_.-]{1,100}$")


class GitHubItem(GitHubRepo):
    number: int = Field(ge=1, le=999999999)


class CloudSearch(NoArgs):
    query: str = Field(min_length=1, max_length=240, pattern=r"^[^\x00-\x1f]+$")


class MessageId(NoArgs):
    message_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")


class DriveId(NoArgs):
    file_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,200}$")


class OfficeRead(NoArgs):
    path: str = Field(min_length=1, max_length=1024)


class OfficeWrite(OfficeRead):
    content: str = Field(min_length=1, max_length=12000)
    source: str = Field(default="", max_length=1024)
    source_digest: str = Field(default="", pattern=r"^(?:[0-9a-f]{64})?$")


class ExcelWrite(OfficeWrite):
    cell: str = Field(default="", pattern=r"^(?:[A-Z]{1,3}[1-9][0-9]{0,5})?$")


class WindowTitle(NoArgs):
    title: str = Field(min_length=1, max_length=512)


class WindowTarget(WindowTitle):
    handle: int = Field(default=0, ge=0)
    pid: int = Field(default=0, ge=0)


class WindowState(WindowTarget):
    action: Literal["minimize", "maximize", "restore", "focus"]


class WindowCheck(WindowTarget):
    label: str = Field(min_length=1, max_length=200)
    checked: bool


@dataclass(frozen=True)
class Tool:
    server: str
    schema: type[BaseModel]
    description: str
    example: str
    approval: bool = False


CLOUD = {"github": "GitHub", "gmail": "Gmail", "drive": "Google Drive"}
SERVERS = {"git": "Local Git", "playwright": "Playwright", "windows": "Windows", "office": "Microsoft Office", **CLOUD}
TOOLS = {
    "mcp_github_repo": Tool("github", GitHubRepo, "Read repository details", "Show GitHub repo octocat/Hello-World"),
    "mcp_github_issues": Tool("github", GitHubRepo, "List open issues", "List GitHub issues for octocat/Hello-World"),
    "mcp_github_pulls": Tool("github", GitHubRepo, "List open pull requests", "List GitHub PRs for octocat/Hello-World"),
    "mcp_github_item": Tool("github", GitHubItem, "Read an issue or pull request", "Read GitHub octocat/Hello-World#1"),
    "mcp_gmail_search": Tool("gmail", CloudSearch, "Find emails and preview subjects", "Search Gmail for is:unread"),
    "mcp_gmail_read": Tool("gmail", MessageId, "Read a message by ID", "Read Gmail message 18af123"),
    "mcp_drive_search": Tool("drive", CloudSearch, "Find files by name", "Search Google Drive for Budget"),
    "mcp_drive_read": Tool("drive", DriveId, "Read a document by file ID", "Read Drive file 1abcXYZ"),
    "mcp_windows_list": Tool("windows", NoArgs, "List visible windows", "List open windows"),
    "mcp_windows_inspect": Tool("windows", WindowTitle, "Inspect named window controls", 'Inspect window "Calculator"'),
    "mcp_windows_state": Tool("windows", WindowState, "Focus, minimize, maximize or restore", 'Minimize window "Calculator"', True),
    "mcp_windows_check": Tool("windows", WindowCheck, "Set a named checkbox", 'Check "Wrap text" in window "Editor"', True),
    "mcp_office_read": Tool("office", OfficeRead, "Read Word, Excel and PowerPoint files", "Read report.docx"),
    "mcp_word_write": Tool("office", OfficeWrite, "Create or extend Word documents", "Create report.docx with Project update", True),
    "mcp_excel_write": Tool("office", ExcelWrite, "Create or edit Excel workbooks", "Create budget.xlsx with Item,Cost; Hosting,99", True),
    "mcp_powerpoint_write": Tool("office", OfficeWrite, "Create or extend PowerPoint decks", "Create plan.pptx with Plan | Goals; Next | Testing", True),
    "mcp_git_status": Tool("git", NoArgs, "Inspect branch and working tree", "Show git status"),
    "mcp_git_log": Tool("git", HistoryArgs, "Read recent commit history", "Show last 5 commits"),
    "mcp_git_diff": Tool("git", NoArgs, "Read staged and unstaged changes", "Show git diff"),
    "mcp_browser_snapshot": Tool("playwright", OpenWebpageArgs, "Read page text and headings", "Inspect page https://example.com"),
    "mcp_browser_links": Tool("playwright", OpenWebpageArgs, "List links on a public page", "List links on https://example.com"),
    "mcp_browser_click": Tool("playwright", ClickArgs, "Follow a named link", 'Click link "About" on https://www.python.org/', True),
    "mcp_browser_fill": Tool("playwright", FillArgs, "Preview a text field without submitting", 'Fill "Search" with "docs" on https://example.com', True),
}


OFFICE_WRITERS = {"docx": "mcp_word_write", "xlsx": "mcp_excel_write", "pptx": "mcp_powerpoint_write"}
_FILE = r'("[^"\r\n]+\.(?:docx|xlsx|pptx)"|[^"\r\n]+?\.(?:docx|xlsx|pptx))'


def _office_intent(text: str) -> tuple[str, dict] | None:
    if match := re.fullmatch(r'(?:read|open|show contents of)\s+' + _FILE, text, re.I):
        return "mcp_office_read", {"path": match[1].strip('"')}
    if match := re.fullmatch(
        r'(?:create|make|write)\s+(?:a\s+)?(?:(?:word|excel|powerpoint)\s+)?'
        r'(?:(?:document|workbook|spreadsheet|presentation|deck)\s+)?(?:named\s+)?'
        + _FILE + r'\s+(?:with|containing)\s+(.+)', text, re.I | re.S
    ):
        path, content = match[1].strip('"'), match[2]
        writer = OFFICE_WRITERS[path.rsplit(".", 1)[1].lower()]
        return writer, {"path": path, "content": content}
    if match := re.fullmatch(r'append\s+(.+?)\s+to\s+' + _FILE + r'\s+(?:and save )?as\s+' + _FILE, text, re.I | re.S):
        source, path = match[2].strip('"'), match[3].strip('"')
        writer = OFFICE_WRITERS[source.rsplit(".", 1)[1].lower()]
        return writer, {"path": path, "content": match[1], "source": source}
    if match := re.fullmatch(r'set (?:cell )?([a-z]{1,3}\d+) in ' + _FILE + r' to (.+?) (?:and save )?as ' + _FILE, text, re.I):
        return "mcp_excel_write", {"path": match[4].strip('"'), "cell": match[1].upper(),
                                   "source": match[2].strip('"'), "content": match[3]}
    return None


def cloud_intent(goal: str) -> tuple[str, dict] | None:
    """Only explicit user requests may supply outbound queries."""
    text = re.sub(r"^(?:please\s+)?(?:mcp\s+)?", "", goal.strip(), flags=re.I)
    if match := re.fullmatch(r"(?:show|read|inspect|list) github (repo(?:sitory)?|issues|pull requests|prs)(?: for| in)? (\S+)", text, re.I):
        kind = match[1].lower()
        op = "repo" if kind.startswith("repo") else "issues" if kind == "issues" else "pulls"
        return "mcp_github_" + op, {"repo": match[2]}
    if match := re.fullmatch(r"(?:show|read) github (\S+)#(\d{1,9})", text, re.I):
        return "mcp_github_item", {"repo": match[1], "number": int(match[2])}
    if match := re.fullmatch(r"(?:find|search) (gmail|google drive) (?:for )?(.+)", text, re.I):
        name = "gmail" if match[1].lower() == "gmail" else "drive"
        return f"mcp_{name}_search", {"query": match[2]}
    if re.fullmatch(r"(?:show|list|check) (?:my )?(?:recent )?gmail(?: inbox| messages)?", text, re.I):
        return "mcp_gmail_search", {"query": "in:inbox"}
    if match := re.fullmatch(r"(?:read|summari[sz]e|draft (?:a )?reply to) gmail (?:message |email )?(\S+)", text, re.I):
        return "mcp_gmail_read", {"message_id": match[1]}
    if match := re.fullmatch(r"(?:read|summari[sz]e) (?:google drive (?:file )?|drive file )(\S+)", text, re.I):
        return "mcp_drive_read", {"file_id": match[1]}
    return None


def direct_step(goal: str) -> PlanStep | None:
    """Match explicit requests only. Keep ordinary URL reads and shell commands native."""
    text = re.sub(r"^(?:please\s+)?(?:mcp\s+)?", "", goal.strip(), flags=re.I)
    args = {}
    if cloud := cloud_intent(goal):
        name, args = cloud
    elif re.fullmatch(r"(?:list|show) (?:all )?(?:(?:open|visible) )?windows[.?!]?", text, re.I):
        name = "mcp_windows_list"
    elif match := re.fullmatch(r'inspect window "([^"\r\n]+)"', text, re.I):
        name, args = "mcp_windows_inspect", {"title": match[1]}
    elif match := re.fullmatch(r'(minimize|maximize|restore|focus) window "([^"\r\n]+)"', text, re.I):
        name, args = "mcp_windows_state", {"title": match[2], "action": match[1].lower()}
    elif match := re.fullmatch(r'(check|uncheck) "([^"\r\n]+)" in window "([^"\r\n]+)"', text, re.I):
        name, args = "mcp_windows_check", {"title": match[3], "label": match[2], "checked": match[1].lower() == "check"}
    elif office := _office_intent(text):
        name, args = office
    elif re.fullmatch(r"(?:(?:show|check|get|view)(?: me)? (?:the )?)?(?:git|repository|repo) status[.?!]?", text, re.I):
        name = "mcp_git_status"
    elif re.fullmatch(r"(?:(?:show|view|get)(?: me)? (?:the )?)?git (?:diff|changes)[.?!]?", text, re.I):
        name = "mcp_git_diff"
    elif match := re.fullmatch(r"(?:(?:show|list|view|get)(?: me)? (?:the )?)?(?:git (?:log|history|commits)|(?:last|recent|latest) (?:(\d{1,4}) )?(?:git )?commits?)[.?!]?", text, re.I):
        name = "mcp_git_log"
        args = {"limit": int(match[1] or 5)}
    elif match := re.fullmatch(r"(?:playwright (?:open|snapshot)|inspect (?:page|website)|(?:take )?snapshot(?: of)?) (https?://\S+)", text, re.I):
        name = "mcp_browser_snapshot"
        args = {"url": match[1]}
    elif match := re.fullmatch(r"(?:list|show|extract|find) (?:all )?(?:the )?links (?:on|from|at|in) (https?://\S+)", text, re.I):
        name = "mcp_browser_links"
        args = {"url": match[1]}
    elif match := re.fullmatch(r'(?:click|follow) (?:the )?link "([^"\r\n]+)" on (https?://\S+)', text, re.I):
        name = "mcp_browser_click"
        args = {"label": match[1], "url": match[2]}
    elif match := re.fullmatch(r'fill "([^"\r\n]+)" with "([^"\r\n]+)" on (https?://\S+)', text, re.I):
        name = "mcp_browser_fill"
        args = {"label": match[1], "value": match[2], "url": match[3]}
    else:
        return None
    spec = TOOLS[name]
    return PlanStep(step_id="step-1", tool_name=name, description=spec.description,
                    arguments=args, expected_result="Verify the local MCP result against the requested operation.")

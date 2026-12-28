"""Reusable operations derived from verified history. Never persist arguments or approvals."""

from dataclasses import dataclass
import json
import re
from uuid import uuid4

from .ai.credentials import looks_like_key


@dataclass(frozen=True)
class Recipe:
    title: str
    fields: dict[str, str]
    steps: tuple[str, ...]


RECIPES = {
    "list_directory": Recipe("List files", {"path":"Folder in workspace"}, ("List folder",)),
    "search_files": Recipe("Find files", {"path":"Approved folder", "query":"Filename contains"}, ("Search filenames",)),
    "read_file_contents": Recipe("Read a document", {"path":"Document path"}, ("Read approved file",)),
    "summarize": Recipe("Summarize a document", {"path":"Document path"}, ("Read approved file", "Verify contents", "Summarize locally")),
    "create_directory": Recipe("Create a folder", {"path":"New folder in workspace"}, ("Review folder", "Create and verify")),
    "copy_file": Recipe("Copy a file", {"source_path":"Source in workspace", "destination_path":"New destination"},
                        ("Review copy", "Copy without overwriting", "Verify copy")),
    "write_file": Recipe("Create a text file", {"path":"New file in workspace", "content":"New text"},
                         ("Review text", "Create and verify file")),
    "search_web": Recipe("Search the public web", {"query":"Public search topic"}, ("Send query to public search",)),
    "shopping": Recipe("Compare products", {"topic":"Public shopping topic", "budget":"Maximum price in INR"},
                       ("Search Amazon India via public search", "Compare up to five results")),
}
for extension, app in (("docx","Word"), ("xlsx","Excel"), ("pptx","PowerPoint")):
    RECIPES[f"mcp_{app.lower()}_write"] = Recipe(f"Create a {app} file",
        {"path":f"New .{extension} file", "content":"New content"},
        ("Check Office permission", "Review content", "Create and verify file"))


def _sensitive(value):
    return looks_like_key(value) or re.search(
        r"(?i)(?:gh[pousr]_|github_pat_|Bearer\s|password\s*[:=]|api[_ -]?key\s*[:=]|[a-z0-9]{32,})", value)


def _kind(entry):
    result = entry["output"]
    if (not isinstance(result, dict) or entry["status"] != "success"
            or result.get("status", "completed") != "completed"
            or not isinstance(result.get("verification"), dict)
            or result["verification"].get("passed") is not True):
        return None
    tool = entry["tool_name"]
    plan = result.get("plan", {})
    if not isinstance(plan, dict) or not isinstance(plan.get("arguments", {}), dict):
        return None
    args = plan.get("arguments", {})
    if tool == "write_file" and args.get("mode") != "create_new":
        return None
    if tool.startswith("mcp_") and (args.get("source") or args.get("cell")):
        return None
    if tool == "read_file_contents" and result.get("answer") and re.search(r"(?i)\bsummari[sz]e\b",entry["goal"]):
        return "summarize"
    if tool == "search_web":
        from .questions import shopping_search
        if shopping_search(entry["goal"]):
            return "shopping"
    return tool if tool in RECIPES else None


def _describe(kind):
    recipe = RECIPES[kind]
    return {"title":recipe.title, "steps":list(recipe.steps), "fields":recipe.fields}


class Routines:
    def __init__(self, memory):
        self.memory = memory

    def available(self, session):
        items = []
        seen = set()
        for entry in reversed(self.memory.get_recent_history(session, 100) if session else []):
            kind = _kind(entry)
            if kind and kind not in seen:
                items.append({"source":entry["id"], **_describe(kind)})
                seen.add(kind)
        return items

    def list(self):
        with self.memory._connect() as db:
            rows = db.execute("SELECT id,name,kind FROM routines ORDER BY name")
            return [{"id":key, "name":name, **_describe(kind)} for key,name,kind in rows if kind in RECIPES]

    def save(self, session, source, name):
        if (not isinstance(name,str) or not re.fullmatch(r"[\w ()-]{1,48}",name.strip())
                or _sensitive(name) or type(source) is not int):
            raise ValueError("Use a short routine name without credentials or special characters.")
        with self.memory._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM task_history WHERE session_id=? AND id=?", (session,source)).fetchone()
            kind = _kind({**dict(row),"output":json.loads(row["output_json"] or "null")}) if row else None
            if not kind:
                raise ValueError("Select a supported, verified operation from this chat.")
            if db.execute("SELECT count(*) FROM routines").fetchone()[0] >= 100:
                raise ValueError("Remove a saved routine before adding another.")
            saved = db.execute("INSERT OR IGNORE INTO routines VALUES (?,?,?)",(str(uuid4()),name.strip(),kind))
            if not saved.rowcount:
                raise ValueError("That routine name already exists.")

    def remove(self, key):
        with self.memory._connect() as db:
            db.execute("DELETE FROM routines WHERE id=?", (key,))

    def prepare(self, request):
        if (not isinstance(request,dict) or set(request)!={"id","inputs"} or
                not isinstance(request["id"],str) or not isinstance(request["inputs"],dict)):
            raise ValueError("Choose a saved routine and supply its inputs.")
        with self.memory._connect() as db:
            row = db.execute("SELECT name,kind FROM routines WHERE id=?", (request["id"],)).fetchone()
        if not row or row["kind"] not in RECIPES:
            raise ValueError("Routine no longer available. Refresh Routines.")
        kind, inputs = row["kind"], request["inputs"]
        if set(inputs)!=set(RECIPES[kind].fields):
            raise ValueError("Check the routine inputs.")
        for field, value in inputs.items():
            limit = 2000 if field == "content" else 300 if field.endswith("path") else 200
            if (not isinstance(value, str) or not value.strip() or len(value) > limit
                    or _sensitive(value) or (field!="content" and re.search(r'[\x00-\x1f"]',value))):
                raise ValueError("Check the inputs. Credentials cannot be used in routines.")
        if kind=="shopping" and (not re.fullmatch(r"[\w -]{1,70}",inputs["topic"])
                                 or not re.fullmatch(r"[1-9][0-9]{0,8}",inputs["budget"])):
            raise ValueError("Enter a product and a positive whole rupee budget.")
        return ("Routine · "+row["name"],kind,inputs)


def run(prepared, workspace, approved_dirs):
    from .agent import execute_steps, tool_step
    from .conversation import _answer_from_read
    from .policy import PathPolicy
    from .questions import compare_products
    from .tools import ToolRegistry

    goal, kind, args = prepared
    policy = PathPolicy(workspace,approved_dirs)
    tool = kind
    if kind=="summarize":
        tool = "read_file_contents"
    elif kind=="search_files":
        args = {**args, "match_mode":"contains", "root_index":0}
    elif kind=="shopping":
        tool = "search_web"
        args = {"query":f"site:amazon.in {args['topic']} under INR {args['budget']}", "max_results":10}
    result = execute_steps(goal,policy,ToolRegistry(policy),[tool_step(tool,args,RECIPES[kind].title)],"routine")
    if result["status"]=="completed":
        if kind=="summarize":
            _answer_from_read(goal, "summarize", result)
        elif kind=="shopping":
            compare_products(result,int(prepared[2]["budget"]),5,False)
    return result

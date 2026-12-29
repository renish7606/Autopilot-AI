"""Read-only discovery and document work with a separately reviewed Word export."""

from pathlib import Path
import re

from .agent import execute_steps, read_search_hit, tool_step
from .conversation import _answer_from_read
from .intent import Discovery, OpenPdfSummary, WordDraft
from .planner import _requested_extensions


def preview_word(draft: WordDraft, policy, registry):
    """Model output is a data field, never a command or a destination."""
    if not draft.content.strip() or len(draft.content) > 12000:
        return {"goal": draft.goal, "status": "error",
                "message": "Please generate a shorter, nonempty answer before saving it."}
    step = tool_step("mcp_word_write", {"path": draft.filename, "content": draft.content},
                     "Save the reviewed answer in a new Word document.")
    return execute_steps(draft.goal, policy, registry, [step], "document")


def _extensions(kind):
    aliases = {"photo": "photos", "spreadsheet": ".xlsx", "spreadsheets": ".xlsx",
               "excel file": ".xlsx", "excel files": ".xlsx", "presentation": ".pptx", "presentations": ".pptx"}
    return _requested_extensions("Find " + aliases.get(kind, kind.replace("pfd", "pdf")))


def _search_args(request: Discovery):
    args = {"path": request.folder or ".", "max_results": 500}
    if request.folder:
        args["root_index"] = 0
    if request.topic:
        args.update(query=request.topic.split()[0], match_mode="contains")
    else:
        args["extensions"] = _extensions(request.kind)
    return args


def _relevant(request, path):
    if not request.topic:
        return True
    if request.kind in {"resume", "cv"}:
        return path.suffix.lower() in {".pdf", ".docx", ".md", ".txt"} and (
            request.topic != "cv" or "cv" in re.split(r"[\W_]+", path.stem.lower()))
    return (path.suffix.lower() in (_extensions(request.kind) or [])
            and all(token in path.stem.lower() for token in request.topic.replace("preparation", "prep").split()))


def _title_words(text):
    return re.findall(r"[^\W_]+", text.casefold())


def summarize_open_pdf(request: OpenPdfSummary, policy, registry):
    """Look up a title in approved roots. A browser title alone never supplies file contents."""
    words = _title_words(request.topic)

    def matches(name):
        parts = _title_words(Path(name).stem)
        return all(word in parts or word+"s" in parts for word in words)

    names = [name for name in request.names if matches(name)]
    clarification = {"goal": request.goal, "status": "clarification_required"}
    if not words and len(names) != 1:
        return {**clarification, "question": "Which open PDF do you mean? Include its title or attach the PDF."}
    exact = names[0] if len(names) == 1 else None
    args = {"path": ".", "max_results": 500, "query": exact or max(words, key=len),
            "match_mode": "exact" if exact else "contains"}
    search = tool_step("search_files", args, "Find the PDF in approved folders.")
    found = execute_steps(request.goal, policy, registry, [search], "heuristic")
    if found["status"] != "completed":
        if found["status"] == "partially_completed":
            found["message"] = "The search was incomplete. Attach the PDF or give its full approved path."
        return found
    paths = [path for path in found["tool_result"]["output"]["matches"]
             if Path(path).suffix.casefold() == ".pdf" and matches(Path(path).name)]
    if not paths:
        return {**clarification, "question": "I couldn't find that PDF in approved folders. A window title "
                "doesn't contain the document. Attach the PDF or approve the folder that contains it."}
    if len(paths) > 1 or not exact:
        return {**clarification, "candidate_kind": "read_file", "requested_tool": "summarize",
                "candidates": paths, "question": "Which file should I summarize? Check the path against your open PDF."}
    result = read_search_hit(request.goal, policy, registry, found, paths[0])
    if result["status"] == "completed":
        _answer_from_read(request.goal, "summarize", result)
    return result


def run_discovery(goal, request, policy, registry):
    search = tool_step("search_files", _search_args(request), "Find matching files in approved folders.")
    found = execute_steps(goal, policy, registry, [search], "heuristic")
    if found["status"] != "completed":
        if found["status"] == "partially_completed":
            found["message"] = "The scan was incomplete. Narrow the search to a smaller approved folder."
        return found
    paths = [Path(p) for p in found["tool_result"]["output"]["matches"] if _relevant(request, Path(p))]
    if request.action == "count":
        found["message"] = f"Found {len(paths)} matching file{'s' if len(paths) != 1 else ''}."
        return found
    if not paths:
        found["message"] = "No matching documents found. Try a shorter name or another approved folder."
        if request.action or request.order:
            found["status"] = "partially_completed"
        if request.topic:
            found["matching_paths"] = []
        return found
    if request.order:
        try:
            times = {p: p.stat().st_mtime_ns for p in paths}
        except OSError:
            return {**found, "status": "partially_completed",
                    "message": "A file changed during the search. Please search again."}
        stamp = (min if request.order == "oldest" else max)(times.values())
        paths = [p for p in paths if times[p] == stamp]
    found["matching_paths"] = list(map(str, paths))
    if not request.action and not request.order:
        if request.topic:
            found["message"] = "Matching documents\n" + "\n".join(found["matching_paths"])
        return found
    if request.position is not None and 1 <= request.position <= len(paths):
        paths = [paths[request.position - 1]]
    elif len(paths) > 1 or request.position is not None:
        return {"goal": goal, "status": "clarification_required", "steps": [found],
                "candidate_kind": "read_file", "candidates": found["matching_paths"],
                "requested_tool": request.action or "search_result", "export": request.export,
                "question": "Which file should I use?"}
    path = str(paths[0])
    if not request.action:
        label = "Oldest" if request.order == "oldest" else "Most recently modified"
        found.update(selected_path=path, message=f"{label} matching file\n{path}\nYou can ask me to read or summarize it.")
        return found

    if request.action == "open":
        step = tool_step("open_pdf", {"path": path}, "Open the selected PDF in your viewer.")
        result = execute_steps(goal, policy, registry, [step], "heuristic")
        return {**result, "steps": [found]} if result["status"] == "approval_required" else result

    result = read_search_hit(goal, policy, registry, found, path)
    if result["status"] == "completed" and request.action != "read":
        _answer_from_read(goal, request.action, result)
    steps = [found, result]
    if request.export and result.get("answer"):
        draft = WordDraft(goal, request.export, result["answer"])
        return {**preview_word(draft, policy, registry), "steps": steps, "answer": draft.content}
    return {"goal": goal, "planner": "heuristic", "steps": steps, "status": result["status"],
            **({"connection": result["connection"]} if result.get("connection") else {}),
            "iterations": 0, "progress": [
                {"title": "Find matching files", "status": "completed", "requires_approval": False},
                {"title": f"{request.action.capitalize()} {paths[0].name}",
                 "status": "completed" if result["status"] == "completed" else "failed", "requires_approval": False},
            ],
            "message": result.get("message", f"Read {path}."), "answer": result.get("answer"),
            "approved_roots": found["approved_roots"]}

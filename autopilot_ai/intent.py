"""Bounded, local interpretation of informal requests. Never rewrite tool payloads."""

from dataclasses import dataclass
import re
from .session_state import candidate_index


@dataclass(frozen=True)
class Discovery:
    kind: str
    folder: str
    topic: str = ""
    order: str = ""
    action: str = ""
    export: str = ""
    position: int | None = None


@dataclass(frozen=True)
class WordDraft:
    goal: str
    filename: str
    content: str


@dataclass(frozen=True)
class FolderChoice:
    goal: str
    folder: str


@dataclass(frozen=True)
class AppRequest:
    goal: str
    app: str
    operation: str
    previous: dict | None = None
    actions: tuple[str, ...] = ()
    draft: str = ""
    question: str = ""
    literal: str | None = None


@dataclass(frozen=True)
class OpenPdfSummary:
    goal: str
    topic: str
    names: tuple[str, ...] = ()


@dataclass(frozen=True)
class ResumeSequence:
    goal: str
    state: dict


TaskRequest = str | WordDraft | FolderChoice | AppRequest | OpenPdfSummary | ResumeSequence


_PREFIX = re.compile(
    r"^(?:(?:hey|hi|bro|dude|autopilot|pl[sz]|please|kindly|(?:can|could|would) (?:you|u))[, ]+)+", re.I)


def strip_greeting(text: str) -> str:
    return _PREFIX.sub("", text.strip())


def window_pdf_name(title):
    """Only retain a basename, never a path, browser profile or window command."""
    if not isinstance(title, str):
        return None
    match = re.match(r'([^<>:"/\\|?*\x00-\x1f]{1,195}?\.pdf)(?=$| (?:and \d+ more (?:page|tab)s?\b|[-–—] ))',
                     title.strip(), re.I)
    return match[1] if match else None


def open_pdf_summary(goal: str, names=()) -> OpenPdfSummary | None:
    text = _PREFIX.sub("", goal.strip().rstrip(".?!"))
    match = re.fullmatch(
        r"(?:summari[sz]e|give me (?:a |the )?summary of) (?:the |that |this |my )?"
        r"(?:currently )?(?:open|opened) (?:([\w()' -]{1,160}?)[. ])?pdf(?: file)?(?: in (?:edge|chrome))?",
        text, re.I)
    if not match:
        return None
    return OpenPdfSummary(goal, (match[1] or "").strip(), tuple(names))


def book_summary(goal: str) -> bool:
    text = _PREFIX.sub("", goal.strip().rstrip(".?!"))
    if re.search(r'\b(?:file|pdf|docx?|downloads|workspace|folder|open|save|write|send|then)\b', text, re.I):
        return False
    return bool(re.fullmatch(
        r"(?:summari[sz]e|give me (?:a |the )?summary of) (?:the )?"
        r'(?:book [\w "\x27,&()-]{1,160}|[\w "\x27,&()-]{1,160} book)', text, re.I))


_FOLDER = r"(?:downloads?|downlaods|dowloads|donwloads|workspace|desktop|documents)"
_KIND = r"(?:pdfs?|pdf files?|pdf documents?|pfds?|text files?|word documents?|images?|photos?|spreadsheets?|excel files?|presentations?)"
_SAVE = (r"(?:save|export|put|write) (?:it|this|that|them|those|these|(?:the |these |those )?"
         r"(?:answer|summary|questions|interview questions|response|results|content)) "
         r"(?:as|in|into|to) (?:a |an? new )?(?:word(?: document| file)?|docx)"
         r"(?: (?:called|named|as) ([\w -]{1,80}\.docx))?")


def word_target(message: str) -> str | None:
    text = _PREFIX.sub("", message.strip().rstrip(".!?"))
    if match := re.fullmatch(_SAVE, text, re.I):
        return match[1] or "Answer.docx"
    if match := re.fullmatch(r"(?:save|export) (?:it|this|that|them|those|these|the (?:summary|questions|answer)) "
                             r"as ([\w -]{1,80}\.docx)", text, re.I):
        return match[1]
    return None


def document_followup(text: str) -> bool:
    return bool(re.fullmatch(
        r"(?:(?:explain|describe|summari[sz]e|break down) (?:the )?.{1,100} (?:section|chapter|part|topic)"
        r"|(?:prepare|generate|give me|create|make|ask me|list) (?:\d{1,3}|some|a few|five|ten|twenty) "
        r"(?:(?:interview|practice|quiz|multiple choice) )?questions(?: (?:from|about|based on) (?:it|this|this file|this pdf|the document))?"
        r"|(?:what|how|which|why|where|who|when) .{1,200} (?:in|from|according to) (?:it|this document|this pdf|this file)"
        r"|(?:explain|summari[sz]e) (?:it|this document|this pdf|the document) (?:in .{1,60}|briefly)"
        r"|(?:improve|rewrite) (?:its content|this document|it))", text, re.I))


def answer_followup(text: str) -> bool:
    return bool(re.fullmatch(
        r"(?:make (?:it|that|this|the answer) (?:shorter|simpler|longer|more detailed|more concise)"
        r"|(?:explain|expand on|simplify|rephrase) (?:that|your answer|the answer)(?: .{1,60})?"
        r"|give (?:me )?(?:an?|another|one more) example|tell me more(?: about (?:it|that))?"
        r"|what about .{1,120}|translate (?:it|that|your answer) (?:in|into|to) [a-z ]{2,40})",
        _PREFIX.sub("", text), re.I))


def approved_folders_request(goal: str) -> bool:
    text = " ".join(_PREFIX.sub("", goal.strip()).casefold().rstrip("?.!").split())
    return bool(re.fullmatch(
        r"(?:(?:show|list|display|get|tell)(?: me)? (?:all )?(?:(?:my|the) )?(?:approved|allowed) "
        r"(?:folders|directories|dirs|paths)|(?:what|which) (?:folders|directories|dirs|paths) "
        r"are (?:approved|allowed)|(?:what|which) are (?:my |the )?approved (?:folders|directories|dirs|paths))",
        text,
    ))


def workspace_listing(goal: str) -> bool:
    """A request to browse the workspace must not recursively search every approved root."""
    text = " ".join(_PREFIX.sub("", goal.strip()).casefold().rstrip("?.!").split())
    if re.fullmatch(r"(?:show|list|display)(?: me)? (?:all )?(?:(?:my|the) )?files(?: and folders)?", text):
        return True
    return bool(re.fullmatch(
        r"(?:show|list|display)(?: me)? (?:all )?(?:(?:the|my) )?files(?: and folders| or search file ?names)? "
        r"(?:in|inside|from) (?:(?:the|my) )?(?:approved )?workspace(?: folder)?", text,
    ))


def office_save_request(goal: str) -> tuple[str, str] | None:
    """Separate explicit destination instructions from the document payload."""
    text = _PREFIX.sub("", goal.strip())
    if not re.match(r"(?:mcp\s+)?(?:create|make|write)\s+", text, re.I):
        return None
    match = re.fullmatch(
        r'(.+?\.(?:xlsx|docx|pptx)"?\s+(?:with|containing)\s+.+?)'
        r'(?:,\s*|\s+)(?:and\s+)?(?:then\s+)?save\s+(?:(?:it|this|the file)\s+)?'
        r'(?:in|on|to|into)\s+(.+)', text, re.I | re.S)
    if match:
        command, folder = match.groups()
        if command.count('"') % 2:
            return None  # A quoted CSV value can contain the words "save it to Desktop".
    else:
        match = re.fullmatch(
            r'(.+?\.(?:xlsx|docx|pptx)"?)\s+(?:in|on|to)\s+(.+?)'
            r'(\s+(?:with|containing)\s+.+)', text, re.I | re.S)
        if not match:
            return None
        command, folder = match[1] + match[3], match[2]
    folder = re.sub(r"^(?:my|the)\s+", "", folder.strip().casefold().rstrip(".!?"))
    return command, folder.removesuffix(" folder").strip('"')


def informal_command(goal: str) -> str:
    """Strip conversational filler only from recognized, non-payload forms."""
    text = strip_greeting(goal).rstrip("?!").strip()
    if re.search(r"\b(?:gmail|drive|github|mcp)\b|://", text, re.I):
        return goal
    if re.match(r"(?:open|launch|show|list|display|what|which|minimi[sz]e|maximi[sz]e|focus|restore)\b", text, re.I):
        text = text.removesuffix(".")
    if match := re.fullmatch(r"(chrome|calculator|notepad|edge|firefox|excel|word)(?: ko)? "
                             r"(minimi[sz]e|maximi[sz]e|focus|restore) (?:karo|kar do)", text, re.I):
        text = f"{match[2]} {match[1]}"
    if match := re.fullmatch(r"(calculator|notepad)(?: ko)? (?:kholo|open karo|open kar do)", text, re.I):
        return f"Open {match[1]}"
    if re.fullmatch(r"(?:(?:what|which) (?:windows|apps) (?:are )?(?:currently )?open|"
                    r"(?:show|list|display) (?:me )?(?:all )?(?:my |the )?(?:open|visible) (?:windows|apps)|"
                    r"(?:open )?windows dikhao)", text, re.I):
        return "List open windows"
    if match := re.fullmatch(r"(minimi[sz]e|maximi[sz]e|focus|restore) (?:the )?(?:window )?"
                             r"(chrome|calculator|notepad|edge|firefox|excel|word)(?: window)?", text, re.I):
        return f'{match[1].lower().replace("se", "ze")} window "{match[2]}"'
    if re.fullmatch(r"(?:open|launch) (?:calculator|notepad|chrome|edge|paint|explorer)", text, re.I):
        return text
    if re.fullmatch(r"(?:read|summari[sz]e|sumarize|summrize|explain) [^?\n]+", text, re.I):
        return re.sub(r"^(?:sumarize|summrize) ", "Summarize ", text, flags=re.I)
    return goal


def _folder(name: str | None) -> str:
    if not name:
        return ""
    return {"workspace": ".", "desktop": "Desktop", "documents": "Documents"}.get(name.lower(), "Downloads")


def discover(goal: str) -> Discovery | None:
    """Match whole requests, never a fragment inside a write, cloud query or command."""
    if len(goal) > 500 or any(c in goal for c in '\n\r"\\/:;'):
        return None
    original = " ".join(_PREFIX.sub("", goal.strip().rstrip(".?!")).split())
    text = original.lower()
    if match := re.fullmatch(
        rf"(?:mere |meri )?({_FOLDER}) (?:me|mein|mai) (kitne |kitni |saare |sabhi )?({_KIND})"
        r" (?:hai|hain|he|dikhao|dikha do|dhundo|batao|list karo)(?: please)?", text):
        return Discovery(match[3], _folder(match[1]), action="count" if (match[2] or "").startswith("kit") else "")
    if match := re.fullmatch(rf"(?:which|what|how many) ({_KIND}) (?:have i|did i) downloaded", text):
        return Discovery(match[1], "Downloads", action="count" if text.startswith("how many") else "")
    if match := re.fullmatch(rf"(?:check|search|look in) (?:my |the )?({_FOLDER})(?: folder)? for (?:all )?({_KIND})", text):
        return Discovery(match[2], _folder(match[1]))
    if match := re.fullmatch(rf"(?:how many|count) (?:of )?(?:my )?({_KIND})(?: (?:are there|do i have|are))?"
                             rf"(?: in (?:my |the )?({_FOLDER})(?: folder)?)?(?: are there)?", text):
        return Discovery(match[1], _folder(match[2]), action="count")
    # Separate the user's requested output from the lookup. The model never supplies a path.
    lookup, *parts = re.split(r"(?:,\s*(?:(?:and )?then |and )?| and (?:then )?| then )", original, maxsplit=2, flags=re.I)
    lookup = lookup.lower()
    action = export = ""
    position = None
    if parts:
        if len(parts) == 2:
            export = word_target(parts[1]) or ""
            if not export:
                return None
        step = re.fullmatch(r"(read|open|summari[sz]e|improve|rewrite) (.+)", parts[0], re.I)
        if not step:
            return None
        action = step[1].lower()
        position = candidate_index(step[2])
        if position is None and not re.fullmatch(r"it|this|its content|the content|the file", step[2], re.I):
            return None
        if export and action in {"read", "open"}:
            return None
    match = re.fullmatch(
        r"(find|fnd|show|list|locate|search for|look for|get|check|which|what|open|read|summari[sz]e)"
        r" (?:me )?(?:all )?(?:of )?(?:the |my )?(?:(latest|newest|most recent|oldest) )?(?:my )?"
        r"(downloaded )?(?:(interview preparation|interview prep|interview|resume|cv|"
        r"(?<=latest )[a-z0-9_-]+(?: [a-z0-9_-]+){0,2}) )?"
        rf"({_KIND}|resume|cv)(?: (?:are |are there )?(?:in|from|inside|under) (?:the |my )?({_FOLDER})(?: folder)?)?", lookup)
    if not match:
        return None
    verb, order, downloaded, topic, kind, folder = match.groups()
    if downloaded and folder or (verb in {"open", "read", "summarize", "summarise"} and action):
        return None
    if verb == "open":
        if not order:
            return None
        action = "open"
    if action == "open" and not kind.startswith(("pdf", "pfd")):
        return None
    if verb in {"read", "summarize", "summarise"}:
        action = verb
    if kind in {"resume", "cv"}:
        topic = kind
    # Keep canonical commands on the established parser and preserve numbered searches.
    if not (order or topic or downloaded or action or _PREFIX.match(goal.strip())
            or verb in {"which", "what", "fnd", "get", "check"} or " my " in text
            or kind.startswith(("presentation", "spreadsheet", "excel", "photo"))
            or "pfd" in text or folder and _folder(folder).lower() != folder and folder != "workspace"):
        return None
    return Discovery(kind, _folder(folder or downloaded), topic or "", order or "", action, export, position)

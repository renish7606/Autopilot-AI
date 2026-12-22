"""Local Office Open XML operations. Only publish verified, new documents."""

import csv
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZipFile

from ..filename_matching import is_link
from ..policy import PathPolicy
from .catalog import OFFICE_WRITERS

MAX_BYTES = 10 * 1024 * 1024
MAX_TEXT = 12000


def checked_path(policy: PathPolicy, value: str, *, write=False) -> tuple[Path, Path]:
    requested = Path(value)
    if (requested.suffix.lower()[1:] not in OFFICE_WRITERS or ".." in requested.parts
            or value.startswith(("\\\\", "//")) or requested.is_reserved()
            or any(":" in part or part.endswith((" ", ".")) for part in requested.parts if part != requested.anchor)):
        raise ValueError("Use a local .docx, .xlsx or .pptx file in an approved folder.")
    roots = policy.approved_roots[:1] if write else policy.approved_roots
    for index, root in enumerate(roots):
        if requested.is_absolute() and not requested.is_relative_to(root):
            continue
        relative = requested.relative_to(root) if requested.is_absolute() else requested
        if relative.anchor:
            raise ValueError("Drive-relative paths are not supported.")
        path = policy.resolve_path(str(relative), index)
        if path != root / relative or not path.parent.is_dir():
            raise ValueError("Choose an existing folder without redirected paths.")
        if write:
            if path.exists():
                raise ValueError("Destination already exists. Choose a new name to preserve the original.")
        elif not path.is_file() or is_link(path):
            continue
        return root, path
    raise ValueError("Office file unavailable. Reads require approved folders and new files require the workspace.")


def payload(path: Path) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Office documents must be 10 MB or smaller.")
    return data


def _validate_package(data: bytes):
    from defusedxml.ElementTree import fromstring

    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            if (len(entries) > 2000 or sum(e.file_size for e in entries) > 40 * 1024 * 1024
                    or "[Content_Types].xml" not in archive.namelist()):
                raise ValueError("Invalid or oversized Office package.")
            for entry in entries:
                name = entry.filename.lower()
                # Standard desktop Office and python-pptx templates include printer settings.
                binary = name.endswith(".bin") and not re.fullmatch(
                    r"(?:ppt|word|xl)/printersettings/printersettings\d+\.bin", name)
                if (entry.flag_bits & 1 or binary or "/embeddings/" in name
                        or "/externallinks/" in name or "activex" in name):
                    raise ValueError("Encrypted or active Office packages are not supported.")
                if name.endswith((".xml", ".rels")):
                    xml = archive.read(entry)
                    if name == "[content_types].xml" and b"macroenabled" in xml.lower():
                        raise ValueError("Macro-enabled documents are not supported.")
                    # Reject entities and DTDs before handing XML to an Office parser.
                    fromstring(xml, forbid_dtd=True)
    except BadZipFile as exc:
        raise ValueError("The file is not an Office Open XML document.") from exc


def _load(suffix, data=None, *, read_only=False):
    if data is not None:
        _validate_package(data)
    stream = BytesIO(data) if data is not None else None
    if suffix == ".docx":
        from docx import Document
        return Document(stream)
    if suffix == ".xlsx":
        from openpyxl import Workbook, load_workbook
        return load_workbook(stream, keep_links=False, read_only=read_only) if stream else Workbook()
    if suffix == ".pptx":
        from pptx import Presentation
        return Presentation(stream)
    raise ValueError("Unknown document type.")


def _lines(doc, suffix):
    if suffix == ".docx":
        for paragraph in doc.paragraphs:
            yield paragraph.text
        for table in doc.tables:
            for row in table.rows:
                yield "\t".join(cell.text for cell in row.cells)
    elif suffix == ".xlsx":
        for sheet in doc.worksheets:
            yield f"[{sheet.title}]"
            if not sheet.max_column or not sheet.max_row or sheet.max_column > 256 or sheet.max_row > 10000:
                raise ValueError("Sheet exceeds the 10,000 row or 256 column limit.")
            for row in sheet.values:
                yield "\t".join("" if x is None else str(x) for x in row).rstrip()
    else:
        for index, slide in enumerate(doc.slides, 1):
            yield f"Slide {index}"
            for shape in slide.shapes:
                if shape.has_text_frame:
                    yield shape.text
                elif shape.has_table:
                    for row in shape.table.rows:
                        yield "\t".join(cell.text for cell in row.cells)


def read_office(path: Path) -> dict:
    data = payload(path)
    suffix = path.suffix.lower()
    doc = _load(suffix, data, read_only=True)
    lines, size = [], 0
    try:
        for line in _lines(doc, suffix):
            lines.append(line)
            size += len(line) + 1
            if size > MAX_TEXT:
                break
    finally:
        if suffix == ".xlsx":
            doc.close()
    text = "\n".join(lines)
    return {"path": str(path), "text": text[:MAX_TEXT], "truncated": len(text) > MAX_TEXT,
            "sha256": sha256(data).hexdigest(), "format": suffix[1:]}


def _cell_value(raw):
    text = raw.strip()
    if len(text) <= 15 and re.fullmatch(r"-?(?:0|[1-9]\d*)(?:\.\d+)?", text):
        return float(text) if "." in text else int(text)
    return text or None


def _rows(content):
    # Semicolons outside CSV quotes are shorthand for newlines in chat.
    quoted = False
    chars = []
    for char in content:
        if char == '"':
            quoted = not quoted
        chars.append("\n" if char == ";" and not quoted else char)
    try:
        rows = [[_cell_value(x) for x in row] for row in csv.reader(
            StringIO("".join(chars)), skipinitialspace=True, strict=True) if row]
    except csv.Error as exc:
        raise ValueError("Use comma-separated cells and semicolons or newlines between rows.") from exc
    if not rows or len(rows) > 500 or max(map(len, rows)) > 100 or not any(
            value is not None for row in rows for value in row):
        raise ValueError("Supply 1–500 rows with at most 100 columns.")
    return rows


def _slides(content):
    slides = []
    for part in re.split(r"[;\n]", content):
        title, _, body = part.partition("|")
        if title.strip():
            slides.append((title.strip(), body.strip()))
    if not slides or len(slides) > 30:
        raise ValueError("Supply 1–30 slides as Title | Body, separated by semicolons.")
    return slides


def prepare(policy, name, args, *, published=False):
    """Resolve and pin the source before review and recheck it on execution."""
    writing = name != "mcp_office_read"
    root, target = checked_path(policy, args["path"], write=writing and not published)
    if not writing:
        return root, target, None
    suffix = target.suffix.lower()[1:]
    if OFFICE_WRITERS[suffix] != name or not args["content"].strip():
        raise ValueError("Content and output extension must match the requested Office operation.")
    if not target.is_relative_to(policy.approved_root):
        raise ValueError("Office writes require the primary workspace.")
    source = None
    if args["source"]:
        _, source = checked_path(PathPolicy(policy.approved_root), args["source"])
        if source.suffix.lower() != target.suffix.lower():
            raise ValueError("Save edits as a new file of the same Office type.")
        digest = sha256(payload(source)).hexdigest()
        if args["source_digest"] and args["source_digest"] != digest:
            raise ValueError("The source changed. Request a fresh preview.")
        args["source_digest"] = digest
    if suffix == "xlsx":
        if args["cell"]:
            if not source:
                raise ValueError("Cell edits require a source workbook.")
            from openpyxl.utils import coordinate_to_tuple
            row, col = coordinate_to_tuple(args["cell"])
            if row > 10000 or col > 256:
                raise ValueError("Cell exceeds the supported sheet size.")
        else:
            _rows(args["content"])
    elif suffix == "pptx":
        _slides(args["content"])
    return root, target, source


def _assign(cell, value):
    cell.value = value
    if isinstance(value, str):
        # A literal that begins with '=' must never turn into an Excel formula.
        cell.data_type = "s"


def _apply(doc, suffix, args):
    content = args["content"]
    if suffix == ".docx":
        for line in content.splitlines():
            if line.startswith("# "):
                doc.add_heading(line[2:], level=1)
            else:
                doc.add_paragraph(line)
    elif suffix == ".xlsx":
        from openpyxl.styles import Font, PatternFill
        sheet = doc.active
        if sheet not in doc.worksheets or sheet.max_row > 10000 or sheet.max_column > 256:
            raise ValueError("Select a worksheet within the supported size limits.")
        if args["cell"]:
            _assign(sheet[args["cell"]], _cell_value(content))
        else:
            rows = _rows(content)
            start = sheet.max_row + 1 if args["source"] else 1
            if start + len(rows) - 1 > 10000:
                raise ValueError("Sheet exceeds the supported row count.")
            for i, row in enumerate(rows, start):
                for j, value in enumerate(row, 1):
                    cell = sheet.cell(i, j)
                    _assign(cell, value)
                    if not args["source"]:
                        if i == 1:
                            cell.font = Font(bold=True, color="FFFFFF")
                            cell.fill = PatternFill("solid", fgColor="2252A4")
                        dim = sheet.column_dimensions[cell.column_letter]
                        dim.width = min(54, max(dim.width, len(str(value)) + 3))
            if not args["source"]:
                sheet.freeze_panes = "A2"
    else:
        for title, body in _slides(content):
            slide = doc.slides.add_slide(doc.slide_layouts[1])
            slide.shapes.title.text = title
            slide.placeholders[1].text = body


def _check_result(doc, suffix, args):
    content = args["content"]
    if suffix == ".docx":
        expected = [line.removeprefix("# ") for line in content.splitlines()]
        actual = [p.text for p in doc.paragraphs[-len(expected):]]
    elif suffix == ".xlsx":
        sheet = doc.active
        if args["cell"]:
            expected, actual = [_cell_value(content)], [sheet[args["cell"]].value]
        else:
            expected = _rows(content)
            actual = [[sheet.cell(i, j).value for j in range(1, len(row) + 1)]
                      for i, row in enumerate(expected, sheet.max_row - len(expected) + 1)]
    else:
        expected = _slides(content)
        actual = [(slide.shapes.title.text, slide.placeholders[1].text)
                  for slide in list(doc.slides)[-len(expected):]]
    if expected != actual:
        raise ValueError("Saved Office content differs from the requested change.")


def write_office(root: Path, name: str, args: dict) -> dict:
    from ..tools import _publish_new_file

    if args["source"] and not args["source_digest"]:
        raise ValueError("Missing source fingerprint.")
    _, target, source = prepare(PathPolicy(root), name, args)
    original = payload(source) if source else None
    if source and sha256(original).hexdigest() != args["source_digest"]:
        raise ValueError("The source changed after review.")
    suffix = target.suffix.lower()
    doc = _load(suffix, original)
    _apply(doc, suffix, args)
    buffer = BytesIO()
    doc.save(buffer)
    data = buffer.getvalue()
    if len(data) > MAX_BYTES:
        raise ValueError("The new document exceeds the size limit.")
    _check_result(_load(suffix, data), suffix, args)
    staged = None
    try:
        with NamedTemporaryFile(dir=target.parent, delete=False, suffix=".autopilot-tmp") as tmp:
            staged = Path(tmp.name)
            tmp.write(data)
        prepare(PathPolicy(root), name, args)
        _publish_new_file(staged, target, "The output already exists.")
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
    return {"path": str(target), "sha256": sha256(data).hexdigest(), "size_bytes": len(data),
            "text": f"Saved {target.name}.", "format": suffix[1:]}


def verify_office(path, name, args, data):
    if name == "mcp_office_read":
        return read_office(path) == data
    fresh = payload(path)
    if (data.get("path") != str(path) or data.get("size_bytes") != len(fresh)
            or data.get("sha256") != sha256(fresh).hexdigest()):
        return False
    _check_result(_load(path.suffix.lower(), fresh), path.suffix.lower(), args)
    return True

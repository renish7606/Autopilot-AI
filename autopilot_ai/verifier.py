"""Independent postcondition checks for filesystem, browser, and desktop tools."""

from pathlib import Path
import ipaddress
import csv
from io import StringIO
import os
import hashlib
import math
import subprocess
import time

from .contracts import ToolResult, Verification
from .browser import open_webpage
from .desktop import DesktopToolError, inspect_active_window, inspect_desktop_state
from .filename_matching import is_link, matches_filename
from urllib.parse import urlsplit   


def verify_command_execution(result: ToolResult) -> Verification:
    """Verify the command outcome from its structured process result."""
    if result.status != "success":
        return Verification(passed=False, summary="Command failed to execute.", evidence={"status": result.status, "error_code": result.error_code})
    out = result.output
    passed = isinstance(out.get("exit_code"), int) and out.get("timed_out") is False and out.get("exit_code") == 0
    summary = "Command completed successfully with exit code 0." if passed else f"Command finished with exit code {out.get('exit_code')} or timed out."
    return Verification(passed=passed, summary=summary, evidence=out)


def verify_app_launch(result: ToolResult) -> Verification:
    """Independently confirm that Windows still reports the launched process."""
    if result.status != "success":
        return Verification(passed=False, summary="Application did not launch successfully.", evidence={"status": result.status, "error_code": result.error_code})
    output = result.output
    pid = output.get("pid")
    executable = output.get("executable_path")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0 or not isinstance(executable, str) or not executable:
        return Verification(passed=False, summary="Application launch output was malformed.", evidence=output)
    if output.get("window_ref"):
        from .app_windows import WINDOW_ERRORS, launched, remembered_window
        ref = launched(output)
        if ref and ref.get("handle"):
            try:
                remembered_window(ref)
                return Verification(passed=True, summary="Confirmed the newly opened window and its process.",
                                    evidence={"pid": ref["pid"], "handle": ref["handle"]})
            except WINDOW_ERRORS:
                return Verification(passed=False, summary="The new window closed or changed during launch.")
    time.sleep(0.5)
    try:
        observation = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return Verification(passed=False, summary="Windows could not independently inspect the launched process.", evidence={"pid": pid, "error": str(exc)})
    expected_name = Path(executable).name.casefold()
    rows = list(csv.reader(StringIO(observation.stdout)))
    process_rows = [row for row in rows if len(row) >= 2]
    pid_matches = any(row[1] == str(pid) for row in process_rows)
    executable_matches = any(row[0].casefold() == expected_name for row in process_rows)
    passed = observation.returncode == 0 and any(
        row[1] == str(pid) and row[0].casefold() == expected_name for row in process_rows)
    return Verification(
        passed=passed,
        summary="Application launch independently verified by Windows process listing." if passed else "Windows did not find the launched process or executable.",
        evidence={"pid": pid, "expected_executable": expected_name, "tasklist_returncode": observation.returncode, "pid_matches": pid_matches, "executable_matches": executable_matches},
    )


def _foreground_window_title() -> str:
    """Read the current Windows foreground-window title without capturing a screenshot."""
    import win32gui

    handle = win32gui.GetForegroundWindow()
    return str(win32gui.GetWindowText(handle) or "") if handle else ""


def verify_pdf_open(result: ToolResult, file_path: Path) -> Verification:
    """Confirm Windows accepted the PDF and its viewer surfaced the file title."""
    if result.status != "success":
        return Verification(passed=False, summary="Windows did not accept the PDF open request.", evidence={"status": result.status, "error_code": result.error_code})
    output = result.output
    if (
        output.get("path") != str(file_path)
        or output.get("open_request_sent") is not True
        or not file_path.is_file()
        or file_path.is_symlink()
    ):
        return Verification(passed=False, summary="The PDF open request or file state could not be verified.", evidence={"path": str(file_path), "tool_output": output})
    expected = file_path.name.casefold()
    observed_titles: list[str] = []
    try:
        for attempt in range(10):
            title = _foreground_window_title()
            if title:
                observed_titles.append(title)
            if expected in title.casefold():
                return Verification(
                    passed=True,
                    summary="The active Windows viewer title identifies the requested PDF.",
                    evidence={"path": str(file_path), "window_title": title, "title_matches_file": True},
                )
            if attempt < 9:
                time.sleep(0.5)
    except Exception as exc:
        return Verification(passed=False, summary="Could not inspect the active Windows window to confirm the PDF opened.", evidence={"path": str(file_path), "error": str(exc)})
    return Verification(
        passed=False,
        summary="Windows accepted the request, but the active window did not identify the PDF; check whether a viewer opened in the background.",
        evidence={"path": str(file_path), "expected_filename": file_path.name, "observed_window_titles": observed_titles[-3:], "title_matches_file": False},
    )


def verify_file_contents(result: ToolResult, file_path: Path, max_characters: int, page_number: int | None) -> Verification:
    """Re-read the approved file and compare its digest and returned content slice."""
    if result.status != "success":
        return Verification(passed=False, summary="File read did not complete successfully.", evidence={"status": result.status, "error_code": result.error_code})
    try:
        if not file_path.is_file() or file_path.is_symlink():
            return Verification(passed=False, summary="The requested file is no longer a regular file.", evidence={"path": str(file_path)})
        payload = file_path.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        if file_path.suffix.casefold() == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(file_path)
            if reader.is_encrypted:
                return Verification(passed=False, summary="The PDF became encrypted before verification.")
            if page_number is not None:
                if page_number > len(reader.pages):
                    return Verification(passed=False, summary="The requested PDF page no longer exists.")
                fresh_content = reader.pages[page_number - 1].extract_text() or ""
            else:
                fresh_content = "\n".join(page.extract_text() or "" for page in reader.pages)
        else:
            if page_number is not None:
                return Verification(passed=False, summary="A page number was supplied for a non-PDF file.")
            fresh_content = file_path.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        return Verification(passed=False, summary="A fresh file read could not verify the returned content.", evidence={"error": str(exc)})
    output = result.output
    content_matches = output.get("content") == fresh_content[:max_characters]
    metadata_matches = (
        output.get("path") == str(file_path)
        and output.get("file_type") == ("pdf" if file_path.suffix.casefold() == ".pdf" else "text")
        and output.get("size_bytes") == len(payload)
        and output.get("sha256") == digest
        and output.get("page_number") == page_number
        and output.get("total_characters") == len(fresh_content)
        and output.get("truncated") is (len(fresh_content) > max_characters)
    )
    passed = content_matches and metadata_matches
    return Verification(
        passed=passed,
        summary="File contents independently verified from a fresh disk read." if passed else "Returned file content or metadata differs from a fresh disk read.",
        evidence={"path": str(file_path), "sha256": digest, "content_matches": content_matches, "metadata_matches": metadata_matches},
    )


def verify_directory_listing(result: ToolResult, directory: Path) -> Verification:
    if result.status != "success":
        return Verification(passed=False, summary="Tool did not complete successfully.", evidence={"status": result.status, "error_code": result.error_code})
    observed = result.output.get("items")
    if not isinstance(observed, list) or any(
        not isinstance(item, dict)
        or not isinstance(item.get("name"), str)
        or item.get("type") not in {"file", "directory", "symlink"}
        for item in observed
    ):
        return Verification(passed=False, summary="Tool output did not contain a valid entry list.")
    tool_items = sorted(observed, key=lambda item: item["name"].casefold())
    fresh_items = []
    try:
        for child in sorted(directory.iterdir(), key=lambda item: item.name.casefold()):
            if child.is_symlink():
                fresh_items.append({"name": child.name, "type": "symlink", "size_bytes": child.lstat().st_size})
            elif child.is_dir():
                fresh_items.append({"name": child.name, "type": "directory", "size_bytes": None})
            else:
                fresh_items.append({"name": child.name, "type": "file", "size_bytes": child.stat().st_size})
    except OSError as exc:
        return Verification(passed=False, summary="A fresh directory scan could not verify the listing.", evidence={"error": str(exc)})
    tool_names = [item["name"] for item in tool_items]
    fresh_names = [item["name"] for item in fresh_items]
    path_matches = result.output.get("path") == str(directory)
    count_matches = result.output.get("count") == len(tool_items) == len(fresh_items)
    passed = tool_items == fresh_items and path_matches and count_matches
    return Verification(
        passed=passed,
        summary="Workspace listing independently verified." if passed else "Workspace listing differs from a fresh filesystem scan.",
        evidence={
            "tool_names": tool_names,
            "fresh_names": fresh_names,
            "tool_items": tool_items,
            "fresh_items": fresh_items,
            "path_matches": path_matches,
            "count_matches": count_matches,
        },
    )


def verify_file_search(
    result: ToolResult,
    roots: list[Path],
    query: str,
    match_mode: str,
    max_results: int,
    extensions: list[str] | None = None,
) -> Verification:
    """Repeat a deterministic filename or extension scan across approved roots."""
    if result.status != "success":
        return Verification(passed=False, summary="Search tool did not complete successfully.", evidence={"status": result.status, "error_code": result.error_code})

    observed = result.output.get("matches")
    if not isinstance(observed, list) or any(not isinstance(item, str) for item in observed):
        return Verification(passed=False, summary="Search tool output did not contain a valid match list.")

    needle = query.casefold().strip()
    extensions = [extension.casefold() for extension in (extensions or [])]
    fresh: list[str] = []
    seen_matches: set[str] = set()
    scan_errors: list[str] = []
    visited = 0
    truncated = False
    for root in roots:
        def record_walk_error(error: OSError) -> None:
            scan_errors.append(str(error))

        for current, directories, files in os.walk(root, topdown=True, onerror=record_walk_error, followlinks=False):
            visited += len(directories) + len(files)
            if visited > 100_000:
                truncated = True
                break
            safe_directories = []
            for name in directories:
                directory = Path(current) / name
                try:
                    if is_link(directory):
                        scan_errors.append(f"Skipped symlink directory: {directory}")
                    else:
                        safe_directories.append(name)
                except OSError as exc:
                    scan_errors.append(str(exc))
            directories[:] = sorted(safe_directories, key=str.casefold)
            candidates = (name for name in files if matches_filename(name, needle, match_mode, extensions))
            for name in sorted(candidates, key=str.casefold):
                candidate = Path(current) / name
                try:
                    if is_link(candidate):
                        scan_errors.append(f"Skipped symlink file: {candidate}")
                        continue
                    resolved = candidate.resolve(strict=True)
                    resolved.relative_to(root)
                    full_path = str(resolved)
                except (OSError, RuntimeError, ValueError) as exc:
                    scan_errors.append(str(exc))
                    continue
                match_key = os.path.normcase(full_path)
                if match_key in seen_matches:
                    continue
                seen_matches.add(match_key)
                fresh.append(full_path)
                if len(fresh) > max_results:
                    truncated = True
                    break
            if truncated:
                break
        if truncated:
            break

    fresh = sorted(fresh[:max_results], key=str.casefold)
    observed_sorted = sorted(observed, key=str.casefold)
    output_errors = result.output.get("errors", [])
    complete = not truncated and not scan_errors and not output_errors
    output_consistent = (
        result.output.get("query") == query
        and result.output.get("match_mode") == match_mode
        and result.output.get("extensions", []) == extensions
        and result.output.get("roots") == [str(root) for root in roots]
        and result.output.get("count") == len(observed)
        and result.output.get("truncated") == truncated
        and result.output.get("complete") is complete
    )
    passed = observed_sorted == fresh and output_consistent and complete
    if passed:
        summary = "Filename search independently verified within the approved search scope."
    elif not complete:
        summary = "Search was incomplete because a scan limit or filesystem access error was encountered."
    else:
        summary = "Search output differs from a fresh filesystem scan."
    return Verification(
        passed=passed,
        summary=summary,
        evidence={
            "tool_matches": observed_sorted,
            "fresh_matches": fresh,
            "truncated": truncated,
            "scan_errors": scan_errors,
            "tool_errors": output_errors,
            "entries_rechecked": min(visited, 100_000),
        },
    )


def verify_created_directory(result: ToolResult, destination: Path) -> Verification:
    exists = destination.is_dir() and not destination.is_symlink()
    output_matches = result.output.get("path") == str(destination) and result.output.get("created") is True
    passed = result.status == "success" and exists and output_matches
    return Verification(passed=passed, summary="Created directory independently verified." if passed else "Created directory could not be verified.", evidence={"path": str(destination), "is_directory": exists, "tool_output_matches": output_matches})


def verify_copied_file(result: ToolResult, source: Path, destination: Path) -> Verification:
    if result.status != "success" or not destination.is_file() or destination.is_symlink():
        return Verification(passed=False, summary="Copied file is missing or the tool failed.", evidence={"destination": str(destination), "exists": destination.is_file()})
    def file_digest(path: Path) -> tuple[int, str]:
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
        return size, digest.hexdigest()
    try:
        source_size, source_hash = file_digest(source)
        dest_size, dest_hash = file_digest(destination)
    except OSError as exc:
        return Verification(passed=False, summary="Could not independently read the source and copied file.", evidence={"error": str(exc)})
    output_matches = (result.output.get("source") == str(source) and result.output.get("destination") == str(destination)
                      and result.output.get("size_bytes") == dest_size and result.output.get("sha256") == dest_hash)
    passed = source_size == dest_size and source_hash == dest_hash and output_matches
    return Verification(passed=passed, summary="Copied file content independently verified by SHA-256." if passed else "Copied file differs from source or tool output.", evidence={"source_size_bytes": source_size, "destination_size_bytes": dest_size, "source_sha256": source_hash, "destination_sha256": dest_hash, "tool_output_matches": output_matches})


def verify_written_file(result: ToolResult, destination: Path, content: str, mode: str) -> Verification:
    if result.status != "success" or not destination.is_file() or destination.is_symlink():
        return Verification(passed=False, summary="Written file is missing or the tool failed.", evidence={"path": str(destination), "exists": destination.is_file()})
    try:
        content_bytes = content.encode("utf-8")
        digest = hashlib.sha256()
        size_bytes = 0
        observed_content = bytearray()
        tail = bytearray()
        with destination.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
                size_bytes += len(chunk)
                if mode in {"create_new", "overwrite"} and len(observed_content) <= len(content_bytes):
                    observed_content.extend(chunk[:len(content_bytes) + 1 - len(observed_content)])
                elif mode == "append" and content_bytes:
                    tail.extend(chunk)
                    if len(tail) > len(content_bytes):
                        del tail[:-len(content_bytes)]
    except OSError as exc:
        return Verification(passed=False, summary="Could not independently read the written file.", evidence={"path": str(destination), "error": str(exc)})
    digest_text = digest.hexdigest()
    if mode in {"create_new", "overwrite"}:
        content_matches = size_bytes == len(content_bytes) and bytes(observed_content) == content_bytes
    else:
        content_matches = not content_bytes or bytes(tail) == content_bytes
    output_matches = (
        result.output.get("path") == str(destination)
        and result.output.get("mode") == mode
        and result.output.get("bytes_written") == len(content_bytes)
        and result.output.get("size_bytes") == size_bytes
        and result.output.get("sha256") == digest_text
    )
    passed = content_matches and output_matches
    return Verification(
        passed=passed,
        summary="Written file independently verified by disk read and SHA-256." if passed else "Written file content or digest differs from the requested result.",
        evidence={"path": str(destination), "size_bytes": size_bytes, "sha256": digest_text, "content_matches": content_matches, "tool_output_matches": output_matches},
    )


def verify_semantic_search(
    result: ToolResult,
    query: str,
    approved_roots: tuple[Path, ...] | list[Path],
) -> Verification:
    """Check search structure and confirm returned snippets still exist in approved files."""
    if result.status != "success":
        return Verification(
            passed=False,
            summary=f"Semantic search failed: {result.error_code or 'unknown error'}.",
            evidence={"status": result.status, "error_code": result.error_code},
        )

    output = result.output
    rows = output.get("results")
    total_chunks = output.get("total_indexed_chunks")
    if (
        output.get("query") != query.strip()
        or not isinstance(rows, list)
        or not isinstance(total_chunks, int)
        or isinstance(total_chunks, bool)
        or total_chunks < 0
        or len(rows) > 20
    ):
        return Verification(passed=False, summary="Semantic search returned malformed or inconsistent output.")

    roots: list[Path] = []
    try:
        roots = [Path(root).resolve(strict=True) for root in approved_roots]
    except (OSError, RuntimeError) as exc:
        return Verification(passed=False, summary="Approved search roots could not be rechecked.", evidence={"error": str(exc)})

    note = output.get("note")
    if not rows:
        if note is not None and not isinstance(note, str):
            return Verification(passed=False, summary="Semantic search returned an invalid empty-result note.")
        return Verification(
            passed=True,
            summary=note or "Semantic search completed with no matching files.",
            evidence={"query": query, "result_count": 0, "total_indexed_chunks": total_chunks},
        )

    try:
        from .rag.indexer import _extract_text
    except ImportError as exc:
        return Verification(passed=False, summary="Could not load the file reader for semantic-search verification.", evidence={"error": str(exc)})

    seen_paths: set[str] = set()
    previous_score = math.inf
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            return Verification(passed=False, summary="Semantic search returned a malformed file result.", evidence={"invalid_rank": index})
        path_value = row.get("file_path")
        file_name = row.get("file_name")
        snippet = row.get("top_snippet")
        score = row.get("best_score")
        if (
            not isinstance(path_value, str)
            or not isinstance(file_name, str)
            or not isinstance(snippet, str)
            or not snippet
            or not isinstance(score, (int, float))
            or isinstance(score, bool)
            or not math.isfinite(score)
            or not -1.0 <= score <= 1.0
            or score > previous_score
        ):
            return Verification(passed=False, summary="Semantic search returned an invalid or unsorted match.", evidence={"invalid_rank": index})
        previous_score = float(score)
        candidate = Path(path_value)
        try:
            if candidate.is_symlink():
                raise ValueError("The matched file is a symbolic link.")
            resolved = candidate.resolve(strict=True)
            relative_roots = []
            for root in roots:
                try:
                    relative_roots.append((root, resolved.relative_to(root)))
                except ValueError:
                    continue
            if not resolved.is_file() or not relative_roots:
                raise ValueError("The matched file is missing or outside approved directories.")
            root, relative = relative_roots[0]
            cursor = root
            for component in relative.parts:
                cursor = cursor / component
                if cursor.is_symlink():
                    raise ValueError("The matched path contains a symbolic link.")
        except (OSError, RuntimeError, ValueError) as exc:
            return Verification(
                passed=False,
                summary="A semantic-search match is no longer a regular file under an approved root.",
                evidence={"path": path_value, "error": str(exc)},
            )
        path_key = os.path.normcase(str(resolved))
        if path_key in seen_paths or file_name != resolved.name:
            return Verification(passed=False, summary="Semantic-search file paths or names are duplicated or inconsistent.", evidence={"path": path_value})
        seen_paths.add(path_key)
        fresh_text = _extract_text(resolved)
        if fresh_text is None or snippet not in fresh_text:
            return Verification(
                passed=False,
                summary="A returned snippet no longer matches the current contents of its file; re-index the approved folders.",
                evidence={"path": str(resolved), "snippet_matches_current_file": False},
            )

    top = rows[0]
    return Verification(
        passed=True,
        summary=f"Verified {len(rows)} semantic match(es) against current content in approved files. Top match: {top['file_name']} (score {top['best_score']:.2f}).",
        evidence={
            "query": query,
            "result_count": len(rows),
            "top_file": top["file_path"],
            "top_score": top["best_score"],
            "approved_paths_checked": len(seen_paths),
            "snippets_checked": len(seen_paths),
        },
    )


def verify_web_search(result: ToolResult, requested_query: str, max_results: int) -> Verification:
    """Independently validate the returned search payload and public result URLs."""
    if result.status != "success":
        return Verification(passed=False, summary="Web search did not complete successfully.", evidence={"status": result.status, "error_code": result.error_code})
    output = result.output
    rows = output.get("results")
    if (
        output.get("query") != requested_query.strip()
        or output.get("provider") != "DDGS multi-provider metasearch"
        or not isinstance(rows, list)
        or len(rows) > max_results
        or output.get("count") != len(rows)
    ):
        return Verification(passed=False, summary="Search results did not match the requested query or result limit.")
    seen: set[str] = set()
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict) or row.get("rank") != index:
            return Verification(passed=False, summary="Search result ranking or record structure is invalid.", evidence={"invalid_rank": index})
        title, url, snippet = row.get("title"), row.get("url"), row.get("snippet")
        if not all(isinstance(value, str) for value in (title, url, snippet)) or not title.strip():
            return Verification(passed=False, summary="A search result is missing its title, URL, or snippet.", evidence={"invalid_rank": index})
        try:
            parsed = urlsplit(url)
        except ValueError:
            return Verification(passed=False, summary="A search result contains an invalid URL.", evidence={"invalid_rank": index, "url": url})
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            return Verification(passed=False, summary="A search result contains an invalid or unsafe URL.", evidence={"invalid_rank": index, "url": url})
        host = parsed.hostname.rstrip(".").casefold()
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            return Verification(passed=False, summary="A search result contains a local or internal hostname.", evidence={"invalid_rank": index, "url": url})
        try:
            if not ipaddress.ip_address(host).is_global:
                return Verification(passed=False, summary="A search result contains a non-public IP address.", evidence={"invalid_rank": index, "url": url})
        except ValueError:
            if "." not in host:
                return Verification(passed=False, summary="A search result contains an invalid hostname.", evidence={"invalid_rank": index, "url": url})
        if url.casefold() in seen:
            return Verification(passed=False, summary="Search results contain a duplicate URL.", evidence={"url": url})
        seen.add(url.casefold())
    return Verification(
        passed=True,
        summary=f"DDGS returned {len(rows)} well-formed result(s); query, ranking, result count, and public-link format were checked.",
        evidence={"query_matches": True, "result_count": len(rows), "max_results": max_results, "unique_urls": len(seen)},
    )


def verify_webpage_open(result: ToolResult, requested_url: str) -> Verification:
    if result.status != "success":
        return Verification(passed=False, summary="Browser navigation did not complete successfully.", evidence={"status": result.status, "error_code": result.error_code})
    observed = result.output
    required = (
        observed.get("requested_url") == requested_url,
        isinstance(observed.get("url"), str),
        isinstance(observed.get("title"), str),
        isinstance(observed.get("text"), str) and bool(observed.get("text", "").strip()),
        isinstance(observed.get("http_status"), int),
    )
    if not all(required) or not 200 <= observed.get("http_status", 0) < 400:
        return Verification(
            passed=False,
            summary="Browser output did not match the requested URL or contain a valid successful page response.",
            evidence={
                "requested_url": requested_url,
                "reported_requested_url": observed.get("requested_url"),
                "http_status": observed.get("http_status"),
            },
        )
    try:
        fresh = open_webpage(requested_url)
    except Exception as exc:
        return Verification(passed=False, summary="A fresh browser load could not independently verify the page.", evidence={"error": str(exc)})
    if (
        not isinstance(fresh, dict)
        or fresh.get("requested_url") != requested_url
        or not isinstance(fresh.get("url"), str)
        or not isinstance(fresh.get("title"), str)
        or not isinstance(fresh.get("text"), str)
        or not isinstance(fresh.get("http_status"), int)
    ):
        return Verification(
            passed=False,
            summary="The fresh browser result did not contain a valid page observation.",
            evidence={"requested_url": requested_url, "fresh_observation": fresh},
        )
    same_url = fresh["url"].rstrip("/").casefold() == observed["url"].rstrip("/").casefold()
    same_title = fresh["title"] == observed["title"]
    same_status = fresh["http_status"] == observed["http_status"]
    visible_text_present = bool(fresh["text"].strip()) and bool(observed["text"].strip())
    passed = 200 <= fresh["http_status"] < 400 and same_url and same_status and visible_text_present
    return Verification(
        passed=passed,
        summary="Page load independently verified in a fresh browser context." if passed else "A fresh page load differed from the original navigation or contained no visible text.",
        evidence={
            "first_url": observed["url"],
            "fresh_url": fresh["url"],
            "first_title": observed["title"],
            "fresh_title": fresh["title"],
            "first_http_status": observed["http_status"],
            "fresh_http_status": fresh["http_status"],
            "url_matches": same_url,
            "title_matches": same_title,
            "status_matches": same_status,
            "visible_text_present": visible_text_present,
        },
    )


def verify_desktop_action(
    result: ToolResult,
    action_type: str,
    x: int | None = None,
    y: int | None = None,
) -> Verification:
    """Recheck screen geometry, cursor position, and the foreground window."""
    if result.status != "success":
        return Verification(passed=False, summary="Desktop action did not execute successfully.", evidence={"status": result.status, "error_code": result.error_code})
    output = result.output
    before, after = output.get("before"), output.get("after")
    if output.get("action_type") != action_type or not isinstance(before, dict) or not isinstance(after, dict):
        return Verification(passed=False, summary="Desktop action returned malformed state evidence.", evidence=output)
    try:
        fresh = inspect_desktop_state()
    except DesktopToolError as exc:
        return Verification(passed=False, summary="A fresh desktop-state check could not verify the action.", evidence={"error": str(exc)})
    dimensions_match = (
        fresh.get("screen_width") == before.get("screen_width") == after.get("screen_width")
        and fresh.get("screen_height") == before.get("screen_height") == after.get("screen_height")
    )
    active_window_valid = (
        isinstance(before.get("foreground_window"), int)
        and before.get("foreground_window") != 0
        and isinstance(after.get("foreground_window"), int)
        and after.get("foreground_window") != 0
        and fresh.get("foreground_window") != 0
    )
    pointer_action = action_type in {"click", "double_click", "right_click"}
    active_window_unchanged = active_window_valid and (
        pointer_action or before.get("foreground_window") == after.get("foreground_window") == fresh.get("foreground_window")
    )
    cursor_in_bounds = (
        isinstance(fresh.get("cursor_x"), int)
        and isinstance(fresh.get("cursor_y"), int)
        and 0 <= fresh["cursor_x"] < fresh.get("screen_width", 0)
        and 0 <= fresh["cursor_y"] < fresh.get("screen_height", 0)
    )
    cursor_matches = True
    if pointer_action:
        cursor_matches = (
            isinstance(x, int) and not isinstance(x, bool)
            and isinstance(y, int) and not isinstance(y, bool)
            and fresh.get("cursor_x") == x and fresh.get("cursor_y") == y
            and 0 < x < fresh.get("screen_width", 0) - 1
            and 0 < y < fresh.get("screen_height", 0) - 1
        )
    passed = dimensions_match and active_window_unchanged and cursor_in_bounds and cursor_matches
    return Verification(
        passed=passed,
        summary="Desktop action postconditions independently verified." if passed else "The cursor, screen bounds, or foreground window did not match the desktop action postconditions.",
        evidence={
            "fresh_state": fresh,
            "dimensions_match": dimensions_match,
            "active_window_unchanged_or_valid_for_pointer": active_window_unchanged,
            "cursor_in_bounds": cursor_in_bounds,
            "cursor_matches_requested_position": cursor_matches,
        },
    )


def verify_desktop_inspection(result: ToolResult) -> Verification:
    if result.status != "success":
        return Verification(passed=False, summary="Desktop inspection did not complete successfully.", evidence={"status": result.status, "error_code": result.error_code})
    output = result.output
    if output.get("backend") == "uia":
        controls = output.get("controls")
        controls_returned = output.get("controls_returned")
        controls_limit = output.get("controls_limit", 60)
        controls_skipped = output.get("controls_skipped", 0)
        controls_truncated = output.get("controls_truncated")
        controls_valid = (
            isinstance(controls, list)
            and isinstance(controls_returned, int)
            and not isinstance(controls_returned, bool)
            and controls_returned == len(controls)
            and isinstance(controls_limit, int)
            and not isinstance(controls_limit, bool)
            and 1 <= controls_limit <= 100
            and controls_returned <= controls_limit
            and isinstance(controls_skipped, int)
            and not isinstance(controls_skipped, bool)
            and controls_skipped >= 0
            and isinstance(controls_truncated, bool)
            and all(
                isinstance(control, dict)
                and isinstance(control.get("name"), str)
                and isinstance(control.get("control_type"), str)
                and isinstance(control.get("automation_id"), str)
                for control in controls
            )
        )
        if not controls_valid:
            return Verification(
                passed=False,
                summary="UI Automation returned a malformed or inconsistent control list.",
                evidence={
                    "controls_returned": controls_returned,
                    "actual_control_count": len(controls) if isinstance(controls, list) else None,
                    "controls_limit": controls_limit,
                    "controls_skipped": controls_skipped,
                    "controls_truncated": controls_truncated,
                },
            )
        try:
            fresh = inspect_active_window(max_controls=controls_limit, screenshot_fallback=False)
        except DesktopToolError as exc:
            return Verification(passed=False, summary="A fresh UI Automation read could not verify the window.", evidence={"error": str(exc)})
        same_window = (
            fresh.get("window_handle") == output.get("window_handle")
            and fresh.get("window_title") == output.get("window_title")
            and fresh.get("process_id") == output.get("process_id")
        )
        return Verification(
            passed=same_window,
            summary="Active window independently verified with UI Automation." if same_window else "The active window changed before verification.",
            evidence={
                "window_handle": output.get("window_handle"),
                "fresh_window_handle": fresh.get("window_handle"),
                "window_title": output.get("window_title"),
                "fresh_window_title": fresh.get("window_title"),
                "process_id": output.get("process_id"),
                "fresh_process_id": fresh.get("process_id"),
                "same_window": same_window,
                "controls_returned": controls_returned,
                "controls_skipped": controls_skipped,
                "controls_truncated": controls_truncated,
                "controls_limit": controls_limit,
            },
        )
    if output.get("backend") == "pyautogui_screenshot":
        path = Path(str(output.get("screenshot_path", ""))).resolve()
        screenshot_root = (Path(__file__).resolve().parents[1] / "down" / "screenshots").resolve()
        try:
            path.relative_to(screenshot_root)
            from PIL import Image
            with Image.open(path) as image:
                width, height = image.size
                image.verify()
        except (OSError, ValueError, ImportError) as exc:
            return Verification(passed=False, summary="The saved screenshot could not be independently opened.", evidence={"screenshot_path": str(path), "error": str(exc)})
        dimensions_match = width == output.get("width") and height == output.get("height")
        rect = output.get("window_rect")
        rect_valid = (
            isinstance(rect, list)
            and len(rect) == 4
            and all(isinstance(value, int) and not isinstance(value, bool) for value in rect)
            and rect[2] > rect[0]
            and rect[3] > rect[1]
        )
        rect_dimensions_match = rect_valid and width == rect[2] - rect[0] and height == rect[3] - rect[1]
        try:
            import win32gui

            active_handle = int(win32gui.GetForegroundWindow())
        except Exception as exc:
            return Verification(passed=False, summary="The active window could not be rechecked after screenshot capture.", evidence={"screenshot_path": str(path), "error": str(exc)})
        same_window = active_handle != 0 and active_handle == output.get("window_handle")
        passed = dimensions_match and rect_dimensions_match and same_window
        summary = "Active-window screenshot independently verified." if passed else "Screenshot dimensions, captured window bounds, or active-window identity could not be verified."
        return Verification(
            passed=passed,
            summary=summary,
            evidence={
                "screenshot_path": str(path),
                "width": width,
                "height": height,
                "dimensions_match": dimensions_match,
                "window_rect": rect,
                "rect_dimensions_match": rect_dimensions_match,
                "captured_window_handle": output.get("window_handle"),
                "fresh_window_handle": active_handle,
                "same_window": same_window,
            },
        )
    return Verification(passed=False, summary="Desktop result used an unknown inspection backend.")

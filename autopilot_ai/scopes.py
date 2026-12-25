"""Resolve user-facing file and folder names inside the current approved roots."""

import os
import stat
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from .policy import PathPolicy, PolicyError
from .filename_matching import is_link, matching_names


class AmbiguousSearchScope(ValueError):
    def __init__(self, folder: str, candidates: list[Path]) -> None:
        super().__init__(folder)
        self.folder = folder
        self.candidates = candidates


class AmbiguousReadFile(ValueError):
    def __init__(self, requested: str, candidates: list[Path], *, suggestions=False) -> None:
        super().__init__(requested)
        self.requested = requested
        self.candidates = candidates
        self.suggestions = suggestions


def _suggest_files(policy, requested):
    """Only suggest nearby names in the requested folder. Never pick one automatically."""
    if not requested.suffix or not 3 <= len(requested.stem) <= 120 or ".." in requested.parts:
        return []
    suggestions = {}
    matcher = SequenceMatcher(b=requested.stem.casefold())
    for index, root in enumerate(policy.approved_roots):
        if requested.is_absolute() and not requested.is_relative_to(root):
            continue
        parent = requested.parent.relative_to(root) if requested.is_absolute() else requested.parent
        try:
            folder = policy.resolve(str(parent), index)
            if folder != root / parent:
                continue
            for count, candidate in enumerate(folder.iterdir()):
                if count >= 3000:
                    break
                if candidate.suffix.lower() != requested.suffix.lower() or len(candidate.stem) > 150:
                    continue
                matcher.set_seq1(candidate.stem.casefold())
                if matcher.quick_ratio() < .75 or matcher.ratio() < .72:
                    continue
                if not is_link(candidate) and candidate.is_file():
                    suggestions[candidate] = matcher.ratio()
        except (OSError, ValueError, RuntimeError):
            continue
    return sorted(suggestions, key=lambda p: (-suggestions[p], str(p)))[:5]


def _resolve_read_scope(policy: PathPolicy, arguments: dict[str, Any]) -> dict[str, Any]:
    """Resolve a read request to one regular file under an approved root."""
    requested_text = str(arguments["path"])
    requested = Path(requested_text).expanduser()
    matches: dict[str, tuple[Path, int, str]] = {}
    if requested.is_absolute() or requested.drive:
        try:
            if not any(requested.is_relative_to(root) for root in policy.approved_roots) or ".." in requested.parts:
                raise PolicyError("File must be inside an approved directory.")
            absolute = requested.resolve(strict=True)
            if absolute != requested or is_link(requested):
                raise PolicyError("The selected file path now points to a different location.")
        except FileNotFoundError as exc:
            if suggestions := _suggest_files(policy, requested):
                raise AmbiguousReadFile(requested.name, suggestions, suggestions=True) from exc
            raise PolicyError("The requested file does not exist or cannot be resolved.") from exc
        except (OSError, RuntimeError) as exc:
            raise PolicyError("The requested file does not exist or cannot be resolved.") from exc
        for index, root in enumerate(policy.approved_roots):
            try:
                relative = absolute.relative_to(root)
            except ValueError:
                continue
            relative_text = str(relative) if relative.parts else "."
            candidate = policy.resolve_path(relative_text, index)
            if candidate == absolute and candidate.is_file():
                matches[str(candidate).casefold()] = (candidate, index, relative_text)
    else:
        for index, root in enumerate(policy.approved_roots):
            try:
                candidate = policy.resolve_path(requested_text, index)
            except (PolicyError, OSError):
                continue
            if candidate.is_file():
                matches[str(candidate).casefold()] = (candidate, index, requested_text)

        if len(requested.parts) == 1 and not matches:
            for index, root in enumerate(policy.approved_roots):
                for current, directories, files in os.walk(root, followlinks=False):
                    current_path = Path(current)
                    directories.sort(key=str.casefold)
                    directories[:] = [
                        name for name in directories
                        if not is_link(current_path / name)
                    ]
                    for filename in matching_names(files, requested.name, "exact", []):
                        candidate = current_path / filename
                        if candidate.is_symlink() or not candidate.is_file():
                            continue
                        relative_text = str(candidate.relative_to(root))
                        try:
                            safe_candidate = policy.resolve_path(relative_text, index)
                        except (PolicyError, OSError):
                            continue
                        matches[str(safe_candidate).casefold()] = (safe_candidate, index, relative_text)

    candidates = list(matches.values())
    if not candidates:
        if suggestions := _suggest_files(policy, requested):
            raise AmbiguousReadFile(requested.name, suggestions, suggestions=True)
        raise PolicyError(
            f"No file named '{requested.name}' was found inside the approved directories. "
            "Set --workspace or approve the directory containing the file."
        )
    if len(candidates) > 1:
        raise AmbiguousReadFile(requested_text, [candidate[0] for candidate in candidates])
    file_path, root_index, relative_path = candidates[0]
    return {**arguments, "path": relative_path, "root_index": root_index}


def _resolve_search_scope(policy: PathPolicy, arguments: dict[str, Any]) -> dict[str, Any]:
    """Resolve a named folder only when it identifies one approved location."""
    path = str(arguments.get("path", "."))
    if path in ("", ".") or arguments.get("root_index") is None:
        return arguments

    requested = Path(path).expanduser()
    if requested.is_absolute() or requested.drive:
        try:
            absolute = requested.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise PolicyError("The requested folder does not exist or cannot be resolved.") from exc
        scoped_locations: list[tuple[int, str]] = []
        for index, root in enumerate(policy.approved_roots):
            try:
                relative = absolute.relative_to(root)
            except ValueError:
                continue
            relative_text = str(relative) if relative.parts else "."
            scoped = policy.resolve_path(relative_text, index)
            if scoped == absolute and scoped.is_dir():
                scoped_locations.append((index, relative_text))
        unique_locations = list(dict.fromkeys(scoped_locations))
        if len(unique_locations) != 1:
            raise PolicyError("The absolute folder path must identify one location inside an approved directory.")
        root_index, relative_path = unique_locations[0]
        return {**arguments, "path": relative_path, "root_index": root_index}

    candidates: list[tuple[Path, int, str]] = []
    for index, root in enumerate(policy.approved_roots):
        # A request such as 'in ML folder' can refer to an approved root named
        # ML itself, or to a child folder ML beneath an approved root.
        if len(requested.parts) == 1 and requested.parts[0].casefold() == root.name.casefold():
            candidates.append((root, index, "."))
        try:
            scoped = policy.resolve_path(path, index)
        except OSError as exc:
            raise PolicyError(f"Could not inspect the requested folder under approved root {root}: {exc}") from exc
        try:
            scoped_info = scoped.stat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError as exc:
            raise PolicyError(f"Could not inspect the requested folder under approved root {root}: {exc}") from exc
        if stat.S_ISDIR(scoped_info.st_mode):
            candidates.append((scoped, index, path))

    unique: dict[str, tuple[Path, int, str]] = {}
    for candidate in candidates:
        unique[str(candidate[0]).casefold()] = candidate
    candidates = list(unique.values())
    if not candidates:
        raise PolicyError(f"No folder named '{path}' was found in the approved directories.")
    if len(candidates) > 1:
        raise AmbiguousSearchScope(path, [candidate[0] for candidate in candidates])
    selected, root_index, relative_path = candidates[0]
    return {**arguments, "path": relative_path, "root_index": root_index}

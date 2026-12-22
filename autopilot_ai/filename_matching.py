"""Shared deterministic filename matching for search and verification."""

from pathlib import Path
import stat


def is_link(path: Path) -> bool:
    """Exclude symlinks and Windows junctions, including on Python 3.10."""
    if path.is_symlink():
        return True
    return bool(getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def matching_names(files: list[str], query: str, match_mode: str, extensions: list[str]) -> list[str]:
    """Filter basenames before sorting or performing filesystem operations."""
    if extensions:
        suffixes = frozenset(extension.casefold() for extension in extensions)

        def matches(name: str) -> bool:
            stem, dot, suffix = name.rpartition(".")
            return bool(stem and dot and suffix and ("." + suffix.casefold()) in suffixes)
    else:
        needle = query.casefold().strip()

        def matches(name: str) -> bool:
            folded = name.casefold()
            return folded == needle if match_mode == "exact" else needle in folded
    return sorted(filter(matches, files), key=str.casefold)


def matches_filename(name: str, query: str, match_mode: str, extensions: tuple[str, ...] | list[str] = ()) -> bool:
    if extensions:
        return Path(name).suffix.casefold() in {ext.casefold() for ext in extensions}
    needle = query.casefold().strip()
    return name.casefold() == needle if match_mode == "exact" else needle in name.casefold()

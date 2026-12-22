"""Extract, chunk, embed, and store text from approved workspace roots."""

from __future__ import annotations

import hashlib
from io import BytesIO
import os
from threading import Lock
from pathlib import Path
from typing import Any

from ..filename_matching import is_link
from .embedder import EMBED_MODEL, CHUNK_OVERLAP, CHUNK_SIZE, chunk_text, embed_texts
from .store import collection_stats, delete_file_chunks, index_manifest, upsert_chunks

_INDEXABLE_SUFFIXES = frozenset({
    ".txt", ".md", ".markdown", ".rst", ".log", ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".csv", ".tsv", ".html", ".htm", ".css",
    ".xml", ".sql", ".sh", ".ps1", ".bat", ".cmd", ".c", ".h", ".cpp", ".hpp", ".cs", ".java",
    ".go", ".rs", ".rb", ".php",
})
_MAX_FILE_BYTES = 500_000
_SKIPPED_DIRECTORY_NAMES = frozenset({"__pycache__", "node_modules", ".venv", "venv", "env", ".tox"})


def _extract_text(file_path: Path) -> str | None:
    """Read supported UTF-8 text or extract PDF text; ignore encrypted/bad PDFs."""
    try:
        return _decode(file_path.suffix.casefold(), file_path.read_bytes())
    except OSError:
        return None


def _decode(suffix: str, data: bytes) -> str | None:
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(BytesIO(data))
            if reader.is_encrypted:
                return None
            return "\n".join(page.extract_text() or "" for page in reader.pages)
        except Exception:
            return None
    if suffix not in _INDEXABLE_SUFFIXES:
        return None
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


_index_lock = Lock()


def _signature(data: bytes) -> str:
    return f"v1:{EMBED_MODEL}:{CHUNK_SIZE}:{CHUNK_OVERLAP}:{hashlib.sha256(data).hexdigest()}"


def _embed_chunks(chunks: list[str], batch_size: int) -> list[list[float]]:
    embeddings: list[list[float]] = []
    for start in range(0, len(chunks), batch_size):
        embeddings.extend(embed_texts(chunks[start:start + batch_size]))
    if len(embeddings) != len(chunks):
        raise RuntimeError("Ollama returned an unexpected number of embeddings.")
    return embeddings


def index_workspace(
    workspace: Path,
    extra_dirs: list[Path] | None = None,
    batch_size: int = 10,
) -> dict[str, Any]:
    """Refresh the supplied roots. Never prune an unrelated or unreadable root."""
    if not _index_lock.acquire(blocking=False):
        raise RuntimeError("An index update is already running.")
    try:
        return _refresh(workspace, extra_dirs, batch_size)
    finally:
        _index_lock.release()


def _refresh(workspace: Path, extra_dirs: list[Path] | None, batch_size: int) -> dict[str, Any]:
    if not isinstance(batch_size, int) or isinstance(batch_size, bool) or batch_size < 1:
        raise ValueError("batch_size must be a positive integer.")

    roots: list[Path] = []
    errors: list[str] = []
    seen_roots: set[str] = set()
    for configured_root in [workspace, *(extra_dirs or [])]:
        try:
            root = Path(configured_root).expanduser().resolve(strict=True)
            if not root.is_dir():
                errors.append(f"Approved indexing root is not a directory: {root}")
                continue
            key = os.path.normcase(str(root))
            if key not in seen_roots:
                roots.append(root)
                seen_roots.add(key)
        except (OSError, RuntimeError) as exc:
            errors.append(f"Could not open approved indexing root {configured_root}: {exc}")

    manifest = index_manifest()
    indexed = unchanged = removed = skipped = 0
    seen_files: set[str] = set()
    scanned_roots: set[str] = set()
    # Batch short documents together, keeping only one batch plus the current file.
    pending: list[tuple[str, str, str, list[str]]] = []
    pending_count = 0
    embedding_error = False

    def flush() -> None:
        nonlocal indexed, skipped, pending_count, embedding_error
        if not pending:
            return
        try:
            vectors = _embed_chunks([text for _, _, _, chunks in pending for text in chunks], batch_size)
        except Exception as exc:
            errors.append(f"Embedding stopped. Refresh again when the model is available. {exc}")
            skipped += len(pending)
            embedding_error = True
        else:
            offset = 0
            for path, root_name, signature, chunks in pending:
                end = offset + len(chunks)
                try:
                    upsert_chunks(path, chunks, vectors[offset:end], root_path=root_name, signature=signature)
                    indexed += 1
                except RuntimeError as exc:
                    errors.append(str(exc))
                    skipped += 1
                offset = end
        pending.clear()
        pending_count = 0

    for root in roots:
        root_name = str(root)
        scanned_roots.add(root_name)

        def record_walk_error(error: OSError) -> None:
            scanned_roots.discard(root_name)
            errors.append(f"Could not scan a folder under {root}: {error}")

        for current, directories, filenames in os.walk(root, topdown=True, followlinks=False, onerror=record_walk_error):
            current_path = Path(current)
            safe_directories = []
            for name in sorted(directories, key=str.casefold):
                if name.casefold() in _SKIPPED_DIRECTORY_NAMES or name.startswith("."):
                    continue
                try:
                    if not is_link(current_path / name):
                        safe_directories.append(name)
                except OSError as exc:
                    record_walk_error(exc)
            directories[:] = safe_directories

            for filename in sorted(filenames, key=str.casefold):
                file_path = current_path / filename
                suffix = file_path.suffix.casefold()
                if suffix != ".pdf" and suffix not in _INDEXABLE_SUFFIXES:
                    continue
                try:
                    if is_link(file_path):
                        skipped += 1
                        continue
                    canonical = file_path.resolve(strict=True)
                    canonical.relative_to(root)
                    path = str(canonical)
                    if path in seen_files:
                        continue
                    if not canonical.is_file() or canonical.stat().st_size > _MAX_FILE_BYTES:
                        skipped += 1
                        continue
                    with canonical.open("rb") as stream:
                        data = stream.read(_MAX_FILE_BYTES + 1)
                except (OSError, RuntimeError, ValueError) as exc:
                    scanned_roots.discard(root_name)
                    errors.append(f"{filename}: {exc}")
                    skipped += 1
                    continue
                if len(data) > _MAX_FILE_BYTES:
                    skipped += 1
                    continue
                signature = _signature(data)
                if manifest.get(path) == (root_name, signature):
                    seen_files.add(path)
                    unchanged += 1
                    continue
                text = _decode(suffix, data)
                if not text or not text.strip():
                    skipped += 1
                    continue
                seen_files.add(path)
                if embedding_error:
                    skipped += 1
                    continue
                chunks = chunk_text(text, CHUNK_SIZE, CHUNK_OVERLAP)
                pending.append((path, root_name, signature, chunks))
                pending_count += len(chunks)
                if pending_count >= batch_size:
                    flush()
    flush()
    for path, (old_root, _) in manifest.items():
        if old_root in scanned_roots and path not in seen_files:
            try:
                delete_file_chunks(path)
                removed += 1
            except RuntimeError as exc:
                errors.append(str(exc))

    try:
        stats = collection_stats()
        total_chunks = stats["total_chunks"]
    except RuntimeError as exc:
        errors.append(str(exc))
        total_chunks = 0
    return {
        "indexed_files": indexed,
        "unchanged_files": unchanged,
        "removed_files": removed,
        "skipped_files": skipped,
        "total_chunks": total_chunks,
        "errors": errors[:20],
        "error_count": len(errors),
    }


def index_single_file(file_path: Path, root_path: Path | None = None) -> dict[str, Any]:
    """Index one regular supported file, optionally associating it with its approved root."""
    if not file_path.is_file() or file_path.is_symlink():
        return {"indexed": False, "reason": "Not a regular file."}
    try:
        canonical_path = file_path.resolve(strict=True)
        size = canonical_path.stat().st_size
    except (OSError, RuntimeError) as exc:
        return {"indexed": False, "reason": f"Could not inspect file: {exc}"}
    if size > _MAX_FILE_BYTES:
        return {"indexed": False, "reason": "File exceeds the 500 KB indexing limit."}
    selected_root = Path(root_path).resolve() if root_path is not None else canonical_path.parent
    try:
        canonical_path.relative_to(selected_root)
    except ValueError as exc:
        raise ValueError("File must be inside the selected indexing root.") from exc
    with _index_lock:
        with canonical_path.open("rb") as stream:
            data = stream.read(_MAX_FILE_BYTES + 1)
        if len(data) > _MAX_FILE_BYTES:
            return {"indexed": False, "reason": "File exceeds the 500 KB indexing limit."}
        text = _decode(canonical_path.suffix.casefold(), data)
        if not text or not text.strip():
            delete_file_chunks(str(canonical_path))
            return {"indexed": False, "reason": "No extractable text."}
        chunks = chunk_text(text)
        embeddings = _embed_chunks(chunks, 10)
        upsert_chunks(str(canonical_path), chunks, embeddings, root_path=str(selected_root), signature=_signature(data))
    return {"indexed": True, "file": str(canonical_path), "chunks": len(chunks)}

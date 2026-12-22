"""Performance regressions and fresh access checks for local search."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

from autopilot_ai.agent import run_goal
from autopilot_ai.rag import embedder, indexer, store


class Collection:
    def __init__(self):
        self.metadata = {}

    def count(self):
        return len(self.metadata)

    def get(self, where=None, include=(), limit=10000, offset=0):
        ids = [key for key, row in self.metadata.items() if not where or row["file_path"] == where["file_path"]]
        ids = ids[offset:offset + limit]
        return {"ids": ids, "metadatas": [self.metadata[key] for key in ids]}

    def upsert(self, ids, embeddings, documents, metadatas):
        assert len(ids) == len(embeddings) == len(documents) == len(metadatas)
        self.metadata.update(zip(ids, metadatas))

    def delete(self, ids):
        for key in ids:
            del self.metadata[key]


@pytest.fixture
def index(monkeypatch):
    db, calls = Collection(), []
    monkeypatch.setattr(store, "get_collection", lambda *args: db)

    def embed(texts):
        calls.append(texts)
        return [[1.0, 0.5] for _ in texts]

    monkeypatch.setattr(indexer, "embed_texts", embed)
    return db, calls


def test_verified_search_filters_names_before_inspecting_files(tmp_path, monkeypatch):
    for name in ["other.txt", ".pdf", "report.PDF", "report.pdf.txt"]:
        (tmp_path / name).touch()
    inspected = []
    original = Path.is_symlink

    def check(path):
        inspected.append(path.name)
        return original(path)

    monkeypatch.setattr(Path, "is_symlink", check)
    result = run_goal("Find PDFs", tmp_path)
    assert result["verification"]["passed"]
    assert result["verification"]["evidence"]["entries_rechecked"] == 4
    assert result["tool_result"]["output"]["matches"] == [str((tmp_path / "report.PDF").resolve())]
    assert "other.txt" not in inspected
    assert inspected.count("report.PDF") >= 2


def test_refresh_batches_detects_same_size_edit_and_prunes(tmp_path, index):
    db, calls = index
    a, b = tmp_path / "a.md", tmp_path / "b.txt"
    a.write_text("first")
    b.write_text("second")
    assert indexer.index_workspace(tmp_path)["indexed_files"] == 2
    assert calls == [["first", "second"]]
    assert indexer.index_workspace(tmp_path)["unchanged_files"] == 2
    assert len(calls) == 1
    before = a.stat()
    a.write_text("third")
    os.utime(a, ns=(before.st_atime_ns, before.st_mtime_ns))
    b.unlink()
    stats = indexer.index_workspace(tmp_path)
    assert stats["removed_files"] == stats["indexed_files"] == db.count() == 1
    assert calls[-1] == ["third"]
    a.write_text("")
    assert indexer.index_workspace(tmp_path)["removed_files"] == 1
    assert db.count() == 0


def test_rebuilds_incomplete_chunks_and_changed_model(tmp_path, index, monkeypatch):
    db, calls = index
    path = tmp_path / "a.md"
    path.write_text("abc" * 300)
    assert indexer.index_workspace(tmp_path)["total_chunks"] == 2
    db.metadata.popitem()
    assert indexer.index_workspace(tmp_path)["indexed_files"] == 1
    monkeypatch.setattr(indexer, "EMBED_MODEL", "replacement")
    assert indexer.index_workspace(tmp_path)["indexed_files"] == 1
    path.write_text("short")
    assert indexer.index_workspace(tmp_path)["total_chunks"] == 1


def test_scan_errors_and_other_roots_do_not_prune(tmp_path, index, monkeypatch):
    db, _ = index
    roots = [tmp_path / name for name in ("workspace", "other")]
    for root in roots:
        root.mkdir()
        (root / "a.txt").write_text("keep")
    indexer.index_workspace(roots[0], roots[1:])

    def failed_walk(root, **kwargs):
        kwargs["onerror"](PermissionError("unavailable"))
        return iter(())

    monkeypatch.setattr(indexer.os, "walk", failed_walk)
    assert indexer.index_workspace(roots[0])["error_count"] == 1
    assert db.count() == 2


def test_model_failure_is_bounded_and_retryable(tmp_path, index, monkeypatch):
    db, calls = index
    for i in range(6):
        (tmp_path / f"{i}.txt").write_text("document")

    def offline(texts):
        calls.append(texts)
        raise RuntimeError("offline")

    with monkeypatch.context() as scoped:
        scoped.setattr(indexer, "embed_texts", offline)
        report = indexer.index_workspace(tmp_path, batch_size=2)
    assert len(calls) == report["error_count"] == 1
    assert report["skipped_files"] == 6
    assert indexer.index_workspace(tmp_path)["indexed_files"] == 6


def test_out_of_scope_single_file_is_rejected_before_model(tmp_path, index):
    _, calls = index
    file = tmp_path / "outside.txt"
    file.write_text("private")
    with pytest.raises(ValueError):
        indexer.index_single_file(file, tmp_path / "other")
    assert not calls


def test_query_cache_is_model_specific_and_returns_copies(monkeypatch):
    calls = []
    embedder._cached_query.cache_clear()
    monkeypatch.setattr(embedder, "embed_texts", lambda query: calls.append(query) or [[1.0]])
    try:
        embedder.embed_query(" travel ")[0] = 99
        assert embedder.embed_query("travel") == [1.0]
        assert len(calls) == 1
        monkeypatch.setattr(embedder, "EMBED_MODEL", "another")
        assert embedder.embed_query("travel") == [1.0]
        assert len(calls) == 2
    finally:
        embedder._cached_query.cache_clear()


@pytest.mark.ollama_integration
@pytest.mark.skipif(os.getenv("AUTOPILOT_RUN_OLLAMA_INTEGRATION") != "1", reason="requires local Ollama models")
def test_live_incremental_semantic_search_and_followup(tmp_path):
    # Release the persistent Chroma handles before Windows tries to remove the temp directory.
    script = """
from pathlib import Path
import sys
from autopilot_ai.rag import indexer, store
from autopilot_ai.agent import run_goal
from autopilot_ai.memory import TaskMemory
from autopilot_ai.conversation import ConversationSession
root = Path(sys.argv[1])
workspace = root / 'files'
workspace.mkdir()
collection = store.get_collection(root / 'db')
store.get_collection = lambda *args: collection
file = workspace / 'travel.txt'
file.write_text('Travel expenses include train tickets and hotel bills.')
assert indexer.index_workspace(workspace)['indexed_files'] == 1
assert indexer.index_workspace(workspace)['unchanged_files'] == 1
session = ConversationSession(TaskMemory(':memory:'))
run = lambda goal: run_goal(goal, workspace)
report = session.handle('Find files about travel expenses', run)
assert report['verification']['passed'] and report['tool_result']['output']['results'], report
answer = session.handle('Summarize it', run)
assert answer['status'] == 'completed' and answer['message'].strip(), answer
file.unlink()
assert indexer.index_workspace(workspace)['total_chunks'] == 0
"""
    subprocess.run([sys.executable, "-B", "-c", script, str(tmp_path)], check=True, timeout=100)

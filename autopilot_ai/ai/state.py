"""Dashboard AI preferences and daily counters. Never store prompt or response bodies here."""

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
import re
import sqlite3
from time import monotonic
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


Route = Literal["gemini", "openai", "ollama"]


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    questions: Route = "gemini"
    planning: Route = "gemini"
    privacy: Literal["review", "no_context", "local"] = "review"
    fallback: Literal["ask", "off"] = "ask"
    tracking: bool = True
    revision: int = Field(default=0, ge=0, le=2**53 - 1)


_counts = ContextVar("inference_tokens", default=None)


def tokens(input_count, output_count, total=None):
    """Capture counts from a single SDK call, including any provider-specific extra tokens."""
    counts = _counts.get()
    if counts is None:
        return
    def valid(value):
        return type(value) is int and 0 <= value <= 10**9
    if total is None and valid(input_count) and valid(output_count):
        total = input_count + output_count
    if valid(total):
        counts.update(total=total, inputs=input_count if valid(input_count) else None,
                      outputs=output_count if valid(output_count) else None)


def _today():
    return datetime.now(timezone.utc).date()


class ProviderState:
    def __init__(self, connect):
        self._connect = connect
        self._usage_generation = 0
        with connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS ai_preferences (
                    id INTEGER PRIMARY KEY CHECK (id=1), settings TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS ai_usage (
                    day TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
                    requests INTEGER NOT NULL, failures INTEGER NOT NULL,
                    measured INTEGER NOT NULL, inputs INTEGER, outputs INTEGER, total INTEGER,
                    elapsed_ms INTEGER NOT NULL, PRIMARY KEY(day,provider,model)
                );
            """)

    @staticmethod
    def _read(db):
        row = db.execute("SELECT settings FROM ai_preferences WHERE id=1").fetchone()
        return Preferences.model_validate_json(row[0]) if row else Preferences()

    def preferences(self):
        with self._connect() as db:
            return self._read(db)

    def update(self, changes):
        # Require a full snapshot. Stale tabs must not undo a newer privacy choice.
        if set(changes) != set(Preferences.model_fields):
            raise ValueError("Incomplete preferences.")
        new = Preferences.model_validate(changes)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self._read(db).revision != new.revision:
                raise ValueError("Preferences changed.")
            saved = new.model_copy(update={"revision": new.revision + 1})
            db.execute("INSERT OR REPLACE INTO ai_preferences VALUES (1,?)", (saved.model_dump_json(),))
        return saved

    @contextmanager
    def measure(self, provider, model, settings):
        """Time inference only, excluding all user reviews and tool execution."""
        if not settings.tracking:
            yield
            return
        counts = {}
        generation = self._usage_generation
        token = _counts.set(counts)
        started = monotonic()
        failed = True
        try:
            yield
            failed = False
        finally:
            _counts.reset(token)
            duration = round((monotonic() - started) * 1000)
            try:
                self._record(provider, model, settings.revision, generation, failed, duration, counts)
            except (sqlite3.Error, ValueError):
                # A logging failure must never cause a second paid attempt.
                pass

    def _record(self, provider, model, revision, generation, failed, duration, counts):
        if not re.fullmatch(r"[\w.:-]{1,100}", model) or re.search(r"(?i)(?:sk-|AIza|AQ\.)", model):
            model = "custom"
        day = _today()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self._read(db)
            if generation != self._usage_generation or not current.tracking or current.revision != revision:
                return
            db.execute("DELETE FROM ai_usage WHERE day < ?", ((day - timedelta(days=29)).isoformat(),))
            db.execute("""
                INSERT INTO ai_usage VALUES (?,?,?,1,?,?,?,?,?,?)
                ON CONFLICT(day,provider,model) DO UPDATE SET
                    requests=requests+1, failures=failures+excluded.failures,
                    measured=measured+excluded.measured,
                    inputs=coalesce(inputs+coalesce(excluded.inputs,0),excluded.inputs),
                    outputs=coalesce(outputs+coalesce(excluded.outputs,0),excluded.outputs),
                    total=coalesce(total+coalesce(excluded.total,0),excluded.total),
                    elapsed_ms=elapsed_ms+excluded.elapsed_ms
            """, (day.isoformat(), provider, model, int(failed), int("total" in counts),
                  counts.get("inputs"), counts.get("outputs"), counts.get("total"), duration))

    def usage(self, days=30):
        today = _today()
        with self._connect() as db:
            rows = db.execute("""
                SELECT provider,model,sum(requests) AS requests,sum(failures) AS failures,
                    sum(measured) AS measured,sum(inputs) AS inputs,sum(outputs) AS outputs,
                    CASE WHEN sum(measured)>0 THEN sum(total) END AS tokens,
                    sum(elapsed_ms)/sum(requests) AS average_ms
                FROM ai_usage WHERE day BETWEEN ? AND ?
                GROUP BY provider,model ORDER BY requests DESC,provider,model
            """, ((today - timedelta(days=days-1)).isoformat(), today.isoformat()))
            return [dict(row) for row in rows]

    def reset(self):
        with self._connect() as db:
            db.execute("DELETE FROM ai_usage")
            # The dashboard shares one ProviderState. Invalidate in-flight measurements
            # under the same SQLite write lock without cancelling pending reviews.
            self._usage_generation += 1

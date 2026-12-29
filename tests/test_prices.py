from datetime import date

import pytest

from autopilot_ai import market
from autopilot_ai.agent import run_goal
from autopilot_ai.conversation import ConversationSession
from autopilot_ai.memory import TaskMemory


@pytest.fixture
def prices(monkeypatch):
    class Today(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 26)

    monkeypatch.setattr(market, "date", Today)
    monkeypatch.setattr("autopilot_ai.ai.runtime.request_ollama_chat",
                        lambda *a, **kw: pytest.fail("Live prices cannot come from model memory"))
    queries, snippets = [], []

    def search(query, max_results):
        queries.append(query)
        hits = [{"rank": i, "title": "Market quote", "url": f"https://example.org/{i}", "snippet": text}
                for i, text in enumerate(snippets, 1)]
        return {"query": query, "provider": "DDGS multi-provider metasearch", "count": len(hits), "results": hits}

    monkeypatch.setattr("autopilot_ai.tools.search_web", search)
    return queries, snippets


def test_price_followup_restores_date_not_folder(tmp_path, prices):
    queries, snippets = prices
    memory = TaskMemory(":memory:")
    chat = ConversationSession(memory)
    run = lambda goal: run_goal(goal, tmp_path)
    first = chat.handle("Tell me gold price of today 26/12/2026", run)
    assert first["status"] == "clarification_required" and "rupees" in first["question"] and not queries
    chat = ConversationSession(memory, chat.session_id)
    snippets.extend(["25 December 2026 24K gold ₹100 per gram.", "26 December 2026 24K gold ₹200 per gram."])
    result = chat.handle("in rupees", run)
    assert result["status"] == "answered" and result["planner"] == "market"
    assert "₹200" in result["message"] and "₹100" not in result["message"]
    assert queries == ["24K gold price India INR per gram 26 December 2026"]
    chat.handle("Forget context", run)
    assert chat.handle("in rupees", run)["status"] == "clarification_required"
    assert len(queries) == 1


@pytest.mark.parametrize("snippet", ["25 Dec 2026 24K gold ₹100 per gram", "26 Dec 2026 gold ₹100 per gram",
                                    "26 Dec 2026 24K gold ₹100", "26 Dec 2026 24K gold $100 per gram"])
def test_no_invented_or_stale_price(tmp_path, prices, snippet):
    queries, snippets = prices
    snippets.append(snippet)
    result = run_goal("Tell me gold price of today 26/12/2026 in rupees", tmp_path)
    assert result["status"] == "partially_completed"
    assert "couldn't verify" in result["message"] and "100" not in result["message"]
    assert len(queries) == 1


def test_invalid_or_future_quote_does_not_search(tmp_path, prices):
    for text in ("gold price 31/02/2025 in INR", "gold price 2027-01-01 in USD", "gold price yesterday in INR"):
        assert run_goal(text, tmp_path)["status"] == "clarification_required"
    assert not prices[0]
    assert market.resume('open "file"', "INR") is None
    assert market.quote("Explain what affects gold prices", None) is None
    assert market.quote("Read gold price.pdf", None) is None


@pytest.mark.parametrize("stamp", ["26/2/2025", "26-02-2025", "2025-2-26"])
def test_single_digit_month_keeps_requested_date(stamp, prices):
    assert market._day(stamp) == date(2025, 2, 26)


def test_polite_quote_and_followup_use_dated_search(tmp_path, prices):
    queries, _ = prices
    session = ConversationSession(TaskMemory(":memory:"))
    run = lambda goal: run_goal(goal, tmp_path)
    first = session.handle("Can you tell me the gold price on 26/2/2025?", run)
    assert first["status"] == "clarification_required" and not queries
    result = session.handle("please in rupees", run)
    assert result["status"] == "partially_completed"
    assert queries == ["24K gold price India INR per gram 26 February 2025"]


def test_explicit_unit_and_purity_survive_followup(tmp_path, prices):
    queries, snippets = prices
    snippets.append("26/12/2026 22K gold price ₹250 per 10 grams.")
    chat = ConversationSession(TaskMemory(":memory:"))
    run = lambda goal: run_goal(goal, tmp_path)
    chat.record("About India", {"planner":"chat", "status":"answered", "message":"Example"})
    chat.handle("What about 22K gold price per 10 grams today?", run)
    result = chat.handle("in INR", run)
    assert result["status"] == "answered" and "₹250" in result["message"]
    assert queries == ["22K gold price India INR per 10 grams 26 December 2026"]
    snippets[:] = ["December 26, 2026 22K gold $100 per troy ounce."]
    assert chat.handle("in dollars", run)["status"] == "partially_completed"
    assert chat.handle("gold price in USD", run)["status"] == "answered"


def test_failed_public_search_never_calls_model(tmp_path, prices, monkeypatch):
    def offline(*args, **kwargs):
        raise OSError("offline")
    monkeypatch.setattr("autopilot_ai.tools.search_web", offline)
    result = run_goal("What is the current price of gold in rupees?", tmp_path)
    assert result["status"] == "partially_completed" and "couldn't verify" in result["message"]

"""Handle common bullion quotes without letting a model invent a market price."""

from datetime import date, datetime
import re
from .intent import strip_greeting


_CURRENCY = r"(?<!\w)(?:(?:indian )?rupees?|inr|₹|india|usd|(?:us )?dollars?|\$)(?!\w)"
_DATE = r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/-]\d{1,2}[/-]\d{4})\b"
_KARAT = r"\b(18|22|24)\s*k(?:arat|t)?\b"
_CONTEXT = r"(?:18k |22k |24k )?(?:gold|silver) price \d{4}-\d{2}-\d{2}(?: per (?:gram|10 grams|ounce))?"


def currency_reply(text):
    return re.fullmatch(rf"(?:in |for )?({_CURRENCY})(?: please)?", strip_greeting(text), re.I)


def resume(context, currency):
    # Persist a canonical subject, never executable user input or search results.
    if isinstance(context, str) and re.fullmatch(_CONTEXT, context):
        return f"{context} in {currency}"
    return None


def _day(text):
    dates = re.findall(_DATE, text)
    if not dates:
        return date.today()
    if len(dates) != 1:
        raise ValueError
    value = dates[0].replace("/", "-")
    return datetime.strptime(value, "%Y-%m-%d" if len(value.split("-")[0]) == 4 else "%d-%m-%Y").date()


def _excerpt(row, day, metal, purity, india, unit):
    """Only surface matching snippets as excerpts, never as verified exchange data."""
    text = " ".join(row["snippet"].split())[:450]
    month = day.strftime("%b") + "(?:" + day.strftime("%B")[3:] + ")?"
    stamp = rf"(?:{day.isoformat()}|0?{day.day}[/-]0?{day.month}[/-]{day.year}|" \
            rf"(?:0?{day.day} {month}|{month} 0?{day.day}),? {day.year})"
    price = r"(?:₹|\bINR|\bRs\.?)\s*\d" if india else r"(?:\$|\bUSD)\s*\d"
    unit_pattern = {"gram": r"(?:1\s*)?g(?:ram)?", "10 grams": r"10\s*g(?:rams?)?",
                    "ounce": r"(?:troy )?(?:ounce|oz)"}[unit]
    patterns = [rf"\b{stamp}\b", rf"\b{metal}\b", price, rf"(?:per |/\s*|for ){unit_pattern}\b"]
    if purity:
        patterns.append(rf"\b{purity[:2]}\s*k(?:arat|t)?\b")
    if len(set(re.findall(_KARAT, text, re.I))) > 1:
        return None
    if all(re.search(pattern, text, re.I) for pattern in patterns):
        return f"Search result {row['rank']} reports\n“{text}”"
    return None


def is_quote_request(goal):
    text = " ".join(strip_greeting(goal).lower().strip(" .?!").split())
    if not re.search(r"\b(gold|silver)\b", text) or not re.search(r"\b(?:prices?|rates?|cost|worth|how much)\b", text):
        return False
    if not re.match(r"^(?:please )?(?:tell me|give me|show me|what|how much|gold|silver|today|current|"
                    r"latest|price|rate|cost|(?:18|22|24)\s*k)\b", text):
        return False
    return not re.search(r"\b(?:file|folder|pdf|document|sheet|report|chart|history|why|affects?|influences?|"
                         r"determines?|difference|calculated|work|works|change|changes)\b", text)


def quote(goal, search):
    if not is_quote_request(goal):
        return None
    text = " ".join(strip_greeting(goal).lower().strip(" .?!").split())
    metals = re.findall(r"\b(gold|silver)\b", text)
    karats = re.findall(_KARAT, text)
    result = {"goal": goal, "status": "clarification_required"}
    # Refuse ambiguous time ranges and markets rather than silently using today's price.
    remaining = re.sub(rf"{_DATE}|{_CURRENCY}|{_KARAT}", " ", text)
    units = re.findall(r"\b(?:(?:10|1)\s*)?g(?:rams?)?\b|\b(?:ounce|oz)\b", remaining)
    remaining = re.sub(r"\b(?:please|tell|give|show|me|what|how|much|is|the|of|a|an|today|s|current|latest|about|"
                       r"gold|silver|rates?|prices?|cost|worth|in|on|for|as|now|per|(?:10|1)?g(?:rams?)?|troy|ounce|oz|10|1)\b", "", remaining)
    try:
        if remaining.strip(" ,’'") or len(metals) != 1 or len(karats) > 1 or len(units) > 1:
            raise ValueError
        day = _day(text)
    except ValueError:
        return dict(result, question="Please specify one metal, date and market, e.g. '24K gold price today in rupees'.")
    if day > date.today():
        return dict(result, question=f"{day} is in the future. Please ask again with a past or current date.")
    metal = metals[0]
    purity = karats[0] + "k" if karats else ""
    result["market_context"] = f"{purity} {metal} price {day}".strip()
    if units:
        unit = "ounce" if units[0].startswith("o") else "10 grams" if units[0].startswith("10") else "gram"
        result["market_context"] += f" per {unit}"
    currencies = re.findall(_CURRENCY, text)
    markets = {"USD" if re.fullmatch(r"usd|(?:us )?dollars?|\$", c) else "INR" for c in currencies}
    if len(markets) != 1:
        return dict(result, question=f"Which market should I check for {metal} on {day}? Reply “in rupees” for India or “in USD” for US dollars.")
    india = "INR" in markets
    if india and metal == "gold" and not purity:
        purity = "24k"
    if not units:
        unit = "gram" if india else "ounce"
    market = ("India INR" if india else "USD") + " per " + ("troy ounce" if unit == "ounce" else unit)
    query = f"{purity.upper()} {metal} price {market} {day:%d %B %Y}".strip()
    report = search(query)
    report.update(planner="market", market_context=result["market_context"])
    if report["status"] == "completed":
        for row in report["tool_result"]["output"]["results"]:
            if excerpt := _excerpt(row, day, metal, purity, india, unit):
                report.update(status="answered", message=f"{query}\n{excerpt}\nCheck the linked source for the exact unit and time.")
                return report
    report.update(status="partially_completed", message=f"I couldn't verify a dated quote for {query}. "
                  "Check a dated market source before relying on a price.")
    return report

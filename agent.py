"""World Development Indicators research assistant — agent loop.

Hand-written observe / decide / act / record loop. No agent
framework is used. The agent never parses free text to find a tool
name: the planner emits structured JSON actions, every action is
validated against the tool schema before it runs, and the final
answer is composed from tool observations only.

Two planners exist:
  * local planner (default): deterministic rules over the request
    text. This is the free/local option and needs no model at all.
  * live planner (--live): asks Ollama (qwen3:4b, qwen3:1.7b fallback)
    to return the same JSON plan. Its output is validated exactly
    like the local planner's; if it is invalid, the local planner
    takes over. The live planner is never required for the eval suite.

Safety limits: at most 8 steps per request, at most 2 retries per
tool call (transient API errors only; validation errors are never
retried), years 1960-2025, ISO alpha-3 country codes only, and only
api.worldbank.org is ever contacted.
"""

import json
import os
import re

import tools
from tools import COUNTRIES, TOOLS

_HERE = os.path.dirname(os.path.abspath(__file__))
SESSION_PATH = os.path.join(_HERE, "session.json")
LOG_DIR = os.path.join(_HERE, "logs")

MAX_STEPS = 8
MAX_RETRIES = 2

OUT_OF_SCOPE_WORDS = [
    "poem", "poetry", "weather", "essay", "joke", "story", "song",
    "write a", "tell me a", "horoscope", "recipe", "draw",
]

# Indicator keywords, longest first so "gdp per capita" beats "gdp".
INDICATOR_KEYWORDS = []
for _code, _entry in tools.CATALOG.items():
    for _kw in _entry["keywords"]:
        INDICATOR_KEYWORDS.append((_kw, _code))
INDICATOR_KEYWORDS.sort(key=lambda kv: -len(kv[0]))


# ---------------------------------------------------------------------------
# Session / context
# ---------------------------------------------------------------------------
def load_session():
    if os.path.exists(SESSION_PATH):
        try:
            with open(SESSION_PATH, encoding="utf-8") as fh:
                return json.load(fh)
        except (ValueError, OSError):
            pass
    return {"last_indicator": None, "last_countries": [], "last_year": None}


def save_session(session):
    with open(SESSION_PATH, "w", encoding="utf-8") as fh:
        json.dump(session, fh, indent=2)


# ---------------------------------------------------------------------------
# Local planner (deterministic, rule-based)
# ---------------------------------------------------------------------------
def _find_indicator(text):
    """Return an indicator code, a retired-code flag, or None."""
    code_match = re.search(r"\b([A-Z]{2}\.[A-Z0-9.]+)\b", text.upper())
    if code_match:
        code = code_match.group(1)
        if code in tools.CATALOG:
            return code, False
        return code, True  # looks like a code, but not in the catalog
    lowered = text.lower()
    for keyword, code in INDICATOR_KEYWORDS:
        if keyword in lowered:
            return code, False
    return None, False


def _find_countries(text):
    """Return (codes, unknown_names). Unknown names are capitalised
    words after 'of'/'in'/'for' that are not in the country table."""
    lowered = text.lower()
    codes = []
    for name, code in sorted(COUNTRIES.items(), key=lambda kv: -len(kv[0])):
        if re.search(r"\b" + re.escape(name) + r"\b", lowered):
            if code not in codes:
                codes.append(code)
    # Bare three-letter codes only count when the user typed them in
    # capitals (e.g. "USA"). Matching on upper-cased text would turn
    # ordinary words into countries — "per" in "per capita" is not Peru.
    for code in re.findall(r"\b([A-Z]{3})\b", text):
        if code in tools.VALID_CODES and code not in codes:
            codes.append(code)
    unknown = []
    for match in re.finditer(r"\b(?:of|in|for)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)",
                             text):
        name = match.group(1)
        if name.lower() not in COUNTRIES and name not in (
                "United", "The"):
            unknown.append(name)
    return codes, unknown


def _find_years(text):
    return [int(y) for y in re.findall(r"\b(1[89]\d{2}|20\d{2})\b", text)]


def _is_out_of_scope(text):
    lowered = text.lower()
    return any(word in lowered for word in OUT_OF_SCOPE_WORDS)


def plan_local(request, session):
    """Produce a structured plan: {"intent": ..., "actions": [...]}.

    Intents: lookup, compare, change, unknown_country,
    unknown_indicator, retired_indicator, out_of_scope, follow_up,
    invalid_year, unclear.
    """
    text = request.strip()
    if _is_out_of_scope(text):
        return {"intent": "out_of_scope", "actions": []}

    years = _find_years(text)
    bad_years = [y for y in years
                 if y < tools.MIN_YEAR or y > tools.MAX_YEAR]
    if bad_years:
        return {"intent": "invalid_year", "actions": [],
                "detail": "year %d is outside %d-%d"
                          % (bad_years[0], tools.MIN_YEAR, tools.MAX_YEAR)}

    indicator, unknown_code = _find_indicator(text)
    if unknown_code:
        return {"intent": "unknown_indicator", "actions": [],
                "detail": indicator}
    countries, unknown_names = _find_countries(text)

    # Follow-up: no indicator/country in the request, but the session
    # remembers the last one ("and what about 2020?").
    if indicator is None and not countries and not unknown_names:
        if session.get("last_indicator") and years:
            return {"intent": "follow_up", "actions": [{
                "tool": "get_indicator_values",
                "args": {"indicator": session["last_indicator"],
                         "countries": session.get("last_countries") or [],
                         "start_year": years[0], "end_year": years[0]}}]}
        if session.get("last_indicator") and not years:
            return {"intent": "unclear", "actions": [],
                    "detail": "no year given and none in the request"}
        return {"intent": "unclear", "actions": [],
                "detail": "no indicator, country, or year found"}

    if unknown_names and not countries:
        return {"intent": "unknown_country", "actions": [],
                "detail": unknown_names[0]}
    if indicator is None:
        return {"intent": "unclear", "actions": [],
                "detail": "no indicator found in the request"}
    if tools.CATALOG[indicator]["status"] == "retired":
        return {"intent": "retired_indicator", "actions": [{
            "tool": "search_indicators",
            "args": {"query": indicator}}]}
    if not countries:
        # No country named: use the session's last countries if any,
        # otherwise ask for one.
        if session.get("last_countries"):
            countries = session["last_countries"]
        else:
            return {"intent": "unclear", "actions": [],
                    "detail": "no country found in the request"}

    lowered = text.lower()
    if ("change" in lowered or "difference" in lowered) and len(years) >= 2:
        return {"intent": "change", "actions": [{
            "tool": "calculate_change",
            "args": {"indicator": indicator, "country": countries[0],
                     "year_a": years[0], "year_b": years[1]}}]}
    if ("compar" in lowered or " vs " in lowered or "versus" in lowered) \
            and len(countries) >= 2 and len(years) >= 1:
        return {"intent": "compare", "actions": [{
            "tool": "compare_values",
            "args": {"indicator": indicator, "entities": countries,
                     "year": years[0]}}]}
    if ("compar" in lowered or " vs " in lowered or "versus" in lowered) \
            and len(countries) == 1 and len(years) >= 2:
        return {"intent": "compare", "actions": [{
            "tool": "compare_values",
            "args": {"indicator": indicator,
                     "entities": {"country": countries[0],
                                  "years": [years[0], years[1]]},
                     "year": years[0]}}]}
    year = years[0] if years else 2023
    return {"intent": "lookup", "actions": [{
        "tool": "get_indicator_values",
        "args": {"indicator": indicator, "countries": countries,
                 "start_year": year, "end_year": year}}]}


# ---------------------------------------------------------------------------
# Structured-call validation
# ---------------------------------------------------------------------------
def validate_action(action):
    """Check a structured tool call before it runs.

    Returns (True, None) or (False, reason). Unknown tools, undeclared
    arguments, and wrong argument types are all refused here, so a bad
    call never reaches the tool code.
    """
    if not isinstance(action, dict):
        return False, "action is not an object"
    tool_name = action.get("tool")
    if tool_name not in TOOLS:
        return False, "unknown tool '%s'" % tool_name
    args = action.get("args")
    if not isinstance(args, dict):
        return False, "args for '%s' is not an object" % tool_name
    declared = set(TOOLS[tool_name]["args"])
    extra = set(args) - declared
    if extra:
        return False, "undeclared arguments for '%s': %s" % (
            tool_name, ", ".join(sorted(extra)))
    if tool_name == "search_indicators":
        if not isinstance(args.get("query"), str):
            return False, "query must be a string"
    if tool_name in ("get_indicator_values", "compare_values",
                     "calculate_change"):
        if not isinstance(args.get("indicator"), str):
            return False, "indicator must be a string"
    if tool_name == "get_indicator_values":
        if not isinstance(args.get("countries"), list) or not all(
                isinstance(c, str) for c in args["countries"]):
            return False, "countries must be a list of strings"
        for key in ("start_year", "end_year"):
            if not isinstance(args.get(key), int):
                return False, "%s must be an integer year" % key
    if tool_name == "compare_values":
        ents = args.get("entities")
        if not (isinstance(ents, list) or isinstance(ents, dict)):
            return False, "entities must be a list or an object"
        if not isinstance(args.get("year"), int):
            return False, "year must be an integer year"
    if tool_name == "calculate_change":
        if not isinstance(args.get("country"), str):
            return False, "country must be a string"
        for key in ("year_a", "year_b"):
            if not isinstance(args.get(key), int):
                return False, "%s must be an integer year" % key
    return True, None


# ---------------------------------------------------------------------------
# Answer composer (from tool observations only)
# ---------------------------------------------------------------------------
def _fmt(value):
    if isinstance(value, float):
        if abs(value) >= 1000:
            return "%s" % format(round(value), ",")
        return "%s" % round(value, 2)
    if isinstance(value, int):
        return format(value, ",")
    return str(value)


def compose_answer(intent, observations, request):
    """Build the final answer from tool results. Never invents data."""
    if intent == "out_of_scope":
        return ("I can't help with that — I only answer questions about "
                "World Bank development indicators (population, GDP, GDP "
                "per capita, life expectancy, and CO2 emissions). Try "
                "asking for an indicator value, a country comparison, or "
                "a change over time.")
    if intent == "invalid_year":
        return ("I can't use that year. I can look up years from 1960 "
                "to 2025.")
    if intent == "unknown_country":
        return ("I don't recognise that country. Please use a country "
                "name or a three-letter ISO code, such as USA, CHN, IND, "
                "or BRA.")
    if intent == "unknown_indicator":
        return ("I don't recognise that indicator code. I can look up "
                "population (SP.POP.TOTL), GDP (NY.GDP.MKTP.CD), GDP per "
                "capita (NY.GDP.PCAP.CD), and life expectancy "
                "(SP.DYN.LE00.IN).")
    if intent == "unclear":
        return ("I couldn't tell what you wanted. Please name an "
                "indicator, a country, and a year — for example, "
                "'What was the population of the United States in 2023?'")
    if intent == "retired_indicator":
        return ("CO2 emissions per capita (EN.ATM.CO2E.PC) is listed in "
                "the World Bank catalog, but the values endpoint says "
                "the indicator was deleted or archived, so no values can "
                "be retrieved for it. I don't have a CO2 per capita "
                "number to give you.")
    for obs in observations:
        if not obs.get("ok", False):
            return ("I couldn't answer that: %s"
                    % obs.get("error", "unknown error"))
    if not observations:
        return "I couldn't answer that: no tool ran."
    result = observations[0]
    source = result.get("source", "World Bank API v2")
    if intent in ("lookup", "follow_up"):
        lines = []
        for row in result["observations"]:
            lines.append("%s in %d: %s"
                         % (row["country_name"], row["year"],
                            _fmt(row["value"])))
        text = ("%s — %s. Source: World Bank, %s."
                % (result["indicator"], "; ".join(lines), source))
        if result.get("missing"):
            missing = ", ".join("%s %d" % (m["country"], m["year"])
                                for m in result["missing"])
            text += " No observation was published for %s." % missing
        return text
    if intent == "compare":
        if result.get("kind") == "countries":
            parts = ["%s: %s" % (_country_name(c), _fmt(v))
                     for c, v in
                     [(r["country"], r["value"]) for r in result["ranking"]]]
            top = result["ranking"][0]
            return ("%s in %d — %s. Highest was %s at %s. "
                    "Source: World Bank, %s."
                    % (result["indicator"], result["year"],
                       "; ".join(parts), _country_name(top["country"]),
                       _fmt(top["value"]), source))
        parts = ["%d: %s" % (r["year"], _fmt(r["value"]))
                 for r in result["ranking"]]
        return ("%s for %s — %s. Source: World Bank, %s."
                % (result["indicator"], result["country"],
                   "; ".join(parts), source))
    if intent == "change":
        pct = result.get("percent_change")
        pct_text = ("%.1f%%" % pct) if pct is not None else "unknown percent"
        direction = "rose" if result["change"] > 0 else "fell"
        return ("%s in %s %s from %s in %d to %s in %d — a change of %s "
                "(%s). Source: World Bank, %s."
                % (result["indicator"], _country_name(result["country"]),
                   direction,
                   _fmt(result["value_a"]), result["year_a"],
                   _fmt(result["value_b"]), result["year_b"],
                   _fmt(result["change"]), pct_text, source))
    return "I couldn't compose an answer from the tool results."


def _country_name(code):
    for name, c in COUNTRIES.items():
        if c == code:
            return name.title()
    return code


# ---------------------------------------------------------------------------
# Live planner (Ollama, optional, off by default)
# ---------------------------------------------------------------------------
def plan_live(request, session):
    """Ask a local Ollama model for a JSON plan. Returns None when
    Ollama is unavailable or the plan is invalid, so the caller falls
    back to the local planner."""
    try:
        import ollama
    except ImportError:
        return None
    tool_list = "\n".join(
        "- %s(%s): %s" % (name, ", ".join(spec["args"]),
                          spec["description"])
        for name, spec in TOOLS.items())
    prompt = (
        "You are a planner for a World Bank indicators assistant. "
        "Return ONLY a JSON object like "
        '{"intent": "lookup", "actions": [{"tool": "get_indicator_values", '
        '"args": {"indicator": "SP.POP.TOTL", "countries": ["USA"], '
        '"start_year": 2023, "end_year": 2023}}]}. '
        "Intents: lookup, compare, change. Tools:\n%s\n"
        "Request: %s" % (tool_list, request))
    try:
        client = ollama.Client(timeout=120)
        resp = client.chat(model="qwen3:4b",
                           messages=[{"role": "user", "content": prompt}])
        text = resp["message"]["content"]
    except Exception:
        try:
            client = ollama.Client(timeout=120)
            resp = client.chat(model="qwen3:1.7b",
                               messages=[{"role": "user", "content": prompt}])
            text = resp["message"]["content"]
        except Exception:
            return None
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return None
    try:
        plan = json.loads(match.group(0))
    except ValueError:
        return None
    if not isinstance(plan, dict) or "actions" not in plan:
        return None
    for action in plan["actions"]:
        ok, _ = validate_action(action)
        if not ok:
            return None
    plan.setdefault("intent", "lookup")
    return plan


# ---------------------------------------------------------------------------
# Agent loop
# ---------------------------------------------------------------------------
def run(request, session=None, offline=False, live=False, log_path=None):
    """Run one request through the observe/decide/act/record loop.

    Returns (answer, trajectory). The trajectory is a list of step
    dicts and is also written as JSONL to log_path (or logs/ when the
    path is not given).
    """
    session = session if session is not None else load_session()
    trajectory = []
    steps = 0

    def record(step):
        trajectory.append(step)

    record({"step": 0, "phase": "observe", "request": request,
            "offline": offline, "live": live})
    steps += 1

    plan = None
    if live:
        plan = plan_live(request, session)
        record({"step": steps, "phase": "decide",
                "planner": "ollama-live" if plan else "ollama-failed",
                "plan": plan})
        steps += 1
    if plan is None:
        plan = plan_local(request, session)
        record({"step": steps, "phase": "decide", "planner": "local",
                "plan": plan})
        steps += 1

    intent = plan.get("intent", "unclear")
    observations = []
    for action in plan.get("actions", []):
        if steps >= MAX_STEPS:
            record({"step": steps, "phase": "act",
                    "error": "step limit reached"})
            break
        steps += 1
        ok, reason = validate_action(action)
        if not ok:
            record({"step": steps, "phase": "act", "action": action,
                    "result": "refused: %s" % reason})
            observations.append({"ok": False, "error": reason})
            continue
        tool_fn = TOOLS[action["tool"]]["function"]
        args = dict(action["args"])
        if action["tool"] != "search_indicators":
            args["offline"] = offline
        result = None
        for attempt in range(MAX_RETRIES + 1):
            result = tool_fn(**args)
            if result.get("ok"):
                break
            # Only retry transient API/network failures, never
            # validation errors or honest "no data" answers.
            err = result.get("error", "")
            if not ("unreachable" in err or "network error" in err
                    or "not JSON" in err):
                break
            record({"step": steps, "phase": "act", "action": action,
                    "attempt": attempt + 1,
                    "result": "retrying: %s" % err})
        record({"step": steps, "phase": "act", "action": action,
                "result": ("ok" if result.get("ok") else "failed"),
                "summary": str(result)[:300]})
        observations.append(result)
        # Remember context from successful lookups.
        if result.get("ok") and action["tool"] == "get_indicator_values":
            session["last_indicator"] = action["args"]["indicator"]
            session["last_countries"] = action["args"]["countries"]
            session["last_year"] = action["args"]["end_year"]
        if result.get("ok") and action["tool"] in ("compare_values",
                                                   "calculate_change"):
            session["last_indicator"] = action["args"]["indicator"]

    answer = compose_answer(intent, observations, request)
    record({"step": steps + 1, "phase": "record", "answer": answer})
    save_session(session)

    if log_path is None:
        os.makedirs(LOG_DIR, exist_ok=True)
        log_path = os.path.join(LOG_DIR, "run.jsonl")
    parent = os.path.dirname(os.path.abspath(log_path))
    os.makedirs(parent, exist_ok=True)
    with open(log_path, "w", encoding="utf-8") as fh:
        for step in trajectory:
            fh.write(json.dumps(step) + "\n")
    return answer, trajectory

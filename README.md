# World Development Indicators Research Assistant

An agentic application that retrieves World Bank data, compares
countries or years, calculates simple changes, and explains the
result with the indicator name and source. It runs on a free local
planner by default — no paid services, no API key — and keeps a
trajectory log for every request so you can see why a task passed
or failed. An MCP server exposes two of the tools so another
compatible application can call them.

## What it does

- Looks up an indicator for countries and years, e.g. "What was the
  total population of the United States in 2023?"
- Compares countries, e.g. "Compare the GDP of the United States
  and China in 2023."
- Calculates change over time, e.g. "How did life expectancy in the
  United States change from 2010 to 2020?"
- Remembers context: after a lookup, "And what about 2020?" uses
  the same indicator and country.
- Says so honestly when data is missing, a country or indicator is
  unknown, or a request is out of scope — it never invents a number.

## Indicators

| Code | Indicator | Status |
| ---- | --------- | ------ |
| SP.POP.TOTL | Population, total | active |
| NY.GDP.MKTP.CD | GDP (current US$) | active |
| NY.GDP.PCAP.CD | GDP per capita (current US$) | active |
| SP.DYN.LE00.IN | Life expectancy at birth, total (years) | active |
| EN.ATM.CO2E.PC | CO2 emissions (metric tons per capita) | **retired — see below** |

All data comes from the World Bank Indicators API v2
(`https://api.worldbank.org/v2`), which needs no key. Source URLs
are cited in every answer.

## How to run

```bash
pip install -r requirements.txt
python run_tasks.py --task "What was the population of the United States in 2023?"
python run_tasks.py --task "Compare GDP per capita of the United States and India in 2023."
python run_tasks.py --task "What was the population of Japan in 2023?" --offline
```

- `--offline` uses only the local `fixtures/` (USA, CHN, IND, BRA,
  2010–2023) and makes no network requests. Requests outside the
  fixtures fail honestly instead of inventing data.
- `--live` plans with a local Ollama model (`qwen3:4b`, with
  `qwen3:1.7b` as the fallback) instead of the rule-based planner.
  Ollama must be running on the same machine; install it and run
  `ollama pull qwen3:4b` first. The live planner is optional and
  falls back to the local planner if Ollama is absent or its plan
  is invalid. It was not exercised in the sandbox used to build
  this project because no Ollama server was available there.
- Every run writes a JSONL trajectory log to `logs/`.

## Architecture

Hand-written observe / decide / act / record loop — no LangChain,
CrewAI, AutoGen, or any agent framework.

- `agent.py` — the loop, the local rule-based planner, structured
  tool-call validation, the answer composer, session persistence,
  and the optional Ollama live planner.
- `tools.py` — the four tools. Each returns a dict with `ok`,
  data or a plain-language `error`, and a `source` string.
  1. `search_indicators(query)` — finds an indicator by name or
     keyword in the local catalog; reports retired indicators as
     retired.
  2. `get_indicator_values(indicator, countries, start_year, end_year)`
     — live World Bank v2 API with a fixture fallback; null
     observations are reported as missing, never as zero.
  3. `compare_values(indicator, entities, year)` — ranks countries
     in one year, or two years for one country.
  4. `calculate_change(indicator, country, year_a, year_b)` —
     absolute and percent change between two years.
- `mcp_server.py` — a minimal MCP server over stdio (JSON-RPC:
  `initialize`, `tools/list`, `tools/call`) exposing
  `search_indicators` and `get_indicator_values`. Run it with
  `python mcp_server.py`; `python test_mcp.py` drives it over
  stdio and asserts a valid result.
- `run_tasks.py` — the command-line entry point.
- `session.json` — persisted context (last indicator, countries,
  year) so follow-up questions resolve.
- `logs/` — one JSONL trajectory per run.
- `fixtures/` — representative live API responses cached for
  offline use, including the API's error response for the retired
  CO2 indicator. If the fixture files sit flat beside the code
  instead (for example after a GitHub web upload, which does not
  keep folders), the app finds them there too.

### Structured output

The planner emits JSON actions such as
`{"tool": "get_indicator_values", "args": {"indicator": "SP.POP.TOTL",
"countries": ["USA"], "start_year": 2023, "end_year": 2023}}`. Every
action is validated before it runs: the tool name must be approved,
arguments must match the declared types, and undeclared arguments
are refused. The agent never searches free text for a tool name.

### Safety limits

- At most 8 steps per request; at most 2 retries per tool call, and
  only for transient network failures — validation errors and honest
  "no data" answers are never retried.
- Years must be integers from 1960 to 2025. Country codes must be
  valid ISO alpha-3, checked against a local table and then the
  live API; unknown codes are an honest error, never guessed.
- Only `api.worldbank.org` is ever contacted.
- Out-of-scope requests (poems, weather, essays, anything not about
  World Bank indicators) get a polite refusal, never a hallucinated
  answer.

## Evaluation

`eval_tasks.json` holds 12 tasks: single-country lookups, country
comparisons, change over time, an unknown country, an unknown
indicator, a missing observation, the retired CO2 indicator, an
unavailable data source (offline mode), an out-of-scope refusal, a
context follow-up, an invalid year, and a GDP-per-capita comparison.
`run_eval.py` runs them all, writes `results.md`, and saves each
trajectory to `logs/eval_<task>.jsonl`.

Final result: **12 passed, 0 failed.** The first run was 11 passed,
1 failed; the failure is analyzed in `failure_analysis.md`, fixed in
`tools.py`, and the affected task and the full suite were rerun.
The suite was also run a second time from a clean copy of the
project with identical results.

## Known limitations

- **EN.ATM.CO2E.PC (CO2 emissions per capita) is retired.** The
  indicator is still listed in the World Bank catalog, but the
  values endpoint returns "The indicator was not found. It may have
  been deleted or archived." (verified live 2026-12-09). The
  assistant reports it as unavailable and never gives a CO2 number.
- **The default planner is rule-based, not a neural model.** It
  understands the indicator keywords, country names, and phrasings
  in its tables. Unusual phrasings get a clarification request
  instead of a guess.
- **Fixtures cover only USA, CHN, IND, and BRA for 2010–2023.**
  Offline requests outside that range fail honestly.
- **The Ollama live path was not verified in this sandbox** (no
  Ollama server available); it is documented for a machine with
  Ollama installed.
- World Bank values are revised over time; a rerun may return
  slightly different numbers than the ones recorded in `results.md`.

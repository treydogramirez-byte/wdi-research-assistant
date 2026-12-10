# WDI Assistant — Failure Analysis

## First evaluation run: 11 passed, 1 failed

### The one failure: `offline_unknown_country`

Question: "What was the population of Japan in 2023?" (offline mode)

- **What happened:** the agent answered "I couldn't answer that: no
  observations for Population, total in JPN for 2023-2023". It failed
  honestly — it did not invent a number — but the reason it gave was
  wrong. It claimed the World Bank published nothing for Japan in
  2023. The real reason was that the local fixture only covers USA,
  CHN, IND, and BRA, and Japan is not in it.
- **Classification: tool problem.** The planner, the agent loop, and
  the answer composer all behaved correctly. The fault was inside
  `_fixture_values` in `tools.py`: when the fixture file existed but
  held no rows for the requested country, it returned an empty list,
  which the caller read as "no observations published". The fixture
  layer did not distinguish "no data published" from "fixture does
  not cover this country".
- **Fix:** `_fixture_values` now tracks which countries the fixture
  covers. If none of the requested countries are covered, it returns
  an error naming the gap instead of an empty list. The offline
  answer is now: "I couldn't answer that: offline mode and no local
  fixture data for JPN (fixture covers BRA, CHN, IND, USA)".
- **Rerun:** the affected task was rerun and passed; the full suite
  was then rerun from scratch and the clean-copy run confirmed it:
  **12 passed, 0 failed** (was 11 passed, 1 failed).

## Second bug found during final checks: `compare_gdppc_usa_ind_2023`

- **What happened:** the answer to "Compare GDP per capita of the
  United States and India in 2023" listed three countries — United
  States, Peru, and India. Peru was never asked for. The eval judge
  still passed the task because it only checked that the two wanted
  countries and the right number were present.
- **Classification: ordinary code problem (planner).** The country
  extractor matched bare three-letter codes against the upper-cased
  request text, so the word "per" in "per capita" matched the ISO
  code PER (Peru).
- **Fix:** bare codes are now only matched when the user typed them
  in capitals in the original request. The eval judge for that task
  was also tightened to forbid "Peru" in the answer, so the suite
  would catch a repeat.
- **Rerun:** the comparison now returns only USA and India, and the
  full suite plus a clean-copy rerun both give **12 passed,
  0 failed**.

- `retired_co2` (edge): passed by design. The catalog marks
  EN.ATM.CO2E.PC retired, the values tool refuses it with the API's
  own message, and the composer answers "unavailable" with no number.
  Classification if it had failed: retrieval (the source retired
  the indicator) — not a code bug.
- `missing_observation_2025` (edge): life expectancy for the United
  States in 2025 is genuinely null in the live API (verified
  2026-12-09), so the tool reports "no observations" honestly. Note
  that population, GDP, and GDP per capita for 2025 *do* exist, which
  is why the task uses life expectancy.
- `unknown_country`, `unknown_indicator`, `invalid_year_1800`
  (edge): all caught by planner-side validation before any tool
  ran. Classification if they had failed: prompt/context (the
  planner misreading the request) or ordinary code.
- `out_of_scope_poem` (failure): the out-of-scope word list caught
  "poem" and the agent refused with a clarification. Classification
  if it had failed: agent architecture (no refusal path).
- `follow_up_year` (normal): the session file carried the indicator
  and country from the setup question, so "And what about 2020?"
  resolved to USA population 2020 (331,578,104). Classification if
  it had failed: context (session not persisted or not read).
- `lookup_us_pop_2023`, `compare_gdp_usa_chn_2023`,
  `change_life_expectancy_us`, `compare_gdppc_usa_ind_2023`
  (normal): all answered from live API values with the indicator
  name and source cited. Classification if they had failed:
  retrieval or tool (API shape change, bad parsing).

## Known weaknesses not covered by a failing task

- The local planner is rule-based: it only understands the
  indicator keywords, country names, and phrasings in its tables.
  A differently worded question ("How many people live in America?")
  still works ("people" is a keyword), but unusual phrasings fall
  through to "unclear" instead of being understood. That is a
  prompt/planner limitation, not a crash — the agent asks for
  clarification rather than guessing.
- The Ollama live planner (`--live`) is included but was not
  exercised in this sandbox because no Ollama server or model is
  available here. Its output is validated exactly like the local
  planner's, and it falls back to the local planner on any failure.

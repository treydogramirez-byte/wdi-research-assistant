"""Tools for the World Development Indicators research assistant.

Every tool returns a dict with at least:
    {"ok": True/False, "source": <string>, ...}
On success the dict also carries the data. On failure it carries
"error" with a plain-language reason. Nothing here ever invents a
value: a missing observation, an unknown code, or an unreachable
source is reported as an error, never filled in with a guess.

Only https://api.worldbank.org is ever contacted. All other data
comes from the local fixtures/ directory.
"""

import json
import os
import re

import requests

API_BASE = "https://api.worldbank.org/v2"
TIMEOUT = 20

_HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(_HERE, "fixtures")

# ---------------------------------------------------------------------------
# Indicator catalog (the five indicators the brief requires).
# EN.ATM.CO2E.PC is listed in the World Bank catalog, but the values
# endpoint returns "The indicator was not found. It may have been
# deleted or archived." (verified live 2026-12-09). It is marked
# retired here on purpose: the assistant must say so, not guess.
# ---------------------------------------------------------------------------
CATALOG = {
    "SP.POP.TOTL": {
        "code": "SP.POP.TOTL",
        "name": "Population, total",
        "keywords": ["population", "people", "populace", "inhabitants"],
        "status": "active",
    },
    "NY.GDP.MKTP.CD": {
        "code": "NY.GDP.MKTP.CD",
        "name": "GDP (current US$)",
        "keywords": ["gdp", "gross domestic product", "economy size"],
        "status": "active",
    },
    "NY.GDP.PCAP.CD": {
        "code": "NY.GDP.PCAP.CD",
        "name": "GDP per capita (current US$)",
        "keywords": ["gdp per capita", "gdp per person", "income per capita"],
        "status": "active",
    },
    "SP.DYN.LE00.IN": {
        "code": "SP.DYN.LE00.IN",
        "name": "Life expectancy at birth, total (years)",
        "keywords": ["life expectancy", "lifespan", "how long people live"],
        "status": "active",
    },
    "EN.ATM.CO2E.PC": {
        "code": "EN.ATM.CO2E.PC",
        "name": "CO2 emissions (metric tons per capita)",
        "keywords": ["co2", "carbon dioxide", "carbon emissions", "emissions per capita"],
        "status": "retired",
        "retired_note": (
            "The World Bank values endpoint returns: 'The indicator was "
            "not found. It may have been deleted or archived.' No values "
            "can be retrieved for this indicator."
        ),
    },
}

# ---------------------------------------------------------------------------
# Country table: common name variants -> ISO alpha-3 code.
# Anything not in this table is validated against the live API; if the
# API is unreachable it is treated as unknown rather than guessed.
# ---------------------------------------------------------------------------
COUNTRIES = {
    "united states": "USA", "usa": "USA", "us": "USA", "america": "USA",
    "united states of america": "USA",
    "china": "CHN", "peoples republic of china": "CHN",
    "india": "IND", "brazil": "BRA", "brasil": "BRA",
    "japan": "JPN", "germany": "DEU", "united kingdom": "GBR", "uk": "GBR",
    "britain": "GBR", "england": "GBR", "france": "FRA", "italy": "ITA",
    "spain": "ESP", "canada": "CAN", "mexico": "MEX", "russia": "RUS",
    "russian federation": "RUS", "south korea": "KOR", "korea": "KOR",
    "australia": "AUS", "netherlands": "NLD", "holland": "NLD",
    "switzerland": "CHE", "sweden": "SWE", "norway": "NOR",
    "denmark": "DNK", "finland": "FIN", "poland": "POL", "turkey": "TUR",
    "turkiye": "TUR", "egypt": "EGY", "nigeria": "NGA", "kenya": "KEN",
    "south africa": "ZAF", "argentina": "ARG", "chile": "CHL",
    "colombia": "COL", "peru": "PER", "indonesia": "IDN",
    "thailand": "THA", "vietnam": "VNM", "pakistan": "PAK",
    "bangladesh": "BGD", "philippines": "PHL", "new zealand": "NZL",
    "austria": "AUT", "belgium": "BEL", "greece": "GRC", "portugal": "PRT",
    "ireland": "IRL", "israel": "ISR", "saudi arabia": "SAU",
    "united arab emirates": "ARE", "uae": "ARE", "iran": "IRN",
    "iraq": "IRQ", "ukraine": "UKR", "romania": "ROU", "hungary": "HUN",
    "czechia": "CZE", "czech republic": "CZE", "morocco": "MAR",
    "algeria": "DZA", "ethiopia": "ETH", "ghana": "GHA",
    "sri lanka": "LKA", "nepal": "NPL", "myanmar": "MMR", "burma": "MMR",
    "cambodia": "KHM", "laos": "LAO", "mongolia": "MNG", "kazakhstan": "KAZ",
    "uzbekistan": "UZB", "iceland": "ISL", "luxembourg": "LUX",
    "singapore": "SGP", "malaysia": "MYS", "taiwan": "TWN",
}

VALID_CODES = set(COUNTRIES.values())

MIN_YEAR = 1960
MAX_YEAR = 2025


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _load_fixture(name):
    path = os.path.join(FIXTURES, name)
    if not os.path.exists(path):
        # Flat layout fallback: GitHub's web upload does not keep
        # folders, so fixture files may sit beside the code instead
        # of inside fixtures/. Either layout works.
        path = os.path.join(_HERE, name)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _api_get(path, params):
    """GET one World Bank v2 endpoint. Returns (data, error)."""
    url = API_BASE + path
    try:
        resp = requests.get(url, params=params, timeout=TIMEOUT)
    except requests.RequestException as exc:
        return None, "network error contacting api.worldbank.org: %s" % exc
    try:
        data = resp.json()
    except ValueError:
        return None, "the World Bank API returned a response that was not JSON"
    if isinstance(data, dict) and "message" in data:
        detail = data["message"][0].get("value", "unknown API error")
        return None, "World Bank API error: %s" % detail
    return data, None


def validate_country(code):
    """Check an ISO alpha-3 code. Returns (True, None) or (False, reason)."""
    code = (code or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", code or ""):
        return False, "'%s' is not a three-letter country code" % code
    if code in VALID_CODES:
        return True, None
    # Not in the local table: ask the live API once before giving up.
    data, err = _api_get("/country/%s" % code, {"format": "json"})
    if data is not None and isinstance(data, list) and len(data) > 1 and data[1]:
        return True, None
    return False, "unknown country code '%s'" % code


def validate_year(year):
    """Years must be integers in 1960-2025."""
    try:
        year = int(year)
    except (TypeError, ValueError):
        return False, "'%s' is not a year" % year
    if year < MIN_YEAR or year > MAX_YEAR:
        return False, (
            "year %d is outside the supported range %d-%d"
            % (year, MIN_YEAR, MAX_YEAR)
        )
    return True, None


# ---------------------------------------------------------------------------
# Tool 1: search_indicators
# ---------------------------------------------------------------------------
def search_indicators(query):
    """Find an indicator by name or keyword in the local catalog.

    Returns matches with their status. A retired indicator is reported
    as retired, never as if it had data.
    """
    query = (query or "").strip()
    if not query:
        return {"ok": False, "error": "no search text given",
                "source": "local indicator catalog"}
    text = query.lower()
    matches = []
    # An exact code always wins.
    code = query.upper().strip()
    if code in CATALOG:
        entry = dict(CATALOG[code])
        matches.append(entry)
    else:
        for entry in CATALOG.values():
            if text in entry["name"].lower():
                matches.append(dict(entry))
                continue
            if any(kw in text or text in kw for kw in entry["keywords"]):
                matches.append(dict(entry))
    if not matches:
        return {
            "ok": False,
            "error": "no indicator matching '%s' in the catalog" % query,
            "source": "local indicator catalog",
        }
    return {"ok": True, "matches": matches,
            "source": "local indicator catalog"}


# ---------------------------------------------------------------------------
# Tool 2: get_indicator_values
# ---------------------------------------------------------------------------
def _fixture_values(indicator, countries, start_year, end_year):
    """Read observations from the cached fixture file, if present."""
    data = _load_fixture("values_%s.json" % indicator)
    if data is None:
        return None, "no local fixture for %s" % indicator
    if isinstance(data, dict):
        # The fixture holds an API error object (e.g. retired indicator).
        detail = ""
        try:
            detail = data["message"][0].get("value", "")
        except (KeyError, IndexError, TypeError):
            pass
        return None, "fixture holds an API error for %s: %s" % (indicator, detail)
    rows = []
    covered = set()
    for row in data[1]:
        covered.add(row["countryiso3code"])
        if row["countryiso3code"] not in countries:
            continue
        year = int(row["date"])
        if start_year <= year <= end_year:
            rows.append({
                "country": row["countryiso3code"],
                "country_name": row["country"]["value"],
                "year": year,
                "value": row["value"],
            })
    if not covered.intersection(countries):
        # The fixture file exists, but it holds no rows at all for the
        # requested countries. Say that plainly instead of claiming the
        # World Bank published nothing.
        return None, ("no local fixture data for %s "
                      "(fixture covers %s)"
                      % (", ".join(countries), ", ".join(sorted(covered))))
    return rows, None


def get_indicator_values(indicator, countries, start_year, end_year,
                          offline=False):
    """Retrieve observations for an indicator, countries, and year range.

    Live API first; falls back to the local fixture when the API cannot
    be reached. In offline mode only the fixture is used. Observations
    whose value is null are returned as missing, not as zero.
    """
    indicator = (indicator or "").strip().upper()
    if indicator not in CATALOG:
        return {"ok": False,
                "error": "unknown indicator code '%s'" % indicator,
                "source": "local indicator catalog"}
    entry = CATALOG[indicator]
    if entry["status"] == "retired":
        return {"ok": False, "error": entry["retired_note"],
                "indicator": entry["name"],
                "source": "World Bank API v2 (values endpoint)"}
    countries = [c.strip().upper() for c in (countries or [])]
    if not countries:
        return {"ok": False, "error": "no countries given",
                "source": "local validation"}
    for code in countries:
        ok, reason = validate_country(code)
        if not ok:
            return {"ok": False, "error": reason, "source": "country validation"}
    for year in (start_year, end_year):
        ok, reason = validate_year(year)
        if not ok:
            return {"ok": False, "error": reason, "source": "year validation"}
    if int(start_year) > int(end_year):
        return {"ok": False, "error": "start year is after end year",
                "source": "local validation"}

    url = "%s/country/%s/indicator/%s" % (
        API_BASE, ";".join(countries), indicator)
    rows = None
    source = url
    if not offline:
        data, err = _api_get("/country/%s/indicator/%s" % (";".join(countries), indicator),
                             {"format": "json", "date": "%d:%d" % (start_year, end_year),
                              "per_page": 200})
        if data is not None and isinstance(data, list) and len(data) > 1:
            rows = []
            for row in data[1]:
                rows.append({
                    "country": row["countryiso3code"],
                    "country_name": row["country"]["value"],
                    "year": int(row["date"]),
                    "value": row["value"],
                })
        else:
            # API failed: fall through to the fixture, and say so.
            rows, ferr = _fixture_values(indicator, countries,
                                         int(start_year), int(end_year))
            if rows is None:
                return {"ok": False,
                        "error": "World Bank API unreachable (%s) and %s"
                                 % (err, ferr),
                        "source": url}
            source = "local fixture (API unreachable: %s)" % err
    else:
        rows, ferr = _fixture_values(indicator, countries,
                                     int(start_year), int(end_year))
        if rows is None:
            return {"ok": False,
                    "error": "offline mode and %s" % ferr,
                    "source": "local fixture"}
        source = "local fixture (offline mode)"

    missing = [r for r in rows if r["value"] is None]
    present = [r for r in rows if r["value"] is not None]
    if not present:
        return {"ok": False,
                "error": "no observations for %s in %s for %s-%s"
                         % (entry["name"], ", ".join(countries),
                            start_year, end_year),
                "indicator": entry["name"], "source": source}
    return {"ok": True, "indicator": entry["name"], "code": indicator,
            "observations": present,
            "missing": [{"country": r["country"], "year": r["year"]}
                        for r in missing],
            "source": source}


# ---------------------------------------------------------------------------
# Tool 3: compare_values
# ---------------------------------------------------------------------------
def compare_values(indicator, entities, year, offline=False):
    """Rank countries (or two years for one country) on one indicator.

    entities is a list of country codes, or a single country code plus a
    second year passed as year_b in the entities dict form. The simple
    form used by the agent: entities = ["USA", "CHN"], year = 2023.
    """
    ok, reason = validate_year(year)
    if not ok:
        return {"ok": False, "error": reason, "source": "year validation"}
    if isinstance(entities, dict):
        # {"country": "USA", "years": [2010, 2020]} — compare two years.
        country = entities["country"]
        years = sorted(entities["years"])
        result = get_indicator_values(indicator, [country], years[0],
                                      years[-1], offline=offline)
        if not result["ok"]:
            return result
        wanted = {y: None for y in years}
        for obs in result["observations"]:
            wanted[obs["year"]] = obs["value"]
        if any(v is None for v in wanted.values()):
            missing = [y for y, v in wanted.items() if v is None]
            return {"ok": False,
                    "error": "no observation for %s in %s"
                             % (country, ", ".join(str(y) for y in missing)),
                    "indicator": result["indicator"], "source": result["source"]}
        ranked = sorted(wanted.items(), key=lambda kv: kv[1], reverse=True)
        return {"ok": True, "indicator": result["indicator"],
                "code": indicator, "kind": "years",
                "country": country,
                "ranking": [{"year": y, "value": v} for y, v in ranked],
                "source": result["source"]}
    result = get_indicator_values(indicator, entities, year, year,
                                  offline=offline)
    if not result["ok"]:
        return result
    values = {obs["country"]: obs["value"] for obs in result["observations"]}
    missing = [c for c in entities if c not in values]
    if missing:
        return {"ok": False,
                "error": "no %s observation for %s in %d"
                         % (result["indicator"], ", ".join(missing), year),
                "indicator": result["indicator"], "source": result["source"]}
    ranked = sorted(values.items(), key=lambda kv: kv[1], reverse=True)
    return {"ok": True, "indicator": result["indicator"],
            "code": indicator, "kind": "countries", "year": int(year),
            "ranking": [{"country": c, "value": v} for c, v in ranked],
            "source": result["source"]}


# ---------------------------------------------------------------------------
# Tool 4: calculate_change
# ---------------------------------------------------------------------------
def calculate_change(indicator, country, year_a, year_b, offline=False):
    """Absolute and percent change of an indicator between two years."""
    for year in (year_a, year_b):
        ok, reason = validate_year(year)
        if not ok:
            return {"ok": False, "error": reason, "source": "year validation"}
    if int(year_a) == int(year_b):
        return {"ok": False, "error": "the two years are the same",
                "source": "local validation"}
    lo, hi = sorted((int(year_a), int(year_b)))
    result = get_indicator_values(indicator, [country], lo, hi,
                                  offline=offline)
    if not result["ok"]:
        return result
    by_year = {obs["year"]: obs["value"] for obs in result["observations"]}
    if int(year_a) not in by_year or int(year_b) not in by_year:
        missing = [y for y in (int(year_a), int(year_b)) if y not in by_year]
        return {"ok": False,
                "error": "no observation for %s in %s"
                         % (country, ", ".join(str(y) for y in missing)),
                "indicator": result["indicator"], "source": result["source"]}
    old = by_year[int(year_a)]
    new = by_year[int(year_b)]
    change = new - old
    percent = (change / old * 100.0) if old else None
    return {"ok": True, "indicator": result["indicator"],
            "code": indicator, "country": country,
            "year_a": int(year_a), "value_a": old,
            "year_b": int(year_b), "value_b": new,
            "change": change, "percent_change": percent,
            "source": result["source"]}


TOOLS = {
    "search_indicators": {
        "function": search_indicators,
        "description": "Find a World Bank indicator by name or keyword.",
        "args": {"query": "string, e.g. 'population' or 'SP.POP.TOTL'"},
    },
    "get_indicator_values": {
        "function": get_indicator_values,
        "description": "Retrieve indicator observations for countries and a year range.",
        "args": {"indicator": "indicator code, e.g. 'SP.POP.TOTL'",
                 "countries": "list of ISO alpha-3 codes, e.g. ['USA']",
                 "start_year": "integer year, 1960-2025",
                 "end_year": "integer year, 1960-2025"},
    },
    "compare_values": {
        "function": compare_values,
        "description": "Rank countries on one indicator in one year, or two years for one country.",
        "args": {"indicator": "indicator code",
                 "entities": "list of ISO alpha-3 codes, or {'country': code, 'years': [y1, y2]}",
                 "year": "integer year, 1960-2025"},
    },
    "calculate_change": {
        "function": calculate_change,
        "description": "Absolute and percent change of an indicator between two years for one country.",
        "args": {"indicator": "indicator code", "country": "ISO alpha-3 code",
                 "year_a": "integer year, 1960-2025",
                 "year_b": "integer year, 1960-2025"},
    },
}

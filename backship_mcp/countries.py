"""Country name/code resolution for seller-facing input.

Sellers type "France", "UK", "the netherlands" or "ES". The chat model passes
that through more or less verbatim, so the tools need to be forgiving. This
module turns free text into an ISO-ish country code that matches
``data/coverage.yaml``.
"""

from __future__ import annotations

from backship_mcp import data

# Common spellings and local-language names for the markets Back Market
# operates in. Keys are compared lowercased with punctuation stripped.
_EXTRA_NAMES: dict[str, str] = {
    "uk": "GB",
    "u k": "GB",
    "great britain": "GB",
    "britain": "GB",
    "england": "GB",
    "united kingdom": "GB",
    "royaume uni": "GB",
    "usa": "US",
    "u s": "US",
    "u s a": "US",
    "united states": "US",
    "united states of america": "US",
    "america": "US",
    "etats unis": "US",
    "france": "FR",
    "frankreich": "FR",
    "germany": "DE",
    "deutschland": "DE",
    "allemagne": "DE",
    "spain": "ES",
    "espana": "ES",
    "espagne": "ES",
    "italy": "IT",
    "italia": "IT",
    "italie": "IT",
    "belgium": "BE",
    "belgique": "BE",
    "belgie": "BE",
    "netherlands": "NL",
    "the netherlands": "NL",
    "holland": "NL",
    "nederland": "NL",
    "pays bas": "NL",
    "portugal": "PT",
    "austria": "AT",
    "osterreich": "AT",
    "autriche": "AT",
    "ireland": "IE",
    "irlande": "IE",
    "sweden": "SE",
    "suede": "SE",
    "finland": "FI",
    "finlande": "FI",
    "greece": "GR",
    "grece": "GR",
    "slovakia": "SK",
    "slovaquie": "SK",
    "romania": "RO",
    "roumanie": "RO",
    "bulgaria": "BG",
    "bulgarie": "BG",
}


def _normalise(value: str) -> str:
    cleaned = "".join(ch if ch.isalnum() else " " for ch in value.lower())
    return " ".join(cleaned.split())


def _build_index() -> dict[str, str]:
    """Map every known spelling to a country code, sourced from coverage.yaml."""
    index: dict[str, str] = {}
    cov = data.coverage()
    forward = cov.get("forward", {}) or {}

    groups = [
        forward.get("origin_and_destination") or [],
        forward.get("destination_only") or [],
        forward.get("unsupported") or [],
    ]
    for group in groups:
        for entry in group:
            code = str(entry.get("code", "")).upper()
            if not code:
                continue
            index[_normalise(code)] = code
            name = entry.get("name")
            if name:
                index[_normalise(str(name))] = code
            for alias in entry.get("aliases") or []:
                index[_normalise(str(alias))] = code

    for spelling, code in _EXTRA_NAMES.items():
        index.setdefault(_normalise(spelling), code)
    return index


def resolve(value: str | None) -> str | None:
    """Return a country code, or None if the input cannot be understood."""
    if not value or not str(value).strip():
        return None
    return _build_index().get(_normalise(str(value)))


def display_name(code: str) -> str:
    """Human-readable country name for a code, falling back to the code."""
    cov = data.coverage()
    forward = cov.get("forward", {}) or {}
    for group in (
        forward.get("origin_and_destination") or [],
        forward.get("destination_only") or [],
        forward.get("unsupported") or [],
    ):
        for entry in group:
            if str(entry.get("code", "")).upper() == code.upper():
                return str(entry.get("name") or code)
    return code

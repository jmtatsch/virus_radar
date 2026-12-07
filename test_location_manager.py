"""Tests for the province mapping and location handling in location_manager."""

import pandas as pd
import pytest
import reverse_geocoder as rg

from location_manager import (
    canonical_province_key,
    find_province_index,
    province2region,
    province_short2english,
    province_short2german,
    province_to_short,
)

VALID_REGIONS = ["Mitte (West)", "Norden (West)", "Osten", "Sueden"]

# how our sources spell a Bundesland, and the short code it has to resolve to
PROVINCE_SPELLINGS = [
    ("Bayern", "BY"),
    ("Bavaria", "BY"),  # reverse_geocoder and ipinfo
    ("Baden-Württemberg", "BW"),
    ("Baden-Wuerttemberg", "BW"),  # reverse_geocoder and the RKI data sets
    ("Baden-Wurttemberg", "BW"),
    ("Thüringen", "TH"),
    ("Thueringen", "TH"),  # the RKI data sets
    ("Thuringia", "TH"),  # reverse_geocoder
    ("Hesse", "HE"),
    ("Hessen", "HE"),
    ("Lower Saxony", "NI"),
    ("Niedersachsen", "NI"),
    ("North Rhine-Westphalia", "NW"),
    ("Mecklenburg-Western Pomerania", "MV"),
    ("Mecklenburg-Vorpommern", "MV"),
    ("  bayern  ", "BY"),
]

# one coordinate inside every Bundesland
COORDINATES = {
    "BW": (48.7758, 9.1829),
    "BY": (48.1372, 11.5755),
    "BE": (52.5200, 13.4050),
    "BB": (52.4000, 13.0600),
    "HB": (53.0793, 8.8017),
    "HH": (53.5511, 9.9937),
    "HE": (50.1109, 8.6821),
    "MV": (53.6355, 11.4012),
    "NI": (52.3759, 9.7320),
    "NW": (51.2277, 6.7735),
    "RP": (49.9929, 8.2473),
    "SL": (49.2402, 6.9969),
    "SN": (51.0504, 13.7373),
    "ST": (52.1205, 11.6276),
    "SH": (54.3233, 10.1228),
    "TH": (50.9848, 11.0299),
}

ARE_DATA = "data/ARE-Konsultationsinzidenz/ARE-Konsultationsinzidenz.tsv"


@pytest.mark.parametrize("name, expected_short", PROVINCE_SPELLINGS)
def test_province_to_short_accepts_every_spelling(name, expected_short):
    """Every spelling our sources use has to resolve to the same short code."""
    assert province_to_short(name) == expected_short


@pytest.mark.parametrize("short, coordinates", sorted(COORDINATES.items()))
def test_reverse_geocoding_resolves_every_bundesland(short, coordinates):
    """Coordinates -> province name -> short code -> region for all 16 Bundesländer."""
    province = rg.search(coordinates, mode=1)[0]["admin1"]
    assert province_to_short(province) == short, f"{province} did not resolve to {short}"
    assert province2region[short] in VALID_REGIONS


def test_geretsried_location():
    """The location from the logs that the region preselection was built on."""
    province = rg.search((47.8578, 11.4805), mode=1)[0]["admin1"]
    assert province_to_short(province) == "BY"
    assert province2region["BY"] == "Sueden"


def test_all_bundeslaender_are_mapped():
    """German name, English name and region must cover the same 16 short codes."""
    assert set(province_short2german) == set(province_short2english)
    assert set(province_short2german) == set(province2region)
    assert len(province2region) == 16
    for short, region in province2region.items():
        assert region in VALID_REGIONS, f"invalid region {region} for {short}"


def test_regions_match_the_assignment_published_by_the_rki():
    """GrippeWeb ships the Bundesland-to-region table; ours has to agree with it."""
    table = pd.read_csv(
        "data/GrippeWeb_Daten_des_Wochenberichts/Kontextmaterialien/GrippeWeb_Zuordung_Regionen.tsv",
        sep="\t",
    )
    table = table[table["Region"] != "Bundesweit"]
    assert len(table) == 16
    for bundesland, region in zip(table["Bundesland"], table["Region"]):
        assert province2region[province_to_short(bundesland)] == region, bundesland


def test_find_province_index_matches_rki_bundesland_names():
    """An English province name has to find the German name used in the RKI data."""
    bundeslaender = sorted(pd.read_csv(ARE_DATA, sep="\t")["Bundesland"].unique())

    for short, english_name in province_short2english.items():
        index = find_province_index(bundeslaender, english_name)
        assert index is not None, f"{english_name} not found in {bundeslaender}"
        assert province_to_short(bundeslaender[index]) == short


def test_find_province_index_reports_no_match_as_none():
    """None rather than 0, so a match on the first entry stays distinguishable."""
    assert find_province_index(["Baden-Wuerttemberg", "Bayern"], "Bavaria") == 1
    assert find_province_index(["Baden-Wuerttemberg", "Bayern"], "Baden-Württemberg") == 0
    assert find_province_index(["Baden-Wuerttemberg", "Bayern"], "Vienna") is None
    assert find_province_index([], "Bayern") is None


def test_unknown_province_is_rejected():
    """A province outside Germany must not be mapped to a Bundesland."""
    assert province_to_short("Vienna") is None
    assert province_to_short("Île-de-France") is None
    assert province_to_short(None) is None
    assert province_to_short("") is None


def test_canonical_key_folds_umlaut_spellings():
    """Different umlaut spellings fold together, different states stay apart."""
    assert canonical_province_key("Thüringen") == canonical_province_key("Thueringen")
    assert canonical_province_key("Baden-Württemberg") == canonical_province_key(
        "Baden-Wuerttemberg"
    )
    assert canonical_province_key("Sachsen") != canonical_province_key("Sachsen-Anhalt")
    assert len(set(map(canonical_province_key, province_short2german.values()))) == 16


class FakeResponse:
    """What ipinfo.io answers, reduced to what lookup_ip reads."""

    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        """The fake request always succeeds."""

    def json(self):
        """The decoded body."""
        return self.payload


GERETSRIED = {
    "city": "Geretsried", "region": "Bavaria", "country": "DE", "loc": "47.8578,11.4805"
}
VIENNA = {"city": "Vienna", "region": "Vienna", "country": "AT", "loc": "48.2082,16.3738"}


def location_for(monkeypatch, payload, allowed=True, ip_address="8.8.4.4", browser=None):
    """Build a LocationManager with ipinfo, consent and browser position faked."""
    import location_manager as lm

    requested = []

    def fake_get(url, timeout):
        requested.append(url)
        return FakeResponse(payload)

    lm.lookup_ip.clear()
    monkeypatch.setattr(lm, "get_forwarded_ip", lambda: ip_address)
    monkeypatch.setattr(lm.requests, "get", fake_get)
    monkeypatch.setattr(lm, "ip_lookup_allowed", lambda: allowed)
    monkeypatch.setattr(lm.st, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        lm,
        "streamlit_geolocation",
        lambda: browser or {"latitude": None, "longitude": None},
    )
    return lm.LocationManager, requested


def test_no_request_is_sent_without_consent(monkeypatch):
    """The visitor's IP address stays here until they allow the lookup."""
    manager, requested = location_for(monkeypatch, GERETSRIED, allowed=False)

    location = manager().location

    assert requested == []
    assert location["latitude"] is None
    assert location["province_short"] is None
    assert location["region"] == "Unknown"


def test_location_inside_germany_is_resolved(monkeypatch):
    """With consent, the lookup fills in short code, German name and region."""
    manager, requested = location_for(monkeypatch, GERETSRIED)

    location = manager().location

    assert requested == ["https://ipinfo.io/8.8.4.4/json"]
    assert location["city"] == "Geretsried"
    assert location["latitude"] == 47.8578
    assert location["province_short"] == "BY"
    assert location["province_de"] == "Bayern"
    assert location["region"] == "Sueden"


def test_bundesland_does_not_depend_on_how_ipinfo_spells_it(monkeypatch):
    """ipinfo calls Berlin 'State of Berlin'; the coordinates decide instead."""
    berlin = {"city": "Berlin", "region": "State of Berlin", "country": "DE", "loc": "52.5244,13.4105"}
    manager, _ = location_for(monkeypatch, berlin)

    location = manager().location

    assert location["province_short"] == "BE"
    assert location["province_de"] == "Berlin"


def test_location_outside_germany_keeps_coordinate_keys(monkeypatch):
    """
    A visitor outside Germany used to leave location without latitude/longitude,
    which made the Abwasser tab raise a KeyError.
    """
    manager, _ = location_for(monkeypatch, VIENNA)

    location = manager().location

    assert location["latitude"] is None
    assert location["longitude"] is None
    assert location["province_short"] is None
    assert location["region"] == "Unknown"


def test_ip_lookup_is_not_repeated_on_every_rerun(monkeypatch):
    """Streamlit reruns the script per interaction; ipinfo is asked only once."""
    manager, requested = location_for(monkeypatch, GERETSRIED)

    first = manager().location
    second = manager().location

    assert len(requested) == 1
    assert first == second


def test_browser_position_makes_the_ip_lookup_unnecessary(monkeypatch):
    """A position shared by the browser is resolved offline, with no request."""
    manager, requested = location_for(
        monkeypatch, VIENNA, browser={"latitude": 52.52, "longitude": 13.405}
    )

    location = manager().location

    assert requested == []
    assert location["province_short"] == "BE"


@pytest.mark.parametrize(
    "forwarded", ["192.168.1.20", "127.0.0.1", "8.8.8.8/../../evil", "not an ip", ""]
)
def test_only_public_ip_addresses_are_looked_up(monkeypatch, forwarded):
    """
    X-Forwarded-For comes from the client. Anything but a public address is
    neither sent to ipinfo nor allowed to shape the request URL.
    """
    manager, requested = location_for(monkeypatch, GERETSRIED, ip_address=forwarded)

    location = manager().location

    assert requested == []
    assert location["latitude"] is None

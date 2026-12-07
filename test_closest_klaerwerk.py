"""Tests for the helper functions of the page."""

import pandas as pd
from datasets import find_closest_klaerwerk
from traffic_lights import render_traffic_lights

ABWASSER_DATA = "data/Abwassersurveillance_AMELAG/amelag_einzelstandorte.tsv"


def test_find_closest_klaerwerk():
    """
    Test the find_closest_klaerwerk function with a known location and dataset.
    """
    # Test location from logs
    user_location = {
        "city": "Geretsried",
        "country": "DE",
        "province": "Bavaria",
        "latitude": 47.8578,
        "longitude": 11.4805,
        "province_short": "BY",
        "region": "Sueden",
    }

    print("Loading Abwasser data...")
    abwasser = pd.read_csv(ABWASSER_DATA, sep="\t")

    print(f"Total rows in dataset: {len(abwasser)}")
    print(f"Total distinct standorte: {len(abwasser['standort'].unique())}")
    print()

    # Run the test
    result = find_closest_klaerwerk(abwasser, user_location)
    print(f"\nResult: {result}")

    # Assertion
    assert result == "Starnberg", f"Expected 'Starnberg' but got '{result}'"
    print("\n✓ Test passed: Starnberg is the closest Klärwerk to Geretsried")


def test_find_closest_klaerwerk_uses_geodesic_distance():
    """
    Measuring in raw degrees rather than kilometres used to pick the wrong plant.

    For this location in northern Baden-Württemberg, squared degree distance
    favours Stuttgart (57 km away) over Heidelberg (39 km away), because it
    treats a degree of longitude as if it were as wide as a degree of latitude.
    """
    user_location = {"latitude": 49.3, "longitude": 9.2}
    abwasser = pd.read_csv(ABWASSER_DATA, sep="\t")

    assert find_closest_klaerwerk(abwasser, user_location) == "Heidelberg"


def test_find_closest_klaerwerk_without_any_standort():
    """An empty data set yields no plant instead of raising."""
    empty = pd.DataFrame({"standort": pd.Series(dtype="object")})

    assert find_closest_klaerwerk(empty, {"latitude": 48.0, "longitude": 11.0}) is None


def test_render_traffic_lights_without_data():
    """
    An empty selection must not reach st.columns(0), which raises.

    This happens whenever the user deselects every age group.
    """
    render_traffic_lights({})
    render_traffic_lights({}, "Some heading")


def test_find_closest_klaerwerk_in_the_largest_cities():
    """
    Plants named after a district ('Berlin Ruhleben', 'Hamburg 01',
    'Düsseldorf (Nord)') could not be geocoded, so a visitor in Berlin was sent
    to Potsdam and one in Hamburg to Hetlingen.
    """
    abwasser = pd.read_csv(ABWASSER_DATA, sep="\t")
    expectations = {
        "Berlin": (52.52, 13.405),
        "Hamburg": (53.55, 9.99),
        "Düsseldorf": (51.23, 6.77),
        "Hannover": (52.37, 9.73),
    }
    for city, (latitude, longitude) in expectations.items():
        result = find_closest_klaerwerk(
            abwasser, {"latitude": latitude, "longitude": longitude}
        )
        assert result.startswith(city), f"{city} resolved to {result}"

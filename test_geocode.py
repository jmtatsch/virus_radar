from geocode import Geocoder, geocode_klaerwerk, klaerwerk_name_candidates


def test_geocode():
    """
    Test the geocode function of the Geocoder class.
    """
    # Create an instance of the Geocoder class
    geocoder = Geocoder()

    # Test cases
    test_cases = [
        ("Los Angeles", "CA", None),
        ("Munich", None, None),
        ("München", None, None),
        ("Altötting", "BY", "DE"),
        ("Wolfratshausen", "BY", "DE"),
        ("Geretsried", "BY", "DE"),
        ("Starnberg", "BY", "DE"),
        ("Bad Tölz", "BY", "DE"),
    ]

    for city, state, country in test_cases:
        result = geocoder.geocode(city, country)
        print(f"Coordinates of {city}, {state}, {country}: {result}")

        assert result != (None, None), f"Geocode failed for {city}, {state}, {country}"


def test_alternate_names_match_whole_entries_only():
    """A substring search used to find 'Berg' inside the alternate names of other towns."""
    geocoder = Geocoder()

    assert geocoder.geocode("Munich", "DE") != (None, None)
    assert geocoder.geocode("Frankfurt", "DE", admin1="05") != (None, None)
    assert geocoder.geocode("Bad", "DE") == (None, None)


def test_klaerwerk_name_candidates():
    """The town a plant is named after is among the candidates."""
    assert "Berlin" in klaerwerk_name_candidates("Berlin Ruhleben")
    assert "Dortmund" in klaerwerk_name_candidates("Dortmund-Deusen")
    assert "Düsseldorf" in klaerwerk_name_candidates("Düsseldorf (Nord)")
    assert "Hamburg" in klaerwerk_name_candidates("Hamburg 01")
    assert klaerwerk_name_candidates("Bad Tölz")[0] == "Bad Tölz"


def test_geocode_klaerwerk_respects_the_bundesland():
    """'Berg' in Baden-Württemberg was placed at the larger Berg in Bavaria."""
    geocoder = Geocoder()

    berlin = geocode_klaerwerk(geocoder, "Berlin Ruhleben", "BE")
    assert abs(berlin[0] - 52.52) < 0.3 and abs(berlin[1] - 13.4) < 0.5

    frankfurt = geocode_klaerwerk(geocoder, "Frankfurt-Griesheim", "HE")
    assert abs(frankfurt[0] - 50.11) < 0.3 and abs(frankfurt[1] - 8.68) < 0.5

    in_bavaria = geocoder.geocode("Berg", "DE", admin1="02")
    assert geocode_klaerwerk(geocoder, "Berg", "BW") != in_bavaria

    assert geocode_klaerwerk(geocoder, "Emschermündung", "NW") != (None, None)

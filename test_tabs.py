"""Tests for how the tabs keep and preselect the visitor's selections."""

import pytest

import tabs
from tabs import keep_selections, select_initially, select_several_initially, widget_keys


@pytest.fixture(name="state")
def fixture_state(monkeypatch):
    """A plain dict in place of Streamlit's session state."""
    state = {}
    monkeypatch.setattr(tabs.st, "session_state", state)
    return state


def test_default_is_shown_until_the_visitor_is_located(state):
    select_initially("region", ["Bundesweit", "Osten", "Sueden"], "Bundesweit", located="Unknown")
    assert state["region"] == "Bundesweit"


def test_located_entry_is_selected_once_and_the_visitors_choice_then_stands(state):
    regions = ["Bundesweit", "Osten", "Sueden"]
    select_initially("region", regions, "Bundesweit", located="Osten")
    assert state["region"] == "Osten"

    state["region"] = "Sueden"  # the visitor picks another region
    select_initially("region", regions, "Bundesweit", located="Osten")
    assert state["region"] == "Sueden"


def test_nearest_plant_is_selected_again_in_another_bundesland(state):
    """The context is the Bundesland: changing it preselects the nearest plant there."""
    select_initially("plant", ["Augsburg", "München"], "Augsburg", located="München", context="BY")
    state["plant"] = "Augsburg"
    select_initially("plant", ["Potsdam", "Cottbus"], "Cottbus", located="Potsdam", context="BB")
    assert state["plant"] == "Potsdam"


def test_selection_no_longer_on_offer_falls_back_to_the_default(state):
    """Without a location, a plant of the previous Bundesland must not linger."""
    state["plant"] = "Augsburg"
    select_initially("plant", ["Cottbus", "Potsdam"], "Cottbus")
    assert state["plant"] == "Cottbus"


def test_multiselect_keeps_an_emptied_selection_and_drops_unknown_entries(state):
    select_several_initially("ages", ["0-4", "5-14", "60+"], ["0-4"])
    assert state["ages"] == ["0-4"]

    state["ages"] = []  # emptied by the visitor: not refilled behind their back
    select_several_initially("ages", ["0-4", "5-14", "60+"], ["0-4"])
    assert state["ages"] == []

    state["ages"] = ["0-4", "15-34"]
    select_several_initially("ages", ["0-4", "5-14", "60+"], ["0-4"])
    assert state["ages"] == ["0-4"]


def test_every_selection_widget_is_kept_across_a_closed_tab(state):
    """
    A widget whose key is missing from widget_keys would lose its selection
    whenever the visitor looks at another tab.
    """
    import ast

    with open("tabs.py", encoding="utf-8") as source:
        tree = ast.parse(source.read())
    keys = {
        keyword.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") in ("selectbox", "multiselect")
        for keyword in node.keywords
        if keyword.arg == "key"
    }
    assert keys == set(widget_keys)

    state["region"] = "Osten"
    keep_selections()
    assert state == {"region": "Osten"}

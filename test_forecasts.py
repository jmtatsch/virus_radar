"""Tests for the forecasting pipeline of the page."""

import numpy as np
import pandas as pd

from datasets import drop_discontinued_series
from forecast import add_forecasts, prepare_weekly_series
from traffic_lights import get_traffic_light_status, series_without_forecast

ABWASSER_DATA = "data/Abwassersurveillance_AMELAG/amelag_einzelstandorte.tsv"
WEEK = pd.Timedelta(days=7)


def abwasser_data() -> pd.DataFrame:
    """The wastewater data set, prepared the way the Abwasser tab does it."""
    raw = pd.read_csv(ABWASSER_DATA, sep="\t", parse_dates=["datum"])
    raw = raw.rename(columns={"loess_vorhersage": "vorhersage"})
    return raw[~raw["typ"].str.endswith("A+B")]


def abwasser_series(standort: str) -> pd.DataFrame:
    """One Klärwerk's measurements, prepared the way the Abwasser tab does it."""
    raw = abwasser_data()
    return raw[raw["standort"] == standort].set_index("datum")


def seasonal_frame(values: np.ndarray, start: str = "2022-01-07") -> pd.DataFrame:
    """A single weekly series on the W-FRI grid, ready for add_forecasts."""
    index = pd.date_range(start, periods=len(values), freq="W-FRI")
    return pd.DataFrame({"y": values, "g": "a"}, index=index)


def test_forecast_is_never_negative_for_real_sites():
    """
    These three sites used to forecast a negative viral load, down to -585808.

    Viral load is never observed below zero, so a forecast below zero is an
    artefact of extrapolating an additive trend.
    """
    for standort in ("Berlin Waßmannsdorf", "Leipzig", "Germersheim"):
        forecasted = add_forecasts(
            abwasser_series(standort), ["vorhersage"], facet_col="typ"
        )
        values = forecasted["vorhersage_forecast"].dropna()
        assert not values.empty, f"no forecast produced for {standort}"
        assert (values >= 0).all(), f"negative forecast for {standort}"


def test_forecast_dates_are_not_thrown_back_to_1970():
    """
    Braunschweig has interior gaps. Dropping those weeks stripped the frequency
    off the index, statsmodels fell back to a RangeIndex and coercing those
    integers to datetimes dated the whole forecast to 1970-01-01.
    """
    frame = abwasser_series("Braunschweig")
    forecasted = add_forecasts(frame, ["vorhersage"], facet_col="typ")
    forecast_rows = forecasted.dropna(subset=["vorhersage_forecast"])

    assert not forecast_rows.empty
    assert forecast_rows.index.min() > pd.Timestamp("2020-01-01")
    assert forecast_rows.index.min() > frame.index.max() - pd.Timedelta(days=30)


def test_forecast_continues_the_weekly_grid():
    """The forecast starts the week after the last observation and stays weekly."""
    values = 1000 + 200 * np.sin(np.arange(160) * 2 * np.pi / 52)
    frame = seasonal_frame(values)

    forecasted = add_forecasts(frame, ["y"], facet_col="g", prediction_horizon=12)
    forecast_rows = forecasted.dropna(subset=["y_forecast"])

    assert len(forecast_rows) == 12
    assert forecast_rows.index.min() == frame.index.max() + WEEK
    assert (forecast_rows.index.to_series().diff().dropna() == WEEK).all()


def test_steeply_declining_series_stays_non_negative():
    """A series falling towards zero levels off above it instead of crossing it."""
    values = np.linspace(10000, 100, 160) + 200 * np.sin(
        np.arange(160) * 2 * np.pi / 52
    )
    forecast = add_forecasts(seasonal_frame(values), ["y"], facet_col="g")[
        "y_forecast"
    ].dropna()

    assert len(forecast) == 12
    assert (forecast >= 0).all()


def test_forecast_follows_a_clear_seasonal_pattern():
    """
    With several clean cycles on record the forecast has to follow the cycle
    rather than carry the last value forward.
    """
    weeks = np.arange(260 + 12)
    values = 1000 + 800 * np.sin(weeks * 2 * np.pi / 52)
    frame = seasonal_frame(values[:260])

    forecast = add_forecasts(frame, ["y"], facet_col="g")["y_forecast"].dropna()

    error = np.abs(forecast.to_numpy() - values[260:]).mean()
    unchanged_error = np.abs(values[259] - values[260:]).mean()
    assert error < unchanged_error / 2


def test_flat_series_is_not_given_an_invented_wave():
    """
    One wave on record and a quiet year since: the forecast stays near the
    current level instead of repeating that wave, as the seasonal model did for
    Influenza B.
    """
    values = np.full(130, 50.0)
    values[20:32] = 5000  # a single wave, 110 weeks before the forecast starts
    frame = seasonal_frame(values)

    forecast = add_forecasts(frame, ["y"], facet_col="g")["y_forecast"].dropna()

    assert forecast.max() < 200


def test_short_history_still_gets_a_forecast():
    """
    Less than two seasonal cycles rules out the seasonal model only. The gap
    between the last measurement and today still has to be bridged.
    """
    frame = seasonal_frame(np.linspace(100, 160, 60))

    forecasted = add_forecasts(frame, ["y"], facet_col="g")
    forecast = forecasted["y_forecast"].dropna()

    assert len(forecast) == 12
    assert forecast.index.min() == frame.index.max() + WEEK
    assert series_without_forecast(forecasted, "y", "g") == []


def test_too_short_history_is_skipped():
    """A handful of weeks is nothing to forecast from."""
    frame = seasonal_frame(np.linspace(1, 8, 8))

    forecasted = add_forecasts(frame, ["y"], facet_col="g")

    assert "y_forecast" not in forecasted.columns
    assert series_without_forecast(forecasted, "y", "g") == ["a"]


def test_forecast_starts_one_week_after_a_sunday_dated_observation():
    """
    GrippeWeb weeks are dated to their Sunday. On a fixed Friday grid the forecast
    began 12 days after the last value; it has to continue the series' own rhythm.
    """
    index = pd.date_range("2022-01-02", periods=160, freq="W-SUN")
    values = 5 + 3 * np.sin(np.arange(160) * 2 * np.pi / 52)
    frame = pd.DataFrame({"y": values, "g": "a"}, index=index)

    forecast_rows = add_forecasts(frame, ["y"], facet_col="g").dropna(
        subset=["y_forecast"]
    )

    assert forecast_rows.index.min() == index[-1] + WEEK
    assert (forecast_rows.index.dayofweek == 6).all()


def test_forecast_starts_one_week_after_the_last_daily_measurement():
    """Wastewater values are daily; the weekly grid ends on the last one."""
    frame = abwasser_series("Starnberg")
    forecasted = add_forecasts(frame, ["vorhersage"], facet_col="typ")

    for typ, rows in forecasted.groupby("typ"):
        last_measured = rows["vorhersage"].dropna().index.max()
        first_forecast = rows["vorhersage_forecast"].dropna().index.min()
        assert first_forecast == last_measured + WEEK, typ


def test_discontinued_wastewater_series_are_dropped():
    """
    Zweibrücken stopped reporting in December 2024 and used to be offered with a
    forecast from early 2025 as its current situation.
    """
    raw = abwasser_data()
    active = drop_discontinued_series(raw)

    assert "Zweibrücken" in set(raw["standort"])
    assert "Zweibrücken" not in set(active["standort"])
    assert "Starnberg" in set(active["standort"])
    newest = active["datum"].max()
    last_per_series = active.dropna(subset=["vorhersage"]).groupby(
        ["standort", "typ"]
    )["datum"].max()
    assert (last_per_series >= newest - pd.Timedelta(days=56)).all()


def test_discontinued_series_are_judged_against_the_data_not_today():
    """A stale copy of the data set must not lose every series."""
    old = pd.DataFrame({
        "standort": "A",
        "typ": "SARS-CoV-2",
        "datum": pd.date_range("2020-01-01", periods=30, freq="D"),
        "vorhersage": 1.0,
    })
    gone = old.assign(standort="B", datum=old["datum"] - pd.Timedelta(days=200))

    kept = drop_discontinued_series(pd.concat([old, gone]))

    assert set(kept["standort"]) == {"A"}


def test_prepare_weekly_series_keeps_a_contiguous_weekly_grid():
    """Gaps inside the observed span are bridged, not dropped."""
    values = pd.Series(np.linspace(100, 200, 120), index=pd.date_range(
        "2023-01-06", periods=120, freq="W-FRI"))
    values.iloc[40:60] = np.nan  # a 20 week hole, wider than the ffill limit

    weekly = prepare_weekly_series(values, "test")

    assert weekly is not None
    assert len(weekly) == 120
    assert not weekly.isna().any()
    assert weekly.index.freq is not None
    assert (weekly.index.to_series().diff().dropna() == WEEK).all()


def test_prepare_weekly_series_rejects_a_mostly_invented_series():
    """A series that is nearly all interpolation is not worth fitting."""
    values = pd.Series(np.linspace(100, 200, 200), index=pd.date_range(
        "2022-01-07", periods=200, freq="W-FRI"))
    values.iloc[20:180] = np.nan

    assert prepare_weekly_series(values, "test") is None


def test_traffic_light_marks_a_forecast_derived_value():
    """
    'Aktuelle Lage' falls back to the forecast when observations stop before
    today, and has to say so.
    """
    today = pd.Timestamp.today().normalize()
    observed_index = pd.date_range(end=today - pd.Timedelta(days=21), periods=30,
                                   freq="W-FRI")
    forecast_index = pd.date_range(start=observed_index[-1], periods=5, freq="W-FRI")[1:]
    observed = pd.DataFrame(
        {"y": np.linspace(1, 30, 30), "g": "a"}, index=observed_index
    )
    forecast = pd.DataFrame(
        {"y_forecast": [31.0] * len(forecast_index), "g": "a"}, index=forecast_index
    )

    status = get_traffic_light_status(
        pd.concat([observed, forecast]).sort_index(), "y", facet_col="g"
    )

    assert status["a"]["is_forecast"] is True
    assert status["a"]["date"] in forecast_index


def test_traffic_light_prefers_a_current_observation():
    """With observations up to today the value is not flagged as a forecast."""
    today = pd.Timestamp.today().normalize()
    frame = pd.DataFrame(
        {"y": np.linspace(1, 30, 30), "g": "a"},
        index=pd.date_range(end=today, periods=30, freq="W-FRI"),
    )

    status = get_traffic_light_status(frame, "y", facet_col="g")

    assert status["a"]["is_forecast"] is False


def test_series_without_forecast_names_only_the_missing_ones():
    """One series with a forecast, one without."""
    index = pd.date_range("2024-01-05", periods=4, freq="W-FRI")
    frame = pd.concat([
        pd.DataFrame({"y": [1.0, 2, 3, 4], "y_forecast": [np.nan] * 4, "g": "a"},
                     index=index),
        pd.DataFrame({"y": [np.nan] * 4, "y_forecast": [5.0, 6, 7, 8], "g": "a"},
                     index=index),
        pd.DataFrame({"y": [1.0, 2, 3, 4], "y_forecast": [np.nan] * 4, "g": "b"},
                     index=index),
    ])

    assert series_without_forecast(frame, "y", "g") == ["b"]


def test_traffic_light_thresholds_are_p20_and_p80():
    """Red only in the top quintile of the history, green only in the bottom one."""
    today = pd.Timestamp.today().normalize()
    index = pd.date_range(end=today, periods=101, freq="D")

    def color_for(current: float) -> str:
        values = np.arange(101, dtype=float)
        values[-1] = current
        frame = pd.DataFrame({"y": values, "g": "a"}, index=index)
        return get_traffic_light_status(frame, "y", facet_col="g")["a"]["color"]

    assert color_for(95) == "🔴"
    assert color_for(70) == "🟡"
    assert color_for(30) == "🟡"
    assert color_for(5) == "🟢"


def test_grippeweb_regional_view_holds_one_value_per_week():
    """
    'Bundesweit' is broken down into eight age groups. The regional chart has to
    show the all-ages row only, as it does for the four regions.
    """
    from traffic_lights import all_ages

    grippeweb = pd.read_csv(
        "data/GrippeWeb_Daten_des_Wochenberichts/GrippeWeb_Daten_des_Wochenberichts.tsv",
        sep="\t",
    )
    for region in grippeweb["Region"].unique():
        view = grippeweb[
            (grippeweb["Region"] == region) & (grippeweb["Altersgruppe"] == all_ages)
        ]
        assert not view.empty, region
        assert not view.duplicated(["Erkrankung", "Kalenderwoche"]).any(), region


def test_series_are_ordered_by_age_not_alphabetically():
    """'Alle' first, then '5-14' before '15-34'; other names stay alphabetical."""
    from traffic_lights import all_ages_label, series_sort_key

    groups = ["15-34", "5-14", "60+", "0-4", all_ages_label, "35-59"]
    assert sorted(groups, key=series_sort_key) == [
        all_ages_label, "0-4", "5-14", "15-34", "35-59", "60+"
    ]
    assert sorted(["SARS-CoV-2", "Influenza A"], key=series_sort_key) == [
        "Influenza A", "SARS-CoV-2"
    ]


def test_traffic_light_reports_the_last_measurement():
    """The page names the last real measurement when today's value is a forecast."""
    today = pd.Timestamp.today().normalize()
    observed_index = pd.date_range(end=today - pd.Timedelta(days=21), periods=30,
                                   freq="D")
    frame = pd.concat([
        pd.DataFrame({"y": np.linspace(1, 30, 30), "g": "a"}, index=observed_index),
        pd.DataFrame({"y_forecast": [31.0], "g": "a"}, index=[today]),
    ])

    status = get_traffic_light_status(frame, "y", facet_col="g")

    assert status["a"]["is_forecast"] is True
    assert status["a"]["last_observed"] == observed_index[-1]


def test_forecast_comes_with_a_band_that_widens():
    """The band encloses the forecast, stays non-negative and never narrows."""
    rng = np.random.default_rng(0)
    values = 1000 + 800 * np.sin(np.arange(200) * 2 * np.pi / 52) + rng.normal(0, 60, 200)
    forecasted = add_forecasts(seasonal_frame(np.clip(values, 1, None)), ["y"], facet_col="g")
    rows = forecasted.dropna(subset=["y_forecast"])

    assert len(rows) == 12
    assert (rows["y_forecast_lower"] >= 0).all()
    assert (rows["y_forecast_lower"] <= rows["y_forecast"]).all()
    assert (rows["y_forecast"] <= rows["y_forecast_upper"]).all()
    assert (rows["y_forecast_lower"] < rows["y_forecast_upper"]).all()
    log_width = np.log1p(rows["y_forecast_upper"]) - np.log1p(rows["y_forecast_lower"])
    assert (log_width.diff().dropna() >= -1e-9).all()


def test_band_is_wider_for_a_more_volatile_series():
    """The width comes from how much the series itself has moved."""
    from forecast import _interval_half_widths

    rng = np.random.default_rng(1)
    calm = np.cumsum(rng.normal(0, 0.02, 150)) + 5
    wild = np.cumsum(rng.normal(0, 0.2, 150)) + 5

    assert (_interval_half_widths(wild, 4) > _interval_half_widths(calm, 4)).all()


def test_band_holds_most_later_values_on_real_data():
    """
    Backtest on GrippeWeb: the band is meant to hold the later value in about 8
    of 10 cases. Wide margins, this guards against a band that is plainly off.
    """
    from forecast import forecast_weekly

    grippeweb = pd.read_csv(
        "data/GrippeWeb_Daten_des_Wochenberichts/GrippeWeb_Daten_des_Wochenberichts.tsv",
        sep="\t",
    )
    series = grippeweb[
        (grippeweb["Region"] == "Bundesweit")
        & (grippeweb["Altersgruppe"] == "00+")
        & (grippeweb["Erkrankung"] == "ARE")
    ]["Inzidenz"].reset_index(drop=True)
    weekly = pd.Series(
        series.to_numpy(dtype=float),
        index=pd.date_range("2011-06-05", periods=len(series), freq="W-SUN"),
    )

    inside = []
    for origin in range(12):
        cut = len(weekly) - 4 - origin * 8
        _, lower, upper, _ = forecast_weekly(weekly.iloc[:cut], 4, 52)
        actual = weekly.iloc[cut : cut + 4].to_numpy()
        inside.extend((lower <= actual) & (actual <= upper))

    assert 0.6 <= np.mean(inside) <= 1.0


def test_traffic_light_carries_the_band_of_a_forecast_value():
    """The range shown next to a forecast-based value is the band at that date."""
    today = pd.Timestamp.today().normalize()
    observed_index = pd.date_range(end=today - pd.Timedelta(days=21), periods=30, freq="D")
    frame = pd.concat([
        pd.DataFrame({"y": np.linspace(1, 30, 30), "g": "a"}, index=observed_index),
        pd.DataFrame(
            {"y_forecast": [31.0], "y_forecast_lower": [25.0], "y_forecast_upper": [40.0],
             "g": "a"},
            index=[today],
        ),
    ])

    status = get_traffic_light_status(frame, "y", facet_col="g")

    assert status["a"]["value_range"] == (25.0, 40.0)


def test_observed_value_has_no_band():
    """A measurement is not given a range."""
    today = pd.Timestamp.today().normalize()
    frame = pd.DataFrame(
        {"y": np.linspace(1, 30, 30), "g": "a"},
        index=pd.date_range(end=today, periods=30, freq="W-FRI"),
    )

    assert get_traffic_light_status(frame, "y", facet_col="g")["a"]["value_range"] is None


def test_plot_forecast_draws_the_band_under_the_forecast_line():
    """Two invisible edge traces, the lower one filled up to the upper one."""
    import plotly.express as px

    from charts import band_opacity, plot_forecast, series_colors

    values = 1000 + 800 * np.sin(np.arange(200) * 2 * np.pi / 52)
    forecasted = add_forecasts(seasonal_frame(values), ["y"], facet_col="g")
    chart = px.line(forecasted, y="y", color="g", color_discrete_sequence=series_colors)
    figure = plot_forecast(chart, forecasted, "g")

    names = [trace.name for trace in figure.data]
    fills = [trace.fill for trace in figure.data]
    assert "a Vorhersage" in names
    assert fills.count("tonexty") == 1
    assert names.index("a Vorhersage") > fills.index("tonexty")
    # the band is its series' colour, translucent: an opaque band would hide the
    # forecast line and everything else behind it
    band = figure.data[fills.index("tonexty")]
    assert figure.data[names.index("a")].line.color == "#0068c9"
    assert band.fillcolor == f"rgba(0, 104, 201, {band_opacity})"
    assert band.opacity is None

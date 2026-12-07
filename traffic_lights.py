"""
The traffic lights: where a series' current value stands within its own history.
"""

import logging
import re
from typing import List, Optional

import pandas as pd
import streamlit as st

logger = logging.getLogger(__name__)

# traffic light thresholds within a series' own history, the same P20 and P80 the
# charts draw as reference lines
green_quantile = 0.2
red_quantile = 0.8
# the age group that stands for the whole population in the RKI data sets, and
# what it is called on the page
all_ages = "00+"
all_ages_label = "Alle"


def series_sort_key(name) -> tuple:
    """
    Order series names for display: all ages first, age groups by age rather than
    alphabetically ('5-14' before '15-34'), anything else by name.
    """
    text = str(name)
    if text == all_ages_label:
        return (-1, text)
    leading_number = re.match(r"\d+", text)
    return (int(leading_number.group()) if leading_number else 10**6, text)


def _traffic_light_for_series(
    series_data: pd.DataFrame, y_column: str, label: str
) -> Optional[dict]:
    """
    Traffic light for one series, or None when it has no values at all.

    The value judged is the one dated closest to today. Measurements are published
    with a delay, so that is usually a forecast, which the result says.
    """
    observed = series_data[y_column]
    values = observed.dropna()
    if len(values) == 0:
        return None

    forecast_col = y_column + "_forecast"
    combined = observed
    if forecast_col in series_data.columns:
        combined = observed.combine_first(series_data[forecast_col])

    available = combined.notna()
    all_data_clean = combined[available]
    # positionally aligned with all_data_clean: True where the value that
    # survived came from the forecast rather than from an observation
    from_forecast = observed[available].isna()

    today = pd.Timestamp.today().normalize()
    closest_idx = abs(all_data_clean.index - today).argmin()
    current_date = all_data_clean.index[closest_idx]
    current_value = all_data_clean.iloc[closest_idx]

    # Trend against the week before, with a 5 % threshold to keep noise out
    one_week_ago = current_date - pd.Timedelta(days=7)
    week_ago_value = all_data_clean.iloc[
        abs(all_data_clean.index - one_week_ago).argmin()
    ]
    percent_change = (
        (current_value - week_ago_value) / week_ago_value * 100
        if week_ago_value != 0
        else 0
    )
    if percent_change > 5:
        trend = "↑"
    elif percent_change < -5:
        trend = "↓"
    else:
        trend = "→"

    # Percentile rank within the observed history, as "top X%" or "bottom X%"
    percentile_rank = (values < current_value).sum() / len(values) * 100
    if percentile_rank >= 50:
        rank_description = f"top {100 - percentile_rank:.1f}%"
    else:
        rank_description = f"bottom {percentile_rank:.1f}%"

    logger.info(
        "Traffic light for %s: value=%.4f, date=%s, rank=%s",
        label,
        current_value,
        current_date,
        rank_description,
    )

    # the same P20 and P80 the charts draw as reference lines
    if current_value >= values.quantile(red_quantile):
        color = "🔴"  # top quintile of the history
    elif current_value < values.quantile(green_quantile):
        color = "🟢"  # bottom quintile of the history
    else:
        color = "🟡"

    # the band around the value, where the value is a forecast that has one
    is_forecast = bool(from_forecast.iloc[closest_idx])
    value_range = None
    lower_col, upper_col = forecast_col + "_lower", forecast_col + "_upper"
    if is_forecast and lower_col in series_data.columns:
        at_date = series_data[
            (series_data.index == current_date) & series_data[lower_col].notna()
        ]
        if len(at_date) > 0:
            value_range = (
                float(at_date[lower_col].iloc[0]),
                float(at_date[upper_col].iloc[0]),
            )

    return {
        "color": color,
        "value": current_value,
        "value_range": value_range,
        "date": current_date,
        "rank": rank_description,
        "trend": trend,
        "is_forecast": is_forecast,
        "last_observed": values.index.max(),
    }


def get_traffic_light_status(
    dataframe: pd.DataFrame, y_column: str, facet_col: str = None
) -> dict:
    """
    Calculate the traffic light status for today's values: red in the top quintile
    of the series' own history, green in the bottom quintile, yellow in between.
    Uses forecast data if today's date falls in the forecast period.

    Args:
        dataframe: Data containing the values
        y_column: Column name with the values to analyze
        facet_col: Column name to group by (e.g., 'typ', 'Erkrankung', 'Altersgruppe')

    Returns:
        Dictionary mapping series names (or 'overall' without facet_col) to a dict
        with color, value, date, rank, trend and is_forecast
    """
    if facet_col and facet_col in dataframe.columns:
        groups = [
            (name, dataframe[dataframe[facet_col] == name])
            for name in dataframe[facet_col].unique()
        ]
    else:
        groups = [("overall", dataframe)]

    status = {}
    for name, series_data in groups:
        info = _traffic_light_for_series(series_data, y_column, str(name))
        if info is not None:
            status[name] = info
    return status


def series_without_forecast(
    dataframe: pd.DataFrame, y_column: str, facet_col: str
) -> List[str]:
    """
    Names of the series that ended up without a forecast, e.g. because their
    history is shorter than the two seasonal cycles the model needs.
    """
    if facet_col not in dataframe.columns:
        return []
    forecast_col = y_column + "_forecast"
    if forecast_col not in dataframe.columns:
        return sorted(str(name) for name in dataframe[facet_col].dropna().unique())
    return sorted(
        str(name)
        for name, group in dataframe.groupby(facet_col)
        if not group[forecast_col].notna().any()
    )


def render_traffic_lights(
    status: dict,
    subheader: Optional[str] = None,
    without_forecast: Optional[List[str]] = None,
) -> None:
    """
    Render the traffic light metrics belonging to one chart.

    Args:
        status: Mapping of series name to the info dict from get_traffic_light_status
        subheader: Optional heading naming the chart the metrics belong to
        without_forecast: Series that have no forecast, named in a notice
    """
    st.markdown("**Aktuelle Lage**")
    if subheader:
        st.subheader(subheader)
    if without_forecast:
        st.info(
            "Zu wenige Daten für eine Prognose: " + ", ".join(without_forecast)
        )
    if not status:
        # st.columns() rejects a column count of zero, which is what an empty
        # selection (e.g. no age group picked) would produce
        st.info("Keine Daten für die aktuelle Auswahl.")
        return
    # Measurements are published with a delay, so most of the time the value for
    # today is a forecast. Say so once and prominently, not only in the small
    # print under each light.
    last_measured = [
        info["last_observed"]
        for info in status.values()
        if info.get("is_forecast") and info.get("last_observed") is not None
    ]
    if last_measured:
        st.caption(
            f"⚠️ Geschätzt: Die letzte Messung ist vom "
            f"**{max(last_measured).strftime('%Y-%m-%d')}**, neuere Werte werden erst "
            f"mit Verzögerung veröffentlicht. Die Werte für heute sind eine Prognose."
        )
    today = pd.Timestamp.today().normalize()
    cols = st.columns(len(status))
    for idx, (series_name, info) in enumerate(
        sorted(status.items(), key=lambda item: series_sort_key(item[0]))
    ):
        with cols[idx]:
            st.metric(label=series_name, value=f"{info['color']} {info['trend']}")
            value_caption = f"Wert: {info['value']:.2f}"
            if info.get("value_range"):
                low, high = info["value_range"]
                value_caption += f" ({low:.2f} – {high:.2f})"
            st.caption(value_caption)
            # say where the number comes from: otherwise one row of "Aktuelle Lage"
            # silently mixes next week's forecast with an observation from two
            # months ago
            date_caption = f"Datum: {info['date'].strftime('%Y-%m-%d')}"
            age_days = (today - pd.Timestamp(info["date"])).days
            if info.get("is_forecast"):
                date_caption += " (Prognose)"
            elif age_days > 14:
                date_caption += f" (vor {age_days} Tagen)"
            st.caption(date_caption)
            st.caption(f"Rang: {info['rank']}")

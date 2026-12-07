"""
The three tabs of the page. Each is a function of the visitor's location, and
app.py runs only the one that is open.
"""

import logging
from collections.abc import Hashable, Sequence
from typing import Any, Dict

import pandas as pd
import plotly.express as px
import streamlit as st
from streamlit import runtime

from charts import add_quintile_bands, plot_forecast, series_colors
from datasets import (
    abwasser_file,
    are_file,
    find_closest_klaerwerk,
    file_version,
    grippeweb_file,
    load_abwasser,
    load_are,
    load_grippeweb,
    percentage_infected_term,
)
from forecast import add_forecasts
from location_manager import find_province_index
from traffic_lights import (
    all_ages,
    all_ages_label,
    get_traffic_light_status,
    render_traffic_lights,
    series_sort_key,
    series_without_forecast,
)

logger = logging.getLogger(__name__)

# what the page calls the RKI's ILI and ARE
are_term = "Influenza, COVID-19 und RSV-Infektionen"
ili_term = "Fieber mit Husten oder Halsschmerzen"

# The keys of the selection widgets. A tab that is not open is not run, and
# Streamlit forgets the state of a widget it did not see in a run, so app.py
# carries these over by hand (keep_selections).
widget_keys = (
    "region",
    "grippeweb_altersgruppen",
    "abwasser_bundesland",
    "abwasser_standort",
    "bundesland_are",
    "are_altersgruppen",
)


def keep_selections() -> None:
    """Carry the visitor's selections over a run in which their tab is closed."""
    for key in widget_keys:
        if key in st.session_state:
            st.session_state[key] = st.session_state[key]


def shown(key: str, widget_value):
    """
    What a selection widget shows. In a browser session that is what the widget
    returns. Without one (python -c "import app", the CI's render check) a
    widget ignores its state and returns its first option, so the state itself
    is taken and the check sees the page's real defaults.
    """
    return widget_value if runtime.exists() else st.session_state[key]


def select_initially(key: str, options: Sequence, default, located=None, context: Hashable = None) -> None:
    """
    Set what a selection widget shows before the visitor has chosen anything.

    The value goes into the widget's state rather than its index: a changed
    index alone leaves a keyed selector showing its old entry above the charts
    of the new one. 'located' is the entry that follows from the visitor's
    location. It is applied once per location and context (for a Klärwerk, the
    Bundesland it is searched in); after that the visitor's own choice stands.
    """
    if located in options:
        marker = (located, context)
        if st.session_state.get(key + "_located") != marker:
            st.session_state[key + "_located"] = marker
            st.session_state[key] = located
    if st.session_state.get(key) not in options:
        st.session_state[key] = default


def select_several_initially(key: str, options: Sequence, default: Sequence) -> None:
    """The same for a multiselect, whose entries all have to be on offer."""
    chosen = st.session_state.get(key)
    if chosen is None:
        st.session_state[key] = list(default)
    elif any(entry not in options for entry in chosen):
        st.session_state[key] = [entry for entry in chosen if entry in options]


def render_abwasser(location: Dict[str, Any]) -> None:
    """Viral load in the wastewater of one Klärwerk."""
    # Load the abwasser data
    with st.spinner("Lade Abwasserdaten..."):
        abwasser = load_abwasser(abwasser_file, file_version(abwasser_file))
        distinct_province_short = sorted(abwasser["bundesland"].dropna().unique())
    select_initially(
        "abwasser_bundesland",
        distinct_province_short,
        distinct_province_short[0],
        located=location["province_short"],
    )
    selected_bundesland = st.selectbox(
        "Bundesland", distinct_province_short, key="abwasser_bundesland"
    )
    selected_bundesland = shown("abwasser_bundesland", selected_bundesland)
    distinct_standorte = sorted(
        abwasser[abwasser["bundesland"] == selected_bundesland]["standort"]
        .dropna()
        .unique()
    )

    closest_klaerwerk = None
    if location["latitude"] is not None and location["longitude"] is not None:
        with st.spinner("Suche nächstes Klärwerk..."):
            # the closest plant within the selected Bundesland, so that choosing
            # another Bundesland still preselects the plant nearest to the visitor
            closest_klaerwerk = find_closest_klaerwerk(
                abwasser[abwasser["bundesland"] == selected_bundesland], location
            )
    select_initially(
        "abwasser_standort",
        distinct_standorte,
        distinct_standorte[0],
        located=closest_klaerwerk,
        context=selected_bundesland,
    )
    standort = st.selectbox("Klärwerk", distinct_standorte, key="abwasser_standort")
    standort = shown("abwasser_standort", standort)

    with st.spinner("Erstelle Visualisierung..."):
        abwasser = abwasser[abwasser["standort"] == standort]
        # Set datum as index and ensure it's DatetimeIndex
        abwasser.set_index("datum", inplace=True)
        if not isinstance(abwasser.index, pd.DatetimeIndex):
            abwasser.index = pd.to_datetime(abwasser.index)

        # Store last updated date before adding forecasts
        last_updated = pd.to_datetime(abwasser.index.max()).date()
        # AMELAG data: weekly data points with 7-day publication delay
        # Data is usually expected at 15:00 GMT+1
        # Next data point (7 days) + publication delay (7 days) = 14 days total
        next_update_expected = pd.to_datetime(last_updated) + pd.Timedelta(days=14)
        next_update_time = "ca. 15:00 Uhr"

        # Log data availability per virus type
        logger.info(
            "Checking data availability for %d virus types",
            len(abwasser["typ"].unique()),
        )
        for typ in abwasser["typ"].unique():
            data_points = len(
                abwasser[abwasser["typ"] == typ].dropna(subset=["vorhersage"])
            )
            logger.info("Virus type '%s' has %d data points", typ, data_points)

        # Always try to add forecasts - the function skips what has too little data
        logger.info("Starting forecast generation for abwasser data")
        abwasser = add_forecasts(
            abwasser,
            ["vorhersage"],
            facet_col="typ",
            periods=52,
            # Four weeks bridge the publication delay with room to spare. Beyond
            # that the wastewater forecast was worse than assuming no change:
            # 2.4 times the error for SARS-CoV-2 at twelve weeks in a backtest
            # over all active sites.
            prediction_horizon=4,
        )

        # Check if any forecasts were generated
        has_forecasts = (
            "vorhersage_forecast" in abwasser.columns
            and abwasser["vorhersage_forecast"].notna().any()
        )
        logger.info("Forecast generation complete. Has forecasts: %s", has_forecasts)
        if has_forecasts:
            logger.info("Columns after forecast: %s", list(abwasser.columns))
            logger.info(
                "Forecast data rows: %s",
                len(abwasser[abwasser["vorhersage_forecast"].notna()]),
            )
            # Log forecast counts per virus type
            for typ in abwasser["typ"].unique():
                forecast_count = len(
                    abwasser[
                        (abwasser["typ"] == typ)
                        & (abwasser["vorhersage_forecast"].notna())
                    ]
                )
                logger.info(
                    "Virus type '%s' has %d forecast points", typ, forecast_count
                )

        # start date is last update - 2 years
        start_date = last_updated - pd.DateOffset(years=1)

        # Use 'vorhersage' as y column (correct column name from data)
        fig_abwasser = px.line(
            abwasser,
            color_discrete_sequence=series_colors,
            y="vorhersage",
            color="typ",
            title=f"Geglättete Abwasserwerte {standort}",
            labels={
                "index": "",
                "datum": "",
                "vorhersage": "Viruslast (Genkopien/L, geglättet)",
                "typ": "Virus",
            },
            # SARS-CoV-2 loads are some 30 times those of influenza and RSV. On a
            # linear axis everything but SARS-CoV-2 is a flat line at the bottom.
            log_y=True,
        )

        if has_forecasts:
            fig_abwasser = plot_forecast(fig_abwasser, abwasser, "typ")
        else:
            # Add "today" marker even when there's no forecast
            today = pd.to_datetime("today")
            fig_abwasser.add_vline(
                x=today, line_width=1, line_dash="dash", line_color="red"
            )
            fig_abwasser.add_annotation(
                x=today,
                y=1,
                yref="paper",
                text="Heute",
                showarrow=False,
                xanchor="right",
                yanchor="top",
            )

        fig_abwasser = add_quintile_bands(
            fig_abwasser, abwasser, "vorhersage", facet_col="typ"
        )

        # Adjust x-axis range to include forecast if available
        if has_forecasts:
            # Safely get max date from index
            try:
                max_idx = abwasser.index.max()
                end_date = pd.to_datetime(max_idx).date() if max_idx else last_updated
            except Exception as e:
                logger.warning("Error getting max date from index: %s", e)
                end_date = last_updated
        else:
            end_date = last_updated
        fig_abwasser.update_xaxes(type="date", range=[start_date, end_date])

        # Get traffic light status
        traffic_lights = get_traffic_light_status(
            abwasser, "vorhersage", facet_col="typ"
        )

    # Display traffic lights
    render_traffic_lights(
        traffic_lights,
        without_forecast=series_without_forecast(abwasser, "vorhersage", "typ"),
    )

    st.plotly_chart(fig_abwasser, width="stretch")

    # Display update information
    days_since_update_abwasser = (pd.Timestamp.today().normalize() - pd.to_datetime(last_updated)).days
    st.caption(
        f"💡 Datenstand bis **{last_updated}** "
        f"(vor {days_since_update_abwasser} Tag{'en' if days_since_update_abwasser != 1 else ''}) · "
        f"Nächste Aktualisierung erwartet am **{next_update_expected.date()} {next_update_time}** · "
        f"Aktualisierungsrhythmus: wöchentlich"
    )


def render_grippeweb(location: Dict[str, Any]) -> None:
    """Self-reported illness by region and, nationwide, by age group."""
    # Load the grippeweb data
    with st.spinner("Lade GrippeWeb-Daten..."):
        grippeweb = load_grippeweb(grippeweb_file, file_version(grippeweb_file))

        regions = sorted(grippeweb["Region"].unique())

    # default to the nationwide view when the visitor's region is unknown, rather
    # than to whichever region happens to sit at a hardcoded index
    select_initially(
        "region",
        regions,
        "Bundesweit" if "Bundesweit" in regions else regions[0],
        located=location["region"],
    )
    region = st.selectbox(
        "Region",
        regions,
        key="region",
        help="Wählen Sie Ihre Region aus, um regionale Infektionsdaten zu sehen",
    )
    region = shown("region", region)

    # By focus area
    with st.spinner("Berechne Prognosen für regionale Daten..."):
        # 'Bundesweit' is also broken down by age group, eight rows per illness
        # and week. Without the age filter those were drawn as one line and the
        # traffic light showed whichever age group came last in the file.
        grippeweb_region = grippeweb[
            (grippeweb["Region"] == region) & (grippeweb["Altersgruppe"] == all_ages)
        ].copy()
        grippeweb_region["Erkrankung"] = grippeweb_region["Erkrankung"].replace(
            {"ILI": ili_term, "ARE": are_term}
        )
        last_updated = pd.to_datetime(grippeweb_region.index.max())
        start_date = last_updated - pd.DateOffset(years=2)
        # GrippeWeb data: week ends on Sunday, published ~4 days later (Thursday)
        # Data is usually expected at 10:00 GMT+1
        # Next week + 4 days publication delay = 11 days total
        next_update_expected = last_updated + pd.Timedelta(days=11)
        next_update_time = "ca. 10:00 Uhr"

        grippeweb_region = add_forecasts(
            grippeweb_region, [percentage_infected_term], facet_col="Erkrankung"
        )
        end_date = pd.to_datetime(grippeweb_region.index.max())
        are_ili_by_region = px.line(
            grippeweb_region,
            color_discrete_sequence=series_colors,
            y=percentage_infected_term,
            color="Erkrankung",
            title=f"Region {region}",
            labels={"index": ""},
        )
        are_ili_by_region = plot_forecast(
            are_ili_by_region, grippeweb_region, "Erkrankung"
        )
        are_ili_by_region = add_quintile_bands(
            are_ili_by_region,
            grippeweb_region,
            percentage_infected_term,
            facet_col="Erkrankung",
        )
        are_ili_by_region.update_xaxes(type="date", range=[start_date, end_date])

        # Get traffic light status
        traffic_lights_region = get_traffic_light_status(
            grippeweb_region, percentage_infected_term, facet_col="Erkrankung"
        )

    # Age groups only exist for bundesweite data
    bundesweit = grippeweb[grippeweb["Region"] == "Bundesweit"]

    age_groups = ["0-4", "5-14", "15-34", "35-59", "60+"]
    select_several_initially("grippeweb_altersgruppen", age_groups, ["0-4", "5-14"])
    altersgruppen = st.multiselect(
        "Altersgruppen",
        age_groups,
        key="grippeweb_altersgruppen",
        help="Wählen Sie Altersgruppen aus, um die Infektionsraten für verschiedene Altersgruppen zu vergleichen",
    )
    altersgruppen = shown("grippeweb_altersgruppen", altersgruppen)
    bundesweit = bundesweit[bundesweit["Altersgruppe"].isin(altersgruppen)]

    with st.spinner("Berechne Prognosen für Altersgruppen..."):
        # Akute respiratorische Erkrankungen (ARE)
        bundesweit_are = bundesweit[bundesweit["Erkrankung"] == "ARE"]
        bundesweit_are = add_forecasts(
            bundesweit_are, [percentage_infected_term], facet_col="Altersgruppe"
        )
        are_by_age_groups = px.line(
            bundesweit_are,
            color_discrete_sequence=series_colors,
            y=percentage_infected_term,
            color="Altersgruppe",
            title=f"{are_term} nach Altersgruppen",
            labels={"index": ""},
        )
        are_by_age_groups = plot_forecast(
            are_by_age_groups, bundesweit_are, "Altersgruppe"
        )
        are_by_age_groups = add_quintile_bands(
            are_by_age_groups,
            bundesweit_are,
            percentage_infected_term,
            facet_col="Altersgruppe",
        )
        are_by_age_groups.update_xaxes(type="date", range=[start_date, end_date])

        # Get traffic light status
        traffic_lights_are = get_traffic_light_status(
            bundesweit_are, percentage_infected_term, facet_col="Altersgruppe"
        )

        # Grippeähnliche Erkrankungen (ILI)
        bundesweit_ili = bundesweit[bundesweit["Erkrankung"] == "ILI"]
        bundesweit_ili = add_forecasts(
            bundesweit_ili, [percentage_infected_term], facet_col="Altersgruppe"
        )
        ili_by_age_groups = px.line(
            bundesweit_ili,
            color_discrete_sequence=series_colors,
            y=percentage_infected_term,
            color="Altersgruppe",
            title=f"{ili_term} nach Altersgruppen",
            labels={"index": ""},
        )
        ili_by_age_groups = plot_forecast(
            ili_by_age_groups, bundesweit_ili, "Altersgruppe"
        )
        ili_by_age_groups = add_quintile_bands(
            ili_by_age_groups,
            bundesweit_ili,
            percentage_infected_term,
            facet_col="Altersgruppe",
        )
        ili_by_age_groups.update_xaxes(type="date", range=[start_date, end_date])

        # Get traffic light status
        traffic_lights_ili = get_traffic_light_status(
            bundesweit_ili, percentage_infected_term, facet_col="Altersgruppe"
        )

    # Display regional traffic lights
    render_traffic_lights(
        traffic_lights_region,
        f"Region {region}",
        without_forecast=series_without_forecast(
            grippeweb_region, percentage_infected_term, "Erkrankung"
        ),
    )

    st.plotly_chart(are_ili_by_region, width="stretch")

    # Display ARE age group traffic lights
    render_traffic_lights(
        traffic_lights_are,
        f"{are_term} nach Altersgruppen",
        without_forecast=series_without_forecast(
            bundesweit_are, percentage_infected_term, "Altersgruppe"
        ),
    )

    st.plotly_chart(are_by_age_groups, width="stretch")

    # Display ILI age group traffic lights
    render_traffic_lights(
        traffic_lights_ili,
        f"{ili_term} nach Altersgruppen",
        without_forecast=series_without_forecast(
            bundesweit_ili, percentage_infected_term, "Altersgruppe"
        ),
    )

    st.plotly_chart(ili_by_age_groups, width="stretch")

    # Display update information
    days_since_update_grippeweb = (pd.Timestamp.today().normalize() - last_updated).days
    st.caption(
        f"💡 Datenstand bis **{last_updated.date()}** "
        f"(vor {days_since_update_grippeweb} Tag{'en' if days_since_update_grippeweb != 1 else ''}) · "
        f"Nächste Aktualisierung erwartet am **{next_update_expected.date()} {next_update_time}** · "
        f"Aktualisierungsrhythmus: wöchentlich (donnerstags)"
    )


def render_are(location: Dict[str, Any]) -> None:
    """Doctor's visits for acute respiratory illness by Bundesland and age group."""
    # Load the ARE-Konsultationsinzidenz data
    with st.spinner("Lade ARE-Konsultationsinzidenz-Daten..."):
        are_data = load_are(are_file, file_version(are_file))

        bundeslaender = sorted(are_data["Bundesland"].unique())

    # Set default Bundesland: the visitor's own if we know it, else the nationwide
    # view. find_province_index matches through the Bundesland short code, so an
    # English province name from reverse_geocoder still finds the German name used
    # in this data set, and it returns None instead of 0 when nothing matches - so
    # a genuine match on the first entry is no longer mistaken for a failed lookup.
    bundesland_index = find_province_index(
        bundeslaender, location.get("province")
    )
    select_initially(
        "bundesland_are",
        bundeslaender,
        "Bundesweit" if "Bundesweit" in bundeslaender else bundeslaender[0],
        located=None if bundesland_index is None else bundeslaender[bundesland_index],
    )
    selected_bundesland_are = st.selectbox(
        "Bundesland",
        bundeslaender,
        key="bundesland_are",
        help="Wählen Sie ein Bundesland aus, um ARE-Konsultationsinzidenzen zu sehen",
    )
    selected_bundesland_are = shown("bundesland_are", selected_bundesland_are)

    # Filter by selected Bundesland
    bundesland_data = are_data[are_data["Bundesland"] == selected_bundesland_are].copy()

    # Get last updated date
    last_updated_are = pd.to_datetime(bundesland_data.index.max())
    start_date_are = last_updated_are - pd.DateOffset(years=2)
    # ARE data: weekly data, publication delay similar to GrippeWeb
    next_update_expected_are = last_updated_are + pd.Timedelta(days=11)
    next_update_time_are = "ca. 10:00 Uhr"

    # Age group selection
    # '00+' is the RKI's code for all ages. Sorted as text it sat between '0-4'
    # and '15-34', and the first two entries of that order were the default.
    bundesland_data["Altersgruppe"] = bundesland_data["Altersgruppe"].replace(
        {all_ages: all_ages_label}
    )
    available_age_groups = sorted(
        bundesland_data["Altersgruppe"].unique(), key=series_sort_key
    )
    select_several_initially(
        "are_altersgruppen",
        available_age_groups,
        (
            [all_ages_label]
            if all_ages_label in available_age_groups
            else available_age_groups[:1]
        ),
    )
    selected_age_groups = st.multiselect(
        "Altersgruppen",
        available_age_groups,
        key="are_altersgruppen",
        help="Wählen Sie Altersgruppen aus, um die ARE-Konsultationsinzidenzen für verschiedene Altersgruppen zu vergleichen",
    )
    selected_age_groups = shown("are_altersgruppen", selected_age_groups)

    if selected_age_groups:
        bundesland_data = bundesland_data[bundesland_data["Altersgruppe"].isin(selected_age_groups)]

        with st.spinner("Berechne Prognosen für ARE-Konsultationsinzidenz..."):
            # Add forecasts for the ARE consultation incidence
            bundesland_data = add_forecasts(
                bundesland_data, ["ARE_Konsultationsinzidenz"], facet_col="Altersgruppe"
            )
            end_date_are = pd.to_datetime(bundesland_data.index.max())

            # Create the line plot
            are_consultation_fig = px.line(
                bundesland_data,
                color_discrete_sequence=series_colors,
                y="ARE_Konsultationsinzidenz",
                color="Altersgruppe",
                title=f"ARE-Konsultationsinzidenz nach Altersgruppen - {selected_bundesland_are}",
                labels={"index": "", "ARE_Konsultationsinzidenz": "Konsultationsinzidenz (pro 100.000)"},
            )
            are_consultation_fig = plot_forecast(
                are_consultation_fig, bundesland_data, "Altersgruppe"
            )
            are_consultation_fig = add_quintile_bands(
                are_consultation_fig,
                bundesland_data,
                "ARE_Konsultationsinzidenz",
                facet_col="Altersgruppe",
            )
            are_consultation_fig.update_xaxes(type="date", range=[start_date_are, end_date_are])

            # Get traffic light status
            traffic_lights_are_consultation = get_traffic_light_status(
                bundesland_data, "ARE_Konsultationsinzidenz", facet_col="Altersgruppe"
            )

        # Display traffic lights
        render_traffic_lights(
            traffic_lights_are_consultation,
            f"ARE-Konsultationsinzidenz - {selected_bundesland_are}",
            without_forecast=series_without_forecast(
                bundesland_data, "ARE_Konsultationsinzidenz", "Altersgruppe"
            ),
        )

        st.plotly_chart(are_consultation_fig, width="stretch")

        # Display update information
        days_since_update_are = (pd.Timestamp.today().normalize() - last_updated_are).days
        st.caption(
            f"💡 Datenstand bis **{last_updated_are.date()}** "
            f"(vor {days_since_update_are} Tag{'en' if days_since_update_are != 1 else ''}) · "
            f"Nächste Aktualisierung erwartet am **{next_update_expected_are.date()} {next_update_time_are}** · "
            f"Aktualisierungsrhythmus: wöchentlich"
        )
    else:
        st.warning("Bitte wählen Sie mindestens eine Altersgruppe aus.")

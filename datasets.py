"""
The RKI data sets: reading them, and finding the Klärwerk nearest to a visitor.
"""

import logging
import os
from typing import Optional, Tuple

import pandas as pd
import streamlit as st
from geopy.distance import geodesic

from geocode import Geocoder, geocode_klaerwerk

logger = logging.getLogger(__name__)

# a wastewater series without a value for this long is treated as discontinued
max_series_age_days = 56
abwasser_file = "data/Abwassersurveillance_AMELAG/amelag_einzelstandorte.tsv"
grippeweb_file = (
    "data/GrippeWeb_Daten_des_Wochenberichts/GrippeWeb_Daten_des_Wochenberichts.tsv"
)
are_file = "data/ARE-Konsultationsinzidenz/ARE-Konsultationsinzidenz.tsv"
# the column load_grippeweb derives from the incidence, named as the axis shows it
percentage_infected_term = "Erkrankte Bevölkerung in %"


def drop_discontinued_series(
    df: pd.DataFrame, value_column: str = "vorhersage"
) -> pd.DataFrame:
    """
    Remove the wastewater series that are no longer measured.

    More than half of the Klärwerke in AMELAG stopped reporting, most of them at
    the end of 2024, and some of the active ones dropped a virus. Offering those
    presented a two year old value as the current situation. A series counts as
    discontinued when its last value is more than max_series_age_days older than
    the newest value in the data set - measured against the data rather than
    against today, so that a stale local copy does not empty the whole tab.
    """
    measured = df.dropna(subset=[value_column])
    if measured.empty:
        return df
    cutoff = measured["datum"].max() - pd.Timedelta(days=max_series_age_days)
    last_measured = measured.groupby(["standort", "typ"])["datum"].max()
    active = last_measured[last_measured >= cutoff].index
    keep = pd.MultiIndex.from_frame(df[["standort", "typ"]]).isin(active)
    logger.info(
        "Keeping %d of %d wastewater series, the rest is discontinued",
        len(active),
        len(last_measured),
    )
    return df[keep]


@st.cache_resource(show_spinner=False)
def get_geocoder() -> Geocoder:
    """The geonames table takes about a second to load, so load it once."""
    return Geocoder()


@st.cache_data(show_spinner=False, max_entries=2000)
def locate_klaerwerk(
    standort: str, bundesland: Optional[str]
) -> Tuple[Optional[float], Optional[float]]:
    """Coordinates of one Klärwerk, cached across reruns and sessions."""
    return geocode_klaerwerk(get_geocoder(), standort, bundesland)


def find_closest_klaerwerk(df: pd.DataFrame, user_location: dict) -> Optional[str]:
    """
    Finds the closest wastewater treatment plant (Klärwerk) to the given coordinates.

    Returns None when not a single Standort could be geocoded, so that the caller
    falls back to its own default instead of pointing at an arbitrary plant.
    """
    # the position itself is personal data and stays out of the log
    logger.info("Finding closest Klärwerk to the visitor's location")
    columns = ["standort"] + (["bundesland"] if "bundesland" in df.columns else [])
    distinct_standorte = (
        df[columns]
        .dropna(subset=["standort"])
        .drop_duplicates("standort")
        .sort_values("standort")
        .reset_index(drop=True)
    )
    if "bundesland" not in distinct_standorte.columns:
        distinct_standorte["bundesland"] = None
    # add coordinates for each standort
    coordinates = [
        locate_klaerwerk(standort, bundesland if isinstance(bundesland, str) else None)
        for standort, bundesland in zip(
            distinct_standorte["standort"], distinct_standorte["bundesland"]
        )
    ]
    distinct_standorte["latitude"] = [c[0] for c in coordinates]
    distinct_standorte["longitude"] = [c[1] for c in coordinates]

    # drop what could not be geocoded rather than placing it at (0, 0), where it
    # would silently compete for 'closest' with the plants we do have a position for
    located = distinct_standorte.dropna(subset=["latitude", "longitude"])
    unresolved = len(distinct_standorte) - len(located)
    if unresolved:
        logger.warning(
            "Could not geocode %d of %d Standorte",
            unresolved,
            len(distinct_standorte),
        )
    if located.empty:
        logger.error("No Standort could be geocoded, cannot find closest Klärwerk")
        return None

    # geodesic distance instead of euclidean degrees: at German latitudes a degree
    # of longitude covers only ~0.63 of a degree of latitude, so treating the two
    # alike overstates east-west distances by roughly 60 % and can pick the wrong plant
    user_coordinates = (user_location["latitude"], user_location["longitude"])
    distances = located.apply(
        lambda row: geodesic(user_coordinates, (row["latitude"], row["longitude"])).km,
        axis=1,
    )
    closest_klaerwerk = located.loc[distances.idxmin()]
    logger.info(
        "Closest Klärwerk is %s at %.1f km",
        closest_klaerwerk["standort"],
        distances.min(),
    )
    return str(closest_klaerwerk["standort"])


def file_version(path: str) -> float:
    """Modification time of a data file, which changes when update.sh refreshes it."""
    return os.path.getmtime(path)


def with_week_dates(df: pd.DataFrame) -> pd.DataFrame:
    """Index a data set by the Sunday that ends each of its ISO calendar weeks."""
    split_data = df["Kalenderwoche"].str.split("-W", expand=True)
    df = df.assign(Jahr=split_data[0], Woche=split_data[1])
    date_str = df["Jahr"].astype(str) + df["Woche"].astype(str) + "-7"
    df = df.assign(Datum=pd.to_datetime(date_str, format="%G%V-%u"))
    return df.set_index("Datum")


# The three loaders are cached on the file's modification time: Streamlit reruns
# the whole script on every interaction, and reading the wastewater file alone
# takes over a second. The hourly refresh changes the modification time, so a new
# file is picked up on the next rerun; max_entries drops the superseded copy.
@st.cache_data(max_entries=2, show_spinner=False)
def load_abwasser(path: str, version: float) -> pd.DataFrame:  # pylint: disable=unused-argument
    """The wastewater data set, reduced to the series that are still measured."""
    logger.info("Loading Abwasser data")
    abwasser_raw = pd.read_csv(path, sep="\t", parse_dates=["datum"])
    # the smoothed value was called loess_vorhersage in older data sets
    abwasser_raw = abwasser_raw.rename(columns={"loess_vorhersage": "vorhersage"})
    # The totals 'Influenza A+B' and 'RSV A+B' repeat what their two parts
    # already show. 'RSV A/B' stays: it is an assay of its own.
    abwasser_raw = abwasser_raw[~abwasser_raw["typ"].str.endswith("A+B")]
    return drop_discontinued_series(abwasser_raw)


@st.cache_data(max_entries=2, show_spinner=False)
def load_grippeweb(path: str, version: float) -> pd.DataFrame:  # pylint: disable=unused-argument
    """The GrippeWeb data set, indexed by week, with the share of people ill."""
    logger.info("Loading GrippeWeb data")
    grippeweb_raw = with_week_dates(pd.read_csv(path, sep="\t"))
    return grippeweb_raw.assign(
        **{percentage_infected_term: (grippeweb_raw["Inzidenz"] / 100000) * 100}
    )


@st.cache_data(max_entries=2, show_spinner=False)
def load_are(path: str, version: float) -> pd.DataFrame:  # pylint: disable=unused-argument
    """The ARE consultation incidence data set, indexed by week."""
    logger.info("Loading ARE-Konsultationsinzidenz data")
    return with_week_dates(pd.read_csv(path, sep="\t"))

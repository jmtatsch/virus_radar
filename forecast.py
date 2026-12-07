"""
The forecast: every series is put on a weekly grid and continued by the model
that would have forecast its own recent past best, with a band around it.
"""

import logging
import warnings
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import streamlit as st
from statsmodels.tsa.api import ExponentialSmoothing

logger = logging.getLogger(__name__)

# a series that would have to be interpolated more than this is not worth fitting
max_interpolated_fraction = 0.25
# below this many weeks of history there is nothing to forecast from
min_weeks_for_forecast = 12
# The forecast models, named the way the log reports them. Which one a series gets
# is decided by how each would have forecast that series' recent past: from
# selection_origins earlier points in time, selection_step weeks apart, each
# model forecasts selection_holdout weeks and is scored on them.
model_unchanged = "unverändert"
model_damped = "gedämpfter Trend"
model_seasonal = "saisonal"
selection_origins = 4
selection_step = 6
selection_holdout = 4
# The band drawn around a forecast is meant to hold the later measurement this
# often. Its width at each horizon is taken from how much the series itself has
# changed over that many weeks in the past.
interval_coverage = 0.8
# with fewer past changes than this at a horizon, the width is extrapolated
min_changes_for_interval = 8


def prepare_weekly_series(values: pd.Series, label: str) -> Optional[pd.Series]:
    """
    Put one series onto the gap-free weekly grid a model can be fitted to.

    The grid is anchored on the weekday of the last observation, so the last grid
    point is the last observation itself and the forecast continues from there.
    A fixed weekday would move it: GrippeWeb weeks end on a Sunday, and on a
    Friday grid their forecast began 12 days after the last value instead of 7.

    Returns None when the series is not suitable for a forecast, having logged why.

    Args:
        values: The observations, indexed by date
        label: Name of the series, for the log messages
    """
    observed = values.dropna().sort_index()
    if observed.empty:
        logger.warning("Skipping forecast for %s - no usable data", label)
        return None

    anchor = observed.index[-1].day_name()[:3].upper()
    # last() rather than mean() keeps the most recent value of each week. The
    # result spans exactly first to last observation: nothing is invented beyond
    # the data.
    weekly = observed.resample(f"W-{anchor}").last()

    if len(weekly) < min_weeks_for_forecast:
        logger.warning(
            "Skipping forecast for %s - %d weeks of data, need %d",
            label,
            len(weekly),
            min_weeks_for_forecast,
        )
        return None

    # Forward fill short gaps, interpolate across longer ones
    weekly = weekly.ffill(limit=12)
    interpolated = int(weekly.isna().sum())
    if interpolated / len(weekly) > max_interpolated_fraction:
        logger.warning(
            "Skipping forecast for %s - %d of %d weeks would have to be interpolated",
            label,
            interpolated,
            len(weekly),
        )
        return None
    if interpolated:
        logger.info("Interpolating %d gap week(s) for %s", interpolated, label)
        weekly = weekly.interpolate()

    return weekly


def _candidate_forecasts(
    log_values: np.ndarray, horizon: int, periods: int
) -> Dict[str, np.ndarray]:
    """
    Forecast a log scale series with every model its length allows.

    - model_unchanged: the last value, carried forward. Always available.
    - model_damped: exponential smoothing with a damped trend. Follows the
      current direction and levels off.
    - model_seasonal: the mean of the damped trend and a seasonal exponential
      smoothing, which needs two full cycles of history.
    """
    candidates = {model_unchanged: np.repeat(log_values[-1], horizon)}
    with warnings.catch_warnings():
        # statsmodels reports every imperfect optimisation; a model that fits
        # badly loses the comparison in _select_model instead
        warnings.simplefilter("ignore")
        try:
            damped = (
                ExponentialSmoothing(
                    log_values,
                    trend="add",
                    damped_trend=True,
                    initialization_method="estimated",
                )
                .fit()
                .forecast(horizon)
            )
            if np.isfinite(damped).all():
                candidates[model_damped] = np.asarray(damped)
        except Exception as e:  # pylint: disable=broad-exception-caught
            logger.debug("Damped trend model failed: %s", e)

        if model_damped in candidates and len(log_values) >= 2 * periods:
            try:
                seasonal = (
                    ExponentialSmoothing(
                        log_values,
                        seasonal_periods=periods,
                        trend=None,
                        seasonal="add",
                        initialization_method="estimated",
                    )
                    .fit()
                    .forecast(horizon)
                )
                if np.isfinite(seasonal).all():
                    candidates[model_seasonal] = (
                        np.asarray(seasonal) + candidates[model_damped]
                    ) / 2
            except Exception as e:  # pylint: disable=broad-exception-caught
                logger.debug("Seasonal model failed: %s", e)
    return candidates


def _select_model(log_values: np.ndarray, periods: int) -> str:
    """
    Pick the model that would have forecast this series' recent past best.

    Each candidate forecasts the next weeks from several earlier points in time
    and is scored against what was then observed. No single model suits every
    series: the seasonal one is the best for GrippeWeb but forecasts an Influenza
    B wave into every winter from the one season a Klärwerk has on record, where
    carrying the last value forward is far closer.
    """
    errors: Dict[str, List[float]] = {}
    for origin in range(selection_origins):
        cut = len(log_values) - selection_holdout - origin * selection_step
        if cut < min_weeks_for_forecast:
            break
        actual = log_values[cut : cut + selection_holdout]
        candidates = _candidate_forecasts(log_values[:cut], selection_holdout, periods)
        for name, forecast in candidates.items():
            errors.setdefault(name, []).append(float(np.abs(forecast - actual).mean()))

    scored_origins = len(errors.get(model_unchanged, []))
    if scored_origins == 0:
        return model_unchanged
    # only a model that could be fitted at every origin is comparable; on a tie
    # the simplest wins, which is the first one listed
    scores = {
        name: float(np.mean(errors[name]))
        for name in (model_unchanged, model_damped, model_seasonal)
        if len(errors.get(name, [])) == scored_origins
    }
    return min(scores, key=scores.get)


def _interval_half_widths(log_values: np.ndarray, horizon: int) -> np.ndarray:
    """
    Half width of the forecast band on the log scale, for 1..horizon weeks ahead.

    For each horizon this is the interval_coverage quantile of how far the series
    has moved over that many weeks in its own past - which is exactly the error
    the 'unverändert' model would have made. The other models are only chosen
    where they did better than that, so the band errs on the wide side. Taking it
    from the data instead of from a model's own error formula keeps it honest for
    a series the model fits badly.
    """
    one_step = np.abs(np.diff(log_values))
    base = float(np.quantile(one_step, interval_coverage)) if len(one_step) else 0.0
    widths = []
    for weeks_ahead in range(1, horizon + 1):
        changes = np.abs(log_values[weeks_ahead:] - log_values[:-weeks_ahead])
        if len(changes) >= min_changes_for_interval:
            widths.append(float(np.quantile(changes, interval_coverage)))
        else:
            # too little history at this horizon: grow like a random walk would
            widths.append(base * np.sqrt(weeks_ahead))
    # further ahead is never more certain
    return np.maximum.accumulate(np.asarray(widths))


@st.cache_data(ttl=6 * 3600, max_entries=4000, show_spinner=False)
def forecast_weekly(
    weekly: pd.Series, horizon: int, periods: int
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, str]:
    """
    Forecast a gap-free weekly series, returning the values, the lower and upper
    edge of the band around them and the model used.

    The models work on log(1 + value). Viral load, incidence and share of the
    population are all non-negative and move multiplicatively - a wave doubles
    and halves, it does not gain a fixed amount per week. On the raw scale an
    additive trend ran below zero for 63 % of the wastewater forecasts and was
    several times worse than assuming no change at all.

    Cached because selecting the model fits each candidate several times, and
    Streamlit reruns the whole script on every interaction.
    """
    log_values = np.log1p(weekly.clip(lower=0).to_numpy(dtype=float))
    model = _select_model(log_values, periods)
    candidates = _candidate_forecasts(log_values, horizon, periods)
    if model not in candidates:
        model = model_unchanged
    forecast = candidates[model]
    half_widths = _interval_half_widths(log_values, horizon)
    return (
        np.clip(np.expm1(forecast), 0, None),
        np.clip(np.expm1(forecast - half_widths), 0, None),
        np.clip(np.expm1(forecast + half_widths), 0, None),
        model,
    )


def add_forecasts(
    df: pd.DataFrame,
    columns_to_forecast: List[str],
    facet_col: str,
    prediction_horizon: int = 12,
    periods: int = 52,
) -> pd.DataFrame:
    """
    For each column in columns_to_forecast and each series in facet_col, forecast
    prediction_horizon weeks beyond the last observation and add them to the
    dataframe as a new column named '{original_column}_forecast', with the edges
    of the band around it in '{original_column}_forecast_lower' and '_upper'.

    Measurements are published with a delay, so the forecast is also what bridges
    the gap between the last measurement and today.
    """
    logger.info("Adding forecasts for columns: %s", columns_to_forecast)
    forecast_dfs = []

    for col in columns_to_forecast:
        for series_name in df[facet_col].dropna().unique():
            df_series = df[df[facet_col] == series_name]

            # Ensure index is DatetimeIndex for resampling
            if not isinstance(df_series.index, pd.DatetimeIndex):
                df_series = df_series.copy()
                df_series.index = pd.to_datetime(df_series.index)

            weekly = prepare_weekly_series(df_series[col], str(series_name))
            if weekly is None:
                continue

            try:
                forecast, lower, upper, model = forecast_weekly(
                    weekly, prediction_horizon, periods
                )
            except Exception as e:  # pylint: disable=broad-exception-caught
                logger.warning(
                    "Failed to create forecast for %s: %s", series_name, str(e)
                )
                continue

            # the first forecast point is one week after the last observation
            forecast_index = pd.date_range(
                start=weekly.index[-1],
                periods=prediction_horizon + 1,
                freq=pd.Timedelta(days=7),
            )[1:]
            forecast_df = pd.DataFrame(
                {
                    col + "_forecast": forecast,
                    col + "_forecast_lower": lower,
                    col + "_forecast_upper": upper,
                },
                index=forecast_index,
            )
            forecast_df.loc[:, facet_col] = series_name
            forecast_dfs.append(forecast_df)
            logger.info("Forecast for %s uses model '%s'", series_name, model)

    # Concatenate all forecast dataframes with the original dataframe
    if forecast_dfs:
        df = pd.concat([df] + forecast_dfs, join="outer")
        # Ensure index is properly sorted and typed as DatetimeIndex
        if not isinstance(df.index, pd.DatetimeIndex):
            df.index = pd.to_datetime(df.index)
        df = df.sort_index()
    return df

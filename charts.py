"""
What is drawn into the charts on top of the measurements: the forecast with its
band, and the P20 and P80 reference lines.
"""

import logging
import re
from typing import Optional

import pandas as pd
import plotly.graph_objects as go
from plotly.graph_objs import Figure

logger = logging.getLogger(__name__)

band_opacity = 0.25
# Colours of the series, set explicitly instead of left to Streamlit's theme. The
# theme hands Python placeholders such as '#000001' and only swaps them in the
# browser, which leaves no way to derive the translucent colour of the band.
series_colors = [
    "#0068c9",
    "#83c9ff",
    "#ff2b2b",
    "#ffabab",
    "#29b09d",
    "#7defa1",
    "#ff8700",
    "#ffd16a",
    "#6d3fc0",
    "#d5dae5",
]
band_fallback_color = "#a0a0a0"


def translucent(color: Optional[str], alpha: float) -> str:
    """A '#rrggbb' colour as rgba() with the given opacity."""
    if not color or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        color = band_fallback_color
    red, green, blue = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return f"rgba({red}, {green}, {blue}, {alpha})"


def plot_forecast(figure: Figure, dataframe: pd.DataFrame, facet: str) -> Figure:
    """
    Adds forecast traces to the provided Plotly figure.
    It looks for _forecast columns in the dataframe, groups the data by the given facet and adds the traces to the plot.
    Ensures forecast lines use the same color as their corresponding historical data,
    and shades the band the later measurement is expected to fall into.
    """
    logger.info("Plotting forecast for facet: %s", facet)
    logger.info("Available columns: %s", list(dataframe.columns))
    forecast_cols = [col for col in dataframe.columns if col.endswith("_forecast")]
    logger.info("Found forecast columns: %s", forecast_cols)
    if not forecast_cols:
        logger.warning("No forecast columns found in dataframe")
        return figure
    forecast_col = forecast_cols[0]

    # Get the colors from the existing traces
    color_map = {}
    for trace in figure.data:
        if trace.name in dataframe[facet].unique():
            # For area charts, get color from fillcolor or line.color
            if hasattr(trace, "fillcolor") and trace.fillcolor:
                color_map[trace.name] = trace.fillcolor
            elif hasattr(trace, "line") and hasattr(trace.line, "color"):
                color_map[trace.name] = trace.line.color

    for group in sorted(dataframe[facet].unique()):
        df_temp = dataframe[dataframe[facet] == group]
        # Filter to only forecast data (non-NaN)
        df_forecast = df_temp[df_temp[forecast_col].notna()]

        logger.info("Group %s: %d forecast points", group, len(df_forecast))

        if len(df_forecast) == 0:
            logger.warning("No forecast data for group: %s", group)
            continue

        # Get the original column name (remove _forecast suffix)
        original_col = forecast_col.replace("_forecast", "")

        # Find the last actual data point to connect the forecast line
        df_actual = df_temp[df_temp[original_col].notna()]
        if len(df_actual) > 0:
            last_actual_date = df_actual.index[-1]
            last_actual_value = df_actual[original_col].iloc[-1]

            # Prepend the last actual point to create visual continuity
            x_values = [last_actual_date] + list(df_forecast.index)
            y_values = [last_actual_value] + list(df_forecast[forecast_col])
        else:
            x_values = list(df_forecast.index)
            y_values = list(df_forecast[forecast_col])

        # Use the same color as the original trace
        color = color_map.get(group)
        forecast_name = f"{group} Vorhersage"

        # The band first, so the forecast line is drawn on top of it. It opens at
        # the last measurement, where nothing is uncertain, and belongs to the
        # forecast's legend entry so that hiding one hides the other.
        lower_col, upper_col = forecast_col + "_lower", forecast_col + "_upper"
        if lower_col in df_forecast.columns and upper_col in df_forecast.columns:
            band = df_forecast.dropna(subset=[lower_col, upper_col])
            if len(band) > 0:
                start = y_values[:1] if len(df_actual) > 0 else []
                band_x = x_values[: len(start)] + list(band.index)
                for edge_col, fill in ((upper_col, None), (lower_col, "tonexty")):
                    figure.add_trace(
                        go.Scatter(
                            x=band_x,
                            y=start + list(band[edge_col]),
                            mode="lines",
                            line=dict(width=0),
                            fill=fill,
                            # A trace's own opacity does not reach its fill, so
                            # the translucency has to be part of the colour.
                            fillcolor=translucent(color, band_opacity),
                            legendgroup=forecast_name,
                            showlegend=False,
                            hoverinfo="skip",
                        )
                    )

        logger.info("Adding forecast trace for %s with color %s", group, color)
        figure.add_trace(
            go.Scatter(
                x=x_values,
                y=y_values,
                mode="lines",
                line=dict(color=color, dash="dash", width=2),
                name=forecast_name,
                legendgroup=forecast_name,
                showlegend=True,
            )
        )
    # Add a vertical line for today
    today = pd.to_datetime("today")
    figure.add_vline(x=today, line_width=1, line_dash="dash", line_color="red")
    figure.add_annotation(
        x=today,
        y=1,
        yref="paper",
        text="Heute",
        showarrow=False,
        xanchor="right",
        yanchor="top",
    )
    return figure


def add_quintile_bands(
    fig: Figure,
    dataframe: pd.DataFrame,
    y_column: str,
    facet_col: str = None,
    show_regions: bool = True,
    show_lines: bool = True,
) -> Figure:
    """
    Add quintile visualization to plotly figure.
    Shades top quintile in red and bottom quintile in green.

    Args:
        fig: Plotly figure object
        dataframe: Data containing the values
        y_column: Column name with the values to analyze
        facet_col: Column name to group by (e.g., 'typ', 'Erkrankung', 'Altersgruppe')
        show_regions: Whether to show shaded regions
        show_lines: Whether to show reference lines
    """
    if facet_col and facet_col in dataframe.columns:
        # Calculate quintiles per series
        for series_name in dataframe[facet_col].unique():
            series_data = dataframe[dataframe[facet_col] == series_name]
            values = series_data[y_column].dropna()

            if len(values) == 0:
                continue

            quintiles = values.quantile([0.2, 0.8])

            # For multi-series, only show reference lines (not regions to avoid overlap)
            if show_lines:
                # Get color from existing traces if possible
                trace_color = None
                for trace in fig.data:
                    if hasattr(trace, "name") and trace.name == series_name:
                        if hasattr(trace, "line") and hasattr(trace.line, "color"):
                            trace_color = trace.line.color
                        elif hasattr(trace, "marker") and hasattr(
                            trace.marker, "color"
                        ):
                            trace_color = trace.marker.color
                        break

                # Top quintile line (80th percentile)
                fig.add_hline(
                    y=quintiles[0.8],
                    line_dash="dot",
                    line_color=trace_color if trace_color else "rgba(255, 69, 58, 0.4)",
                    line_width=1,
                    annotation_text=f"{series_name} P80",
                    annotation_position="right",
                    annotation=dict(
                        font_size=8,
                        font_color=(
                            trace_color if trace_color else "rgba(255, 69, 58, 0.8)"
                        ),
                    ),
                )

                # Bottom quintile line (20th percentile)
                fig.add_hline(
                    y=quintiles[0.2],
                    line_dash="dot",
                    line_color=trace_color if trace_color else "rgba(52, 199, 89, 0.4)",
                    line_width=1,
                    annotation_text=f"{series_name} P20",
                    annotation_position="right",
                    annotation=dict(
                        font_size=8,
                        font_color=(
                            trace_color if trace_color else "rgba(52, 199, 89, 0.8)"
                        ),
                    ),
                )
    else:
        # Single series - use global bands
        values = dataframe[y_column].dropna()
        if len(values) == 0:
            logger.warning("No values found for quintile calculation")
            return fig

        quintiles = values.quantile([0.2, 0.8])

        if show_regions:
            # Top quintile (red/warning)
            fig.add_hrect(
                y0=quintiles[0.8],
                y1=values.max(),
                fillcolor="rgba(255, 69, 58, 0.1)",
                line_width=0,
                annotation_text="Hohe Werte (Top 20%)",
                annotation_position="top right",
                annotation=dict(font_size=10, font_color="rgba(255, 69, 58, 0.8)"),
            )

            # Bottom quintile (traffic light green)
            fig.add_hrect(
                y0=values.min(),
                y1=quintiles[0.2],
                fillcolor="rgba(52, 199, 89, 0.1)",
                line_width=0,
                annotation_text="Niedrige Werte (Bottom 20%)",
                annotation_position="bottom right",
                annotation=dict(font_size=10, font_color="rgba(52, 199, 89, 0.8)"),
            )

        if show_lines:
            fig.add_hline(
                y=quintiles[0.8],
                line_dash="dash",
                line_color="rgba(255, 69, 58, 0.5)",
                line_width=1,
            )
            fig.add_hline(
                y=quintiles[0.2],
                line_dash="dash",
                line_color="rgba(52, 199, 89, 0.5)",
                line_width=1,
            )

    return fig

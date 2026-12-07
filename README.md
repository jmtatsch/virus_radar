# Virus Radar

Virus Radar shows how widespread respiratory infections currently are in Germany,
by region, and where they are heading over the next weeks. It is a
[Streamlit](https://streamlit.io) app built on open data from the Robert Koch-Institut.

## What it shows

| Tab | Data set | Resolution |
|---|---|---|
| Grippeweb | [GrippeWeb](https://github.com/robert-koch-institut/GrippeWeb_Daten_des_Wochenberichts): share of the population with an acute respiratory illness (ARE) or influenza-like illness (ILI), self-reported | 4 regions and nationwide; age groups nationwide |
| Abwasser | [AMELAG](https://github.com/robert-koch-institut/Abwassersurveillance_AMELAG): viral load of SARS-CoV-2, influenza and RSV in wastewater | individual treatment plants |
| ARE-Konsultationsinzidenz | [ARE-Konsultationsinzidenz](https://github.com/robert-koch-institut/ARE-Konsultationsinzidenz): doctor's visits for ARE per 100,000 inhabitants | Bundesland and age group |

Each chart comes with:

- **A traffic light per series.** Red means the current value is in the top fifth
  of that series' own history (at or above P80), green in the bottom fifth (below
  P20), yellow in between. The arrow compares against the week before.
- **A forecast**, drawn dashed. Measurements are published about one to two weeks
  late, so the value for "today" is usually a forecast; the page says so.

If the visitor shares a location, their region and nearest treatment plant are
preselected (see [Location and privacy](#location-and-privacy)).

## How the forecast works

Every series is put on a weekly grid ending at its last measurement and forecast
on a log scale by one of three models:

- **unverändert**: the last value, carried forward
- **gedämpfter Trend**: exponential smoothing with a damped trend
- **saisonal**: the mean of the damped trend and a seasonal (52 week) exponential
  smoothing; needs two years of history

Which model a series gets is decided per series, by how well each would have
forecast that series' recent past. The code is in `forecast_weekly` in `forecast.py`.

Treat the forecast as a short-range estimate, not a prediction of the season. In a
backtest on the data of December 2026 it beat "no change" by 15–30 % one to two
weeks ahead for wastewater and by 20–35 % four to twelve weeks ahead for GrippeWeb.
For wastewater it was worse than "no change" beyond four weeks, which is why that
tab forecasts four weeks only.

The shaded band around a forecast is meant to hold the later measurement in about
8 of 10 cases. Its width at each horizon is how far that series itself has moved
over the same number of weeks in the past (the 80 % quantile), so it widens with
the horizon and is wider for a volatile series. In the same backtest it held the
later value in 79–98 % of cases at the horizons shown, so it errs on the wide side.

## Running it

With Docker:

```bash
docker compose up --build
```

The app is then at <http://localhost:8503>. The image fetches the RKI data sets
at build time and refreshes them hourly through cron (`update.sh`).

Locally:

```bash
git submodule update --init --depth 1
```

```bash
pip install -r requirements.txt -r requirements-dev.txt
```

```bash
streamlit run app.py
```

The data sets are git submodules under `data/`. To move them to the current
upstream state:

```bash
git submodule update --remote --depth 1
```

## Tests

```bash
pytest -q
```

```bash
pylint --fail-under=9.0 app.py tabs.py forecast.py traffic_lights.py charts.py datasets.py geocode.py location_manager.py
```

The tests read the RKI files under `data/`, so the submodules have to be checked
out. CI (`.github/workflows/ci.yml`) runs both, builds the image and checks that
the page renders; a weekly scheduled run does the same against the current
upstream data, to notice a renamed column before visitors do.

## Layout

| File | Purpose |
|---|---|
| `app.py` | the page: locates the visitor, runs the tab that is open |
| `tabs.py` | the three tabs, one function each |
| `forecast.py` | weekly grid, model selection, forecast and its band |
| `traffic_lights.py` | where a value stands in its series' history |
| `charts.py` | forecast, band and P20/P80 lines in the charts |
| `datasets.py` | reading the RKI files, nearest treatment plant |
| `location_manager.py` | visitor location, Bundesland names and regions |
| `geocode.py` | offline geocoding of towns and treatment plants from `cities1000/` |
| `update.sh` | fetches the data sets listed in `.gitmodules` |
| `Dockerfile`, `docker-entrypoint.sh`, `docker-compose.yml` | the container |

Only the open tab is run: an interaction costs the work of that tab, not of all
three. The selections of the other tabs are kept (`keep_selections` in `tabs.py`).

## Location and privacy

Nothing is located unless the visitor asks for it. Without a location the page
shows its nationwide defaults, and everything can be selected by hand. The
visitor can:

- share the **browser's position**, which is resolved to a Bundesland offline on
  the server, or
- allow a lookup of their **IP address** (from the `X-Forwarded-For` header). Only
  then is the address sent to [ipinfo.io](https://ipinfo.io), once per address and
  hour. It is not logged.

That lookup is the only request the running app sends to a third party. Apart
from it, `update.sh` fetches the RKI data sets from GitHub hourly, and
`geocode.py` downloads the GeoNames table should `cities1000/` be missing.

## Data sources and licences

- Robert Koch-Institut: GrippeWeb, Abwassersurveillance AMELAG and
  ARE-Konsultationsinzidenz, each under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Forecasts and traffic
  lights are this project's own calculations, not statements by the RKI.
- [GeoNames](https://www.geonames.org/) `cities1000`, under CC BY 4.0.

© Ceyeborg GmbH

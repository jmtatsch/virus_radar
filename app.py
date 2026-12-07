"""
Virus Radar: the page. It locates the visitor if they ask for it, and runs the
tab that is open. The work is in tabs.py and the modules that one imports.
"""

import logging

import pandas as pd
import streamlit as st
from streamlit import runtime

from location_manager import LocationManager
from tabs import keep_selections, render_abwasser, render_are, render_grippeweb

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

st.set_page_config(
    page_title="VirusRadar",
    page_icon="🦠",
    layout="wide",
)


hide_decoration_bar_style = """
    <style>
        header {visibility: hidden;}
    </style>
"""
st.markdown(hide_decoration_bar_style, unsafe_allow_html=True)

keep_selections()
location_manager = LocationManager()

st.title("Virus Radar 🦠")

st.markdown(
    """
 Virus Radar aggregiert, prädiziert und visualisiert Virusinfektionen in Deutschland.
 Nutzer können aktuelle Infektionszahlen für verschiedene Viren in ihrer Region einsehen und prädiktive Modelle nutzen, um zukünftige Entwicklungen abzuschätzen.
 Ziel ist es, dass Nutzer fundierte Entscheidungen treffen, ob sie z.B. 
 * ohne erhöhtes Erkrankungsrisiko ins Büro können oder besser im Homeoffice bleiben sollten
 * Menschenmengen besser meiden sollten
 * ihre Kinder in den Kindergarten schicken oder besser ein paar Tage zuhause lassen sollten
    """
)

# Explanatory expander for technical terms
with st.expander("ℹ️ Erklärung der Begriffe"):
    st.markdown(
        """
    **ARE (Akute Respiratorische Erkrankungen)**: Akute Atemwegserkrankungen wie Influenza, COVID-19 und RSV-Infektionen.
    
    **ILI (Influenza-like Illness)**: Grippeähnliche Erkrankungen, definiert als Fieber mit Husten oder Halsschmerzen.
    
    **Inzidenz**: Anzahl der Neuerkrankungen pro 100.000 Einwohner.

    **Prognose**: Die gestrichelte Linie setzt eine Kurve über die letzte Messung hinaus fort.
    Die schattierte Fläche zeigt die Unsicherheit: In etwa 8 von 10 Fällen liegt der später
    gemessene Wert darin. Je weiter die Prognose reicht, desto breiter wird sie.
    """
    )

tab_contents = {
    "Grippeweb": render_grippeweb,
    "Abwasser": render_abwasser,
    "ARE-Konsultationsinzidenz": render_are,
}
# on_change="rerun" is what makes a tab know whether it is open. Without it
# Streamlit runs all three on every interaction and sends all their charts.
tabs = st.tabs(list(tab_contents), key="tab", on_change="rerun")
# Outside a browser session (python -c "import app", as the CI does to see that
# the page renders) there is no open tab, and all of them are run.
run_all_tabs = not runtime.exists()
for tab, render in zip(tabs, tab_contents.values()):
    if tab.open or run_all_tabs:
        with tab:
            render(location_manager.location)

link_style = "text-decoration: none; color: #FFFFFF;"
rki = "https://github.com/robert-koch-institut"
text_footer = f"""
    <style>
        footer {{visibility: hidden;}}
    </style>
    <p style="font-size: 0.8em;display:block;text-align:center;">
        Datenquellen: Robert Koch-Institut –
        <a href="{rki}/GrippeWeb_Daten_des_Wochenberichts" style="{link_style}">GrippeWeb</a>,
        <a href="{rki}/Abwassersurveillance_AMELAG" style="{link_style}">Abwassersurveillance AMELAG</a>,
        <a href="{rki}/ARE-Konsultationsinzidenz" style="{link_style}">ARE-Konsultationsinzidenz</a>
        (<a href="https://creativecommons.org/licenses/by/4.0/deed.de" style="{link_style}">CC BY 4.0</a>) ·
        Ortsdaten: <a href="https://www.geonames.org/" style="{link_style}">GeoNames</a>
        (<a href="https://creativecommons.org/licenses/by/4.0/deed.de" style="{link_style}">CC BY 4.0</a>)<br>
        Prognosen und Ampeln sind eigene Berechnungen und keine Angaben des RKI.<br>
        &copy; {pd.Timestamp.today().year} Ceyeborg GmbH ·
        <a href="https://ceyeb.org/privacy-policy/" style="{link_style}">Datenschutz</a> ·
        <a href="https://ceyeb.org/legal-notice/" style="{link_style}">Impressum</a>
    </p>
    """
st.markdown(text_footer, unsafe_allow_html=True)

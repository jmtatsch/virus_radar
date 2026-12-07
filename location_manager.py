"""
Manages the visitor's location, which preselects their region and Klärwerk.

Nothing is located without the visitor asking for it. They can share the
browser's position, which is resolved offline on this server, or allow a lookup
of their IP address, which is the one request this app sends to a third party
on a visitor's behalf.
"""

import ipaddress
import logging
from typing import Optional, Dict, Any, Sequence

import streamlit as st
from streamlit_geolocation import streamlit_geolocation
import requests
import reverse_geocoder as rg  # reverse geocode from coordinates

# Configure logging
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# canonical German name of every Bundesland, keyed by its official short code
province_short2german: Dict[str, str] = {
    "BW": "Baden-Württemberg",
    "BY": "Bayern",
    "BE": "Berlin",
    "BB": "Brandenburg",
    "HB": "Bremen",
    "HH": "Hamburg",
    "HE": "Hessen",
    "MV": "Mecklenburg-Vorpommern",
    "NI": "Niedersachsen",
    "NW": "Nordrhein-Westfalen",
    "RP": "Rheinland-Pfalz",
    "SL": "Saarland",
    "SN": "Sachsen",
    "ST": "Sachsen-Anhalt",
    "SH": "Schleswig-Holstein",
    "TH": "Thüringen",
}

# English name of every Bundesland as returned by reverse_geocoder and ipinfo
province_short2english: Dict[str, str] = {
    "BW": "Baden-Wuerttemberg",
    "BY": "Bavaria",
    "BE": "Berlin",
    "BB": "Brandenburg",
    "HB": "Bremen",
    "HH": "Hamburg",
    "HE": "Hesse",
    "MV": "Mecklenburg-Western Pomerania",
    "NI": "Lower Saxony",
    "NW": "North Rhine-Westphalia",
    "RP": "Rhineland-Palatinate",
    "SL": "Saarland",
    "SN": "Saxony",
    "ST": "Saxony-Anhalt",
    "SH": "Schleswig-Holstein",
    "TH": "Thuringia",
}

# map short province to ['Mitte (West)', 'Norden (West)', 'Osten', 'Sueden']
province2region: Dict[str, str] = {
    "BW": "Sueden",
    "BY": "Sueden",
    "BE": "Osten",
    "BB": "Osten",
    "HB": "Norden (West)",
    "HH": "Norden (West)",
    "HE": "Mitte (West)",
    "MV": "Osten",
    "NI": "Norden (West)",
    "NW": "Mitte (West)",
    "RP": "Mitte (West)",
    "SL": "Mitte (West)",
    "SN": "Osten",
    "ST": "Osten",
    "SH": "Norden (West)",
    "TH": "Osten",
}


def canonical_province_key(name: str) -> str:
    """
    Fold a Bundesland name into a spelling-insensitive lookup key.

    Our sources disagree on how to write umlauts: reverse_geocoder returns
    'Baden-Wuerttemberg', the RKI data sets use 'Thueringen' and we write
    'Thüringen'. Expanding the umlaut and then collapsing the digraph maps all
    three spellings ('ü', 'ue', 'u') onto the same key, so a lookup no longer
    depends on which spelling a source happens to use.
    """
    folded = name.strip().lower()
    for umlaut, digraph in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        folded = folded.replace(umlaut, digraph)
    for digraph, vowel in (("ae", "a"), ("oe", "o"), ("ue", "u")):
        folded = folded.replace(digraph, vowel)
    return "".join(char for char in folded if char.isalpha())


# every known spelling of a Bundesland, mapped to its short code
_province_short_by_key: Dict[str, str] = {
    canonical_province_key(name): short
    for mapping in (province_short2german, province_short2english)
    for short, name in mapping.items()
}


def province_to_short(province: Optional[str]) -> Optional[str]:
    """
    Resolve any German or English spelling of a Bundesland to its short code.

    Returns None when the name is empty or does not belong to a Bundesland,
    e.g. for a province outside Germany.
    """
    if not province:
        return None
    return _province_short_by_key.get(canonical_province_key(province))


def find_province_index(
    options: Sequence[str], province: Optional[str]
) -> Optional[int]:
    """
    Locate a Bundesland within a data set's own list of Bundesland names.

    Matching goes through the short code, so an English province name from
    reverse_geocoder also finds the German name used in the RKI data sets.
    Returns None when the province is unknown or not among options, which lets
    callers tell 'no match' apart from 'matched the first entry'.
    """
    short = province_to_short(province)
    if short is None:
        return None
    keys = {
        canonical_province_key(province_short2german[short]),
        canonical_province_key(province_short2english[short]),
    }
    for index, option in enumerate(options):
        if canonical_province_key(option) in keys:
            return index
    return None


def get_forwarded_ip() -> str | None:
    """
    Get the IP address from the X-Forwarded-For header.
    This is useful when the app is behind a reverse proxy or load balancer.
    """
    logger.debug("Getting forwarded IP address")
    headers = st.context.headers
    # Example: "X-Forwarded-For': '13.51.91.225, 162.158.90.188'"
    if "X-Forwarded-For" in headers:
        x_forwarded_for = headers["X-Forwarded-For"]
        # the address itself is personal data and stays out of the log
        return x_forwarded_for.split(",")[0].strip()
    else:
        logger.debug("No X-Forwarded-For header found")
        return None


ip_lookup_consent_key = "ip_lookup_allowed"
ip_lookup_url = "https://ipinfo.io/{ip}/json"


@st.cache_data(ttl=3600, max_entries=5000, show_spinner=False)
def lookup_ip(ip_address: str) -> Optional[Dict[str, Any]]:
    """
    Locate an IP address via ipinfo.io, or return None when that fails.

    Cached, so that the reruns Streamlit performs on every interaction do not
    send the address again. Only called once the visitor has allowed it.
    """
    try:
        # X-Forwarded-For is set by the client. Parsing it keeps anything that is
        # not an address out of the request URL, and a private or loopback address
        # saves the request altogether.
        parsed = ipaddress.ip_address(ip_address.strip())
    except ValueError:
        logger.warning("Forwarded address is not an IP address, not looking it up")
        return None
    if not parsed.is_global:
        return None

    try:
        response = requests.get(ip_lookup_url.format(ip=parsed), timeout=5)
        response.raise_for_status()
        data = response.json()
        latitude, longitude = (float(part) for part in data["loc"].split(","))
    except (requests.RequestException, KeyError, ValueError) as error:
        logger.error("IP lookup failed: %s", type(error).__name__)
        return None
    # The Bundesland is derived from the coordinates, as for a browser position.
    # ipinfo's own region names ('State of Berlin', 'Free and Hanseatic City of
    # Hamburg') follow no spelling the mapping above could rely on.
    return {
        "city": data.get("city"),
        "country": data.get("country"),
        "latitude": latitude,
        "longitude": longitude,
    }


def ip_lookup_allowed() -> bool:
    """
    Whether the visitor has allowed the IP lookup, asking them if they have not.

    The answer is kept for the browser session, so the question is asked once.
    """
    if st.session_state.get(ip_lookup_consent_key):
        return True
    if st.button(
        "Ungefähren Standort über IP-Adresse bestimmen",
        help="Ihre IP-Adresse wird dazu einmalig an ipinfo.io übermittelt.",
    ):
        st.session_state[ip_lookup_consent_key] = True
        # run again from the top, so that the question is no longer on the page
        st.rerun()
    return False


class LocationManager:
    """A class to manage location derived from ip address or from self localization."""

    def __init__(self) -> None:
        """
        Offer the visitor both ways of sharing a location and use what they chose.

        'latitude' and 'longitude' are always present in self.location, so
        callers can test them without guarding every single lookup. They stay
        None until the visitor shares a location, and the page then shows its
        nationwide defaults.
        """
        self.ip_address: Optional[str] = get_forwarded_ip()
        self.location: Dict[str, Any] = {"latitude": None, "longitude": None}

        st.caption(
            "📍 Mit Ihrem Standort werden Region und nächstgelegenes Klärwerk "
            "vorausgewählt. Der Browser-Standort (Symbol) wird nur auf diesem "
            "Server ausgewertet; für die Bestimmung über die IP-Adresse wird diese "
            "an ipinfo.io übermittelt. Ohne Standort sehen Sie die bundesweiten Daten."
        )
        self.get_location_from_browser()
        if self.location["latitude"] is None and self.ip_address:
            if ip_lookup_allowed():
                self.use_ip_location()

        self.add_province()
        self.add_province_short()
        logger.debug("Final location: %s", self.location)

    def use_ip_location(self) -> None:
        """Locate the visitor by IP address. Requires their consent beforehand."""
        ip_location = lookup_ip(self.ip_address)
        if ip_location is None:
            logger.error("Geocoding the visitor's IP address failed")
            st.warning(
                "Ihr Standort konnte über die IP-Adresse nicht bestimmt werden. "
                "Bitte wählen Sie Ihren Ort manuell aus."
            )
        elif ip_location["country"] == "DE":
            logger.info("Location determined: %s, DE", ip_location["city"])
            self.location.update(ip_location)
        else:
            logger.warning("User outside Germany: %s", ip_location["country"])
            st.warning(
                "Sie scheinen sich außerhalb Deutschlands zu befinden, die Daten "
                "liegen aber nur für Deutschland vor. Bitte wählen Sie Ihren Ort "
                "manuell aus."
            )

    def get_location_from_browser(self) -> None:
        """
        Get the location from the browser using streamlit_geolocation.
        """
        logger.info("Getting location from browser")
        location_result = streamlit_geolocation() or {}
        self.location["latitude"] = location_result.get("latitude")
        self.location["longitude"] = location_result.get("longitude")

    def add_province(self) -> None:
        """
        Get the province from the location if necessary.
        """
        if (
            self.location["latitude"] is not None
            and self.location["longitude"] is not None
            and not "province" in self.location
        ):
            logger.info("Adding province to location via reverse geocoding")
            # add province to location
            # get the coordinates from the location
            coordinates = (self.location["latitude"], self.location["longitude"])
            # use reverse geocoding to get the province from the coordinates
            geocode = rg.search(coordinates, mode=1)
            # transform administrative area to bundesland, bavaria to BY
            self.location["province"] = geocode[0]["admin1"]
            logger.debug("Province determined: %s", self.location["province"])

    def add_province_short(self) -> None:
        """
        Add the short code, the canonical German name and the region of the
        province to the location.
        """
        province = self.location.get("province")
        province_short = province_to_short(province)
        if province_short is None:
            if province:
                logger.warning(
                    "Province '%s' could not be resolved to a Bundesland", province
                )
            self.location["province_short"] = None
            self.location["province_de"] = None
            self.location["region"] = "Unknown"
            return

        self.location["province_short"] = province_short
        # the German name is what the RKI data sets use to label a Bundesland
        self.location["province_de"] = province_short2german[province_short]
        self.location["region"] = province2region[province_short]
        logger.debug(
            "Province: %s, short: %s, Region: %s",
            self.location["province_de"],
            self.location["province_short"],
            self.location["region"],
        )

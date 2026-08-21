"""Constants for the NOVEC SmartHub integration."""

from datetime import timedelta
from typing import Final

DOMAIN: Final = "novec"
PLATFORMS: Final = ["sensor"]

CONF_ACCOUNT_NUMBER: Final = "account_number"
CONF_ACCOUNT_SELECTION: Final = "account_selection"
CONF_SERVICE_LOCATION: Final = "service_location"
CONF_USERNAME: Final = "username"
CONF_PASSWORD: Final = "password"

API_BASE_URL: Final = "https://novec.smarthub.coop"
DEFAULT_SCAN_INTERVAL: Final = timedelta(minutes=15)
# SmartHub's Usage Explorer responds reliably to a completed multi-day window.
LOOKBACK: Final = timedelta(days=10)
SEEN_INTERVAL_RETENTION: Final = timedelta(days=7)
STORAGE_VERSION: Final = 1

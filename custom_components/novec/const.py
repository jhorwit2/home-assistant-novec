"""Constants for the NOVEC SmartHub integration."""

from datetime import timedelta
from typing import Final
from zoneinfo import ZoneInfo

DOMAIN: Final = "novec"

CONF_ACCOUNT_NUMBER: Final = "account_number"
CONF_ACCOUNT_SELECTION: Final = "account_selection"
CONF_SERVICE_LOCATION: Final = "service_location"
CONF_RATE_SCHEDULE: Final = "rate_schedule"
RATE_SCHEDULE_NONE: Final = "none"
DEFAULT_RATE_SCHEDULE: Final = "r_1"

API_BASE_URL: Final = "https://novec.smarthub.coop"
# SmartHub labels intervals with NOVEC's wall clock, wherever Home Assistant is.
UTILITY_TIME_ZONE: Final = ZoneInfo("America/New_York")

UPDATE_INTERVAL: Final = timedelta(hours=1)
# After a failed sync, retry sooner at first and then settle at UPDATE_INTERVAL.
FIRST_RETRY_DELAY: Final = timedelta(minutes=5)
# One rejected login can be a portal hiccup. Ask for a new password only after
# this many syncs in a row were refused.
LOGIN_REJECTIONS_BEFORE_REAUTH: Final = 3

# SmartHub's Usage Explorer responds reliably to a multi-day window. Every sync
# re-reads this many days, which picks up late and corrected readings.
WINDOW_DAYS: Final = 10
BACKFILL_DAYS: Final = 730
BACKFILL_EMPTY_WINDOWS: Final = 2
BACKFILL_MAX_FAILURES: Final = 5
BACKFILL_PAUSE_SECONDS: Final = 1.0

BACKFILL_STORAGE_VERSION: Final = 1

BILLS_INTERVAL: Final = timedelta(hours=6)
BILLS_STORAGE_VERSION: Final = 1

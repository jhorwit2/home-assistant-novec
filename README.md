# NOVEC SmartHub for Home Assistant

This custom integration retrieves 15-minute electric-usage intervals from the
NOVEC SmartHub portal. It exposes:

- **Electricity consumption** — a cumulative `kWh`, `total_increasing` sensor
  suitable for **Energy → Grid consumption**.
- **Latest interval power** — the average power (W) across the newest reported
  interval, useful in dashboards and automations.

## Important limitations

NOVEC does not publish this as a supported developer API. The integration uses
the same SmartHub Usage Explorer endpoint used by the portal, so NOVEC may
change or remove it without notice. It is intentionally rate-limited to one
poll every 15 minutes.

The integration starts a new cumulative baseline from its latest ten-day usage
window on its first successful sync
and stores it in Home Assistant. It does **not** write older records into the
Energy dashboard's recorder database. Thus it provides reliable historical
Energy data from installation onward; an opt-in statistics backfill feature is
planned separately because that Home Assistant API is version-sensitive.

## Installation

Until this repository is published to GitHub, copy the `custom_components/novec`
directory into your Home Assistant configuration directory's
`custom_components` folder, then restart Home Assistant.

For HACS after publication, add this repository as a custom integration
repository, install **NOVEC SmartHub**, and restart Home Assistant.

## Set up

1. In Home Assistant, go to **Settings → Devices & services → Add integration**
   and choose **NOVEC SmartHub**.
2. Enter only your SmartHub username and password. The integration discovers
   your account and service location after sign-in. If your login has more than
   one electric account, it asks you to choose one.
3. Once the **Electricity consumption** entity has a value, add it under
   **Settings → Dashboards → Energy → Grid consumption**.

Never commit your SmartHub credentials or account information.

## Development

Run the parser tests with:

```sh
python3 -m unittest discover -s tests
```

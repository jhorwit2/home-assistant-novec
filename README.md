# NOVEC SmartHub for Home Assistant

This custom integration reads 15-minute electric usage from the NOVEC SmartHub
portal and copies it into Home Assistant's long-term statistics, where the
Energy dashboard can use it.

It provides:

- **NOVEC electricity consumption** — an hourly `kWh` statistic for
  **Energy → Grid consumption**. It and the cost are statistics, not sensors, so
  they do not appear in the list of entities.
- **NOVEC electricity cost** — the matching hourly cost in dollars.
- **Latest interval power** — the average power (W) across the newest reported
  interval.
- **Latest data** — the time up to which NOVEC has reported usage.

## How it syncs

- It signs in and syncs every hour. Each hour of usage is stored under the time
  it was used, and reading it again replaces it, so restarts and repeated syncs
  never count usage twice.
- Each sync reads the last ten days again to pick up late and corrected
  readings. After a longer outage it reads everything that was missed.
- The first sync also reads up to two years of older usage, as far as NOVEC has
  it. That takes a few minutes. Delete the statistic under **Developer tools →
  Statistics** to have the next sync read it all again.
- When NOVEC can't be reached, the sensors keep their last values and the sync
  tries again by itself. When NOVEC refuses the login three times in a row, Home
  Assistant asks for a new password.

## How cost works

Home Assistant does not allow a fixed price on imported statistics, so the
integration calculates the cost of each hour itself:

- It uses NOVEC's published residential rates for the day of use: delivery,
  supply and the power cost adjustment. The monthly service charge is spread
  evenly over the hours of the month. Taxes are not included.
- The default is schedule R-1. Under **Settings → Devices & services → NOVEC
  SmartHub → Configure**, choose R-1-EV or turn costs off.
- Usage from before 2026 has no cost.
- The rates are in `custom_components/novec/rates.py`. When NOVEC changes them,
  the integration needs an update.

## Important limitations

- NOVEC does not publish this as a supported developer API. The integration uses
  the same SmartHub Usage Explorer endpoint as the portal, so NOVEC may change or
  remove it without notice.
- SmartHub logins that need a two-factor code are not supported.

## Installation

Home Assistant 2026.10 or later is required.

In HACS, add this repository as a custom integration repository, install **NOVEC
SmartHub**, and restart Home Assistant. Or copy the `custom_components/novec`
directory into the `custom_components` folder of your Home Assistant
configuration and restart.

### Upgrading from 0.1.0

Version 0.1.0 had a cumulative **Electricity consumption** sensor that counted
some usage more than once. The upgrade removes that sensor, so replace it in the
Energy dashboard:

1. Under **Settings → Dashboards → Energy**, remove the old grid source and add
   **NOVEC electricity consumption**.
2. Under **Developer tools → Statistics**, delete the statistics of the removed
   sensor.

## Set up

1. In Home Assistant, go to **Settings → Devices & services → Add integration**
   and choose **NOVEC SmartHub**.
2. Enter only your SmartHub username and password. The integration discovers
   your account and service location after sign-in. If your login has more than
   one electric account, it asks you to choose one.
3. After a few minutes, add **NOVEC electricity consumption** under **Settings →
   Dashboards → Energy → Grid consumption**. To show the cost, choose **Use an
   entity tracking the total costs** there and pick **NOVEC electricity cost**.

Never commit your SmartHub credentials or account information.

## Development

The tests run the integration in Home Assistant against a simulated SmartHub
portal:

```sh
pip install -r requirements_test.txt
python -m pytest
```

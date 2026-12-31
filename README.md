# NissanConnect for Home Assistant

An unofficial integration for interacting with NissanConnect vehicles in Europe. Based on the work of [mitchellrj](https://github.com/mitchellrj/kamereon-python) and [tobiaswk](https://github.com/Tobiaswk/dartnissanconnect). I have no affiliation with Nissan besides owning one of their cars.

_Please note this integration is only for vehicles using the NissanConnect Services app, not NissanConnect EV or any other app._

If you find any bugs or would like to request a feature, please open an issue.

## Tested Vehicles
This integration has been tested with the following vehicles:
* Nissan Leaf (2022) [@dan-r]
* Nissan Qashqai (2021) 
* Nissan Ariya
* Nissan X-Trail (2024)
* Nissan Juke (2021)
* Nissan Micra EV (2025)

## Supported Regions
* Europe

Currently only Nissan vehicles within Europe are supported.

### North America
The API used in North America is completely separate to Europe and it appears that Nissan USA are [a lot more hostile](https://tobis.dk/blog/the-farce-of-nissanconnect-north-america/) towards third-party access. Any future US support would rely on library support (such as [dartnissanconnectna](https://gitlab.com/tobiaswkjeldsen/dartnissanconnectna)) or someone in North America maintaining that side of things. If you're interested, get in touch!

## Installation

### HACS

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=dan-r&repository=HomeAssistant-NissanConnect&category=integration)

This is the recommended installation method.
1. Search for and install the **NissanConnect [EU]** integration from HACS
2. Restart Home Assistant

### Manual
1. Download the [latest release](https://github.com/dan-r/HomeAssistant-NissanConnect/releases)
2. Copy the contents of `custom_components` into the `<config directory>/custom_components` directory of your Home Assistant installation
3. Restart Home Assistant


## Setup
From the Home Assistant Integrations page, search for and add the Nissan Connect integration.

## Update Time
Terminology used for this integration:
* Polling - the car is woken up and new status is reported. This is disabled by default, but can be enabled by setting the polling interval to a non-zero value
* Update - data is fetched from Nissan but the car is not woken up

Following the model of leaf2mqtt, this integration can be set to use a different polling time when plugged in. When HVAC is turned on the polling time always drops to once per minute.

To prevent excessive 12v battery drain when plugged in but not charging for extended periods of time, the polling interval reverts to the standard interval after 4 consecutive updates show the car as plugged in but not charging.
This logic was added to give the benefit of quicker response times on the charging status binary sensor, which can be especially useful when charging with load-balanced or 'smart' chargers.

## Individual trips

For vehicles with driving history, enable **Save trips locally** in the integration options.
Each statistics update reads the last ten UTC days without waking the car. Longer gaps can leave trips missing.
Anyone who can read the Daily Trips sensor can see the latest five trips in `recent_trips`, excluded from Recorder.
Disabling collection keeps the archive. Removing the integration entry deletes it.

In Developer tools > Actions, administrators can run **NissanConnect: Get trips** (`nissan_connect.get_trips`).
Select a vehicle and up to 367 UTC days, both dates inclusive. The action returns local `trips`
with `end` (UTC) and `distance_km`, oldest first.

## Reporting Problems
When opening an issue, please attach the integration's diagnostics: Settings > Devices & services > NissanConnect > ⋮ > Download diagnostics. They show what the car reports to Nissan and which features it has. Your email address, password, VIN, registration, nickname and location are removed from the file.

## Translations
Translations are provided for the following languages. If you are a native speaker and spot any mistakes, please let me know.
* English
* Danish
* Dutch
* French
* German
* Italian
* Norwegian
* Polish
* Portuguese
* Russian
* Spanish

## Entities
This integration exposes the following entities. Please note that entities will only be shown if the functionality is supported by your car.

* Binary Sensors
    * Car Plugged In (EV Only)
    * Car Charging (EV Only)
    * Doors Locked
* Sensors
    * Battery Level (EV Only)
    * Charge Time (3kW, 6kW or adaptive, EV Only)
    * Internal Temperature
    * External Temperature
    * Range (AC On / AC Off, EV Only)
    * Fuel Range
    * Fuel Quantity (Combustion Only)
    * Fuel Level
    * Odometer
    * Last Updated
    * Daily Distance
    * Daily Trips
    * Daily Efficiency (EV Only)
    * Monthly Distance
    * Monthly Trips
    * Monthly Efficiency (EV Only)
* Climate
* Device Tracker
* Buttons
    * Update Data
    * Flash Lights
    * Honk Horn
    * Start Charge

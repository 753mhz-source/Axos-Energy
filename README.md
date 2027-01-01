<p align="center"><img src="docs/assets/axos-logo.png" width="520" alt="AXOS – Adaptive Extended Operating System"></p>

# AXOS Energy

**English** · [Svenska](README.sv.md) · Comparison with EMHASS: [docs/AXOS-vs-EMHASS.md](docs/AXOS-vs-EMHASS.md)

**An open home energy system for Home Assistant.** AXOS looks at electricity prices, the solar forecast and how your house uses power, and controls your home battery. It buys power when it is cheap, uses your own solar when it is there, and sells when it pays off. It also plans EV charging so the car is always ready in time, on the cheapest hours and without touching the home battery.

Built by Joakim Höökvide. Free and open source (AGPL-3.0). Everything runs locally in your Home Assistant, with no account or cloud service from us. Built and tested in Sweden (bidding zones SE1–SE4, Nord Pool and Swedish fees). From 4.0, AXOS also reads other countries' price integrations, currency and VAT; see [Countries and price sources](#countries-and-price-sources).

> **Status: early release.** Most of it is tested against simulated hardware and mock devices. The optimizer has controlled a real battery since September 2026 (as AXOS since December 2026). Exactly what has been tried on real installations is listed under "Tested with". Start in shadow mode (see below).

## Contents

1. [What AXOS does, in order of priority](#what-axos-does-in-order-of-priority)
2. [How it works](#how-it-works)
3. [Requirements](#requirements)
4. [Countries and price sources](#countries-and-price-sources)
5. [Installation](#installation)
6. [The first week: shadow mode](#the-first-week-run-in-shadow-mode)
   - [Dashboard](#dashboard) and [Comparison with other systems](#comparison-with-other-systems-for-example-emhass)
7. [Solar](#solar)
8. [The battery](#the-battery)
9. [Peak fee: shaving power peaks](#peak-fee-shaving-power-peaks)
10. [Safety: what happens when something goes wrong](#safety-what-happens-when-something-goes-wrong)
11. [Tested with and what is supported today](#tested-with)
12. [EV charging in detail](#ev-charging-in-detail)
13. [Tests, diagnostics and contributing](#tests-diagnostics-and-contributing)
14. [Our principle on comparisons](#our-principle-on-comparisons)
15. [License and liability](#license-and-liability)

## What AXOS does, in order of priority

AXOS is built in three layers. Solar and battery are the core, and the car comes on top. The car is always planned after the first two.

### 1. Solar

- **A forecast for your installation.** The solar forecast comes from Forecast.Solar, Open-Meteo or the average of both, using your panels' tilt, direction and power.
- **AXOS learns your panels.** It compares the forecast with what the installation actually produced (up to a year back, with recent days weighing more) and corrects the forecast accordingly. If the inverter curtails production itself, learning becomes a little more cautious.
- **Own solar first.** The plan lets solar charge the battery and cover the house first. If the sun will fill the battery, AXOS waits for it instead of buying power.
- **Sell when it pays off.** Surplus is exported when the sell price beats storing it. Your deductions and grid benefit for sold power are included.
- **Two sources, one backup.** If you choose both solar sources and one stops responding, AXOS uses the other. With no forecast at all, AXOS plans cautiously, as if the sun does not shine.

### 2. The battery

- **A plan for every quarter hour.** AXOS works out what the battery should do in every 15-minute period as far ahead as prices are known (normally until tomorrow evening once tomorrow's prices are out). It is an optimization: the plan gives the lowest total cost with the solar forecast, the consumption forecast and the prices available right now. The plan is recalculated every 15 minutes from the battery's actual level, so it corrects itself when things go differently than expected.
- **Four modes.** Normal (the battery covers the house), hold (save the battery for more expensive hours), charge from the grid when power is cheap, and sell to the grid when it pays off.
- **Real prices.** The plan uses the full electricity price: the spot price from your price integration, VAT, retailer fee, grid transfer fee and energy tax, and for sold power your deductions and grid benefit. Your bill decides what is right: [docs/FAKTURA-PROMPT.md](docs/FAKTURA-PROMPT.md) (Swedish) helps you read out the numbers.
- **Wear and losses are included.** Every kWh through the battery costs wear (default 0.25 SEK per kWh each way, converted to your currency) and loses a little energy in charging and discharging. AXOS charges and discharges when the gain is larger than wear and losses together. AXOS measures efficiency itself from the battery's energy counters (see the table under [The first week](#the-first-week-run-in-shadow-mode)). Until it is measured, the plan uses 95 % in and 95 % out.
- **Consumption forecast.** AXOS reads the house's history from Home Assistant and builds a forecast by time of day, weekday and calendar, always in your Home Assistant time zone. If the house has no history yet, AXOS uses the current consumption.
- **Calm control.** Short switches under 30 minutes are smoothed out, so the inverter works in calm blocks. A single expensive quarter where discharging really pays off is kept. AXOS only writes to the inverter when something should change.
- **Power peaks are shaved** (optional). If your grid company has a peak fee, AXOS tracks the month's peaks, lets the battery cover the house when a new expensive peak would otherwise occur, and places grid and EV charging so they do not create new peaks. See [Peak fee](#peak-fee-shaving-power-peaks).
- **The main fuse is protected.** The plan keeps grid charging within the main fuse, and the overload guard follows the house's real load (per phase if the meter's current sensors are available) and lowers charging immediately, for example when the sauna is switched on.
- **AXOS learns the battery.** Real capacity is measured from energy counters and battery level and follows the battery's ageing. AXOS tells winter cold from wear. If capacity drops abnormally fast you get a warning. Real maximum power is found by carefully trying higher and lowering immediately if the battery delivers less. This happens when AXOS controls the battery (see [What AXOS learns](#what-axos-learns-in-shadow-mode-and-when-it-controls)).
- **Night lock and quiet hours.** You can lock the battery during certain hours, for example at night, so it only discharges outside them.
- **Battery type.** Choose LFP, other lithium or don't know. AXOS warns if your chosen maximum level suits the type poorly.

### 3. The car

The car is planned last, and the home battery is used for the house. The plan lets the home battery cover the house's own load and charges the car from grid and solar. "Protect the battery while the car charges" also freezes the battery in real time when the car charges outside the plan, for example via the charger's own app.

- Charging on the cheapest quarters so the car is ready in time, with margin.
- Target in percent, ready time (separate on weekends), one-off target, minimum level charged immediately regardless of price, and "Charge the car now".
- The form explains its objections if something does not add up, and a checkbox hides the EV charging explanations once you have read them.
- Your own maximum price, time window, one continuous block (for cars that prefer to charge in one go), several cars on one charger, solar surplus only, stop at target and extra charging when power is nearly free.
- Optional: AXOS sets the charging current so the car and the home battery together stay below the main fuse and the peak limit, per phase.
- The car always gets charged: at the slightest uncertainty AXOS releases the charger, and it charges as it always has. The fuse protection still applies.

Details under [EV charging in detail](#ev-charging-in-detail).

### Other things AXOS does

- **Finds your sensors** itself in the setup wizard and asks for the rest.
- **Explains itself.** The plan, the car's status and any problems show up as sensors on the AXOS device, among them "Battery plan", "EV charging", "EV charging problem", "Learned values" and "Comparison".
- **Warns.** A notification in Home Assistant, and a push to your phone if you choose a notify service: when the car risks being undercharged, when the charger disappeared during a pause, when AXOS has released control, when battery capacity deviates and when fees look wrong (for example cents instead of whole currency units). The notification says what is wrong and where: **no connection** with a named integration (and when it is back), **something else is controlling** the inverter (and which setting was changed), **the battery is not charging** although AXOS ordered it to (after ten minutes without power), and **AXOS is not controlling** when Control battery cannot be switched on or did not resume after a restart, with the reason.
- **Checks your settings.** The form explains straight away if something seems unreasonable or contradicts something else.
- **Diagnostics.** A file you download yourself and attach to an issue. It only contains the sensors' names, units and types.

## How it works

- Installed via HACS and a short wizard in Home Assistant. The integration is configured in forms.
- AXOS starts in **shadow mode**: it plans and shows the plan, and only controls once you switch on "Control the battery". We recommend shadow mode for the first week, and you can switch control on whenever you like.
- Planning is an optimization solved locally in your Home Assistant (PuLP and HiGHS). Everything stays with you.
- If something goes wrong, AXOS releases control and the inverter returns to its usual mode.
- Two layers: `core/` is plain Python (planner, forecasts, learning) and can be tested on its own, and `drivers/` translates the plan's decisions to a given inverter. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Requirements

- Home Assistant
- A solar forecast: Forecast.Solar (integration in Home Assistant) with your panels' tilt, direction and power, or Open-Meteo as a source in AXOS's own settings. With a solar forecast, AXOS can count on your own solar.
- Electricity prices from a price integration in Home Assistant. In Sweden: the HACS integration [custom-components/nordpool](https://github.com/custom-components/nordpool) or the official [Nord Pool integration](https://www.home-assistant.io/integrations/nordpool) (Tibber works too). Other countries: see [Countries and price sources](#countries-and-price-sources). AXOS picks the one that matches your bidding zone.
- A controllable inverter. FoxESS is controlled via Modbus or FoxESS Cloud (tested). Huawei, Sungrow, SolarEdge, GoodWe, SolaX, Deye/Sunsynk, Victron, Enphase, Tesla Powerwall, sonnen and GivEnergy have their own choices in the wizard but have not been tried on real hardware yet; see [docs/MARKEN.md](docs/MARKEN.md) (Swedish). Other brands choose "Other inverter" in the wizard: if the inverter has a work-mode select in Home Assistant, and ideally a charge power and a minimum level, AXOS can control it. That path is new and waiting for its first real brand.
- For EV charging (optional): an on/off switch for the charger, ideally a power sensor for the charger and the car's battery level.

## Countries and price sources

AXOS asks as little as possible. From Home Assistant (Settings → System → General) it reads:

- country and currency,
- time zone,
- your home's location, which gives the bidding zone (SE1–SE4, NO1–NO5, DK1/DK2, Italy's zones; one zone in other countries),
- which price integrations are installed.

That turns into suggestions in the setup: the price source for your bidding zone, the VAT for your country and fee fields in your currency. You can change everything. Near a border between bidding zones the suggestion can be wrong. A price source for your zone wins over one that clearly belongs to another zone or currency.

**Energy tax** is only built in for Sweden (36.0 öre/kWh in 2026, 45 öre including VAT). North of the 64th parallel, where every municipality has a reduced rate, the reduced level is suggested (33 öre including VAT). Between 61.5 and 64 degrees the standard level is suggested with a reminder that it may be lower. In other countries, or if Home Assistant does not use Swedish kronor, the tax is not filled in. There it often depends on grid company and contract, and AXOS prefers not to guess. AXOS cannot see when a tax or fee changes. In the first week of January a notification therefore reminds you to check the values against the year's first bill. The Swedish figure is updated in new releases. The value you enter yourself always applies.

| Price source | Countries | What AXOS reads | Price as |
|---|---|---|---|
| Nord Pool (official and HACS) | Nordics, Baltics, parts of Europe | the `get_prices_for_date` action / the `raw_today` attribute | spot (AXOS adds fees) |
| Tibber | SE, NO, DE, NL | the `tibber.get_prices` action | Tibber's total price incl. VAT |
| Energi Data Service | DK | the `raw_today` attribute | incl. VAT |
| EPEX Spot | DE, AT, FR, BE, NL, GB | the Market Price sensor's `data` | spot excl. VAT |
| ENTSO-E | all of Europe | `prices_today` / `prices_tomorrow` | spot excl. VAT |
| EnergyZero, easyEnergy | NL | the `get_energy_prices` / `get_energy_usage_prices` actions | spot excl. VAT |
| Frank Energie | NL | the market price sensor's `prices` | spot excl. VAT |
| OMIE (HACS and official) | ES, PT | `today_hours` / `tomorrow_hours`, or the `omie.get_prices_for_date` action | spot excl. VAT |
| PVPC | ES | `price_00h` … | energy price excl. VAT |
| Octopus Energy | GB | the `*_current_day_rates` / `*_next_day_rates` events | full price (no fees added) |
| Amber Electric | AU | the `forecasts` attribute, sell price from `feed_in` | full price |

With "full price", AXOS adds no fees. The sell price comes from the source's export series. If there is none, sold power counts as 0.

The price source's currency must match Home Assistant's, because fees are entered in it. Otherwise AXOS does not plan and says why. Fees are stored with the currency they were entered in. If you change currency in Home Assistant, AXOS asks you to check and re-save the fees before it plans again. Stored costs are reset on a currency change instead of being mixed.

**Honest status:** the formats are built from each integration's source code and tested against it, not against real installations in those countries. In Sweden, Nord Pool has been tried for real. The other sources need a user who tries them before they are called tested.

## Installation

1. In HACS, add `https://github.com/753mhz-source/Axos-Energy` as a custom repository (type: Integration), install AXOS Energy and restart Home Assistant. (Newer Home Assistant versions can also add it from *Settings > Marketplace > Add from link*.) Without HACS: download `axos_energy.zip` from the latest release and unpack it into `config/custom_components/axos_energy`.
2. *Settings > Devices & services > Add integration > AXOS Energy* and follow the wizard: inverter, sensors, battery, main fuse, peak fee and fees. Each page has at most five questions and shows how many steps remain. AXOS has guessed most of it, so usually you just check and press Submit.
3. Read the last page of the wizard ("Done – read this"). Run in shadow mode for a week.
4. Under *Configure* there is a menu with short sections: fees, sold power and wear, battery, inverter (only for brands where several can exist), main fuse, peak fee, solar, car and charger, charging rules, times, solar and cheap power, charging current, more cars, comparison and notifications. Changes are saved when you choose *Save and close*.

After a day a notification, **Check after installation**, tells you what looks right and what you should check. The wizard, Configure and the notifications are available in Swedish and English and follow the language in your Home Assistant profile (other languages get English).

The defaults are cautious. If you want to read the fees from your electricity bill, there is a ready-made helper in [docs/FAKTURA-PROMPT.md](docs/FAKTURA-PROMPT.md) (Swedish).

## The first week: run in shadow mode

The "Control the battery" switch is off when AXOS is installed. AXOS then plans and shows the plan, and the inverter behaves as usual. We recommend about a week like that: AXOS learns your house, your solar and your battery, and you can compare the plan with what actually happens. If you switch control on earlier, you get a reminder of the recommendation.

After a day you get a notification, **Check after installation**, that tells you what looks right and what to check: a battery level that never changes or lies outside 0–100 %, house power that is always 0 or seems to be in W although the unit says kW, solar in the middle of the night and missing electricity prices. It comes once.

### What AXOS learns in shadow mode, and when it controls

This is the complete list, and it is tested (`tests/test_shadow_learning.py`):

| What AXOS learns | In shadow mode (control off) | When AXOS controls |
|---|---|---|
| **Your consumption** (patterns by time of day and weekday) | Yes. Read from Home Assistant's own statistics, also backwards in time. | Yes, the same. |
| **Solar** (forecast against what the panels actually gave) | Yes, with a solar forecast and a sensor for solar production. | Yes, the same. |
| **Battery capacity and health** | Yes, with the energy counters for charged and discharged energy plus the battery level (AXOS finds them itself or you point them out). A measurement is made when the level has changed at least 30 percentage points, or when several windows of at least 20 points in the same direction add up to 30 (so even a battery that only cycles between 40 and 60 % gets measured), whoever controls the battery. After three measurements the plan uses the measured value. | Yes, the same. |
| **The car's charging profile** | Yes, with the charger's power sensor. AXOS sees what the car actually draws. | Yes. The learned charging threshold is also used in control. |
| **The battery's maximum power** | The starting value applies (what you entered or what was fetched). Maximum power is measured during grid charges that AXOS requests itself, and those happen when AXOS controls. `max_power_settled` therefore stays `false` in shadow mode. | Yes. AXOS tries higher in 5 % steps during grid charges. If the plan does not want full power (common in a winter with flat prices), AXOS does a short test charge at most once a day, below 65 % and never with more energy than the plan wanted to buy in that block anyway. If charging is lowered by the peak fee or the fuse, nothing is learned. AXOS lowers immediately if the battery delivers less, and tries higher again after a week. After a clear drop (for example a very cold night with the battery in a cold space) AXOS tries again the next day, then weekly. The plan uses the power the battery has proven it delivers, so an attempt upwards only affects control. AXOS expects the battery to get a little less than the inverter takes from the grid (the conversion loss, often 3–6 %) and learns the real loss. |
| **Efficiency** (losses when charging and discharging) | Yes, from the energy counters, whoever controls the battery. AXOS waits for a full cycle (at least three quarters of the capacity in and out, with the battery level back near where it started) and calculates the loss. After five such cycles, often 1–3 weeks, the plan starts using the measured value. Until then 95 % in and 95 % out applies. | Yes, the same. |
| **Electricity prices** | Fetched fresh every day. | The same. |
| **How well the inverter follows commands** | Shown when AXOS controls, because that is when AXOS sends commands. | Visible straight away: the sensors show what AXOS asked for and what the inverter does, and AXOS alerts if the inverter stops responding. |

### Everything AXOS learns is visible

Our principle: **everything AXOS learns about your installation is shown to you.** It is in three places:

1. **The dashboard card "What AXOS has learned about your installation"** shows every value in plain text, including the individual measurements (the latest five of each kind).
2. **`sensor.axos_inlarda_varden`** has all values as attributes:
   - battery capacity with every measurement (time, kWh, warm or cold weather),
   - efficiency with every measurement,
   - maximum power: what the plan uses, what the battery last managed, the conversion loss, when the next attempt upwards happens and the latest test charge,
   - whether maximum power is measured or a starting value,
   - the car's charging sessions and profiles,
   - solar learning (how much AXOS corrects the forecast and how confident it is),
   - the consumption data,
   - AXOS's own bookkeeping (which notifications have been sent).

   The sensor shows the latest 20 measurements of each kind and always the total count.
3. **The files AXOS saves** are in Home Assistant's `.storage` and are plain readable text:
   - `axos_energy_model_<id>`: battery capacity, efficiency, maximum power, the car's charging sessions and AXOS's bookkeeping of notifications. All of it is shown on the sensor above.
   - `axos_solar_state.json`: the solar history (forecast against real production, up to a year). Shown as count, quality and correction on the sensor.
   - `axos_energy_comparison_<id>`: the comparison's counters. Shown in the comparison card and on `sensor.axos_jamforelse`.
   - `axos_energy_ev_charger_<id>`: that AXOS has paused the charger, so it is switched back on after a restart.
   - `axos_energy_driver_<id>`: the inverter's original discharge limit, so AXOS can restore it.
   - `axos_energy_feedback`: that the installation notification has already been shown.

   AXOS calculates consumption from Home Assistant's own statistics every time, so it stays where it always was.

The promise is tested: `tests/test_learned_visible.py` fails if AXOS would save a new kind of learned data in the model file that the sensor does not show.

About efficiency: the measured value is what the counters show, i.e. **the real loss for your economy**, including the battery's own consumption. It can therefore be a little lower than the manufacturer's data sheet, which measures under ideal conditions. AXOS discards physically impossible measurements and keeps the value the plan gets within ten percentage points of 95 % each way (at most 99.5 %). Capacity measurement and the comparison between systems use the same value as the plan, so everything calculates the same way.

In practice: the plan in shadow mode uses the starting value for maximum power, so a low starting value gives a slightly more cautious plan. A week in shadow mode shows that the plans are reasonable. How your inverter reacts you see the first time you switch control on, so preferably do that in daytime and watch the first grid charge.

## Dashboard

**AXOS in the sidebar:** after installation there is "AXOS" in Home Assistant's sidebar. It has five tabs (Live, Energy, Strategy, Control and More) with a floating menu at the bottom, and shows:
- electricity price with the plan,
- the battery,
- economy per day, week, month and year,
- the strategy comparison,
- weather,
- a monthly summary.

**Nothing needs to be installed from HACS.** The cards ship with AXOS (`axos-tile-card`, `axos-graph-card` and `axos-style-card`). Charts are drawn with ApexCharts 3.50 (MIT license), which ships with the integration. The chart CSS comes from apexcharts-card 2.1.2 (MIT license), so they look the same. If the big dashboard cannot be built, AXOS shows a simpler one instead.

The dashboard is built when you open it, with your sensors filled in. Nothing needs to be pasted, and it cannot be edited (make your own as below if you want changes). AXOS itself calculates power and today's energy (solar, house, bought, sold, charged, discharged, grid cost and export income) as its own sensors, so the dashboard works whatever your inverter brand. AXOS learns the battery's sign (charging or discharging) from how the battery level changes. The dashboard is switched off under **Configure → Notifications → Show AXOS in the sidebar**.

**Languages:** the cards and the dashboard exist in all languages Home Assistant has (64) and follow the language in your Home Assistant profile. Dates and numbers are written your language's way. The flag at the top right of the AXOS header switches between two languages: yours and English. If you use English in Home Assistant, the second language becomes your country's language (according to **Settings → System → General → Country**), if it exists; otherwise only English is shown. Headings, buttons, status words and key figures are translated into all languages. Longer explanatory sentences exist in Swedish and English, and are shown in English in other languages. The wizard, Configure and the notifications are in Swedish and English (other languages get English). Texts that AXOS writes itself in the sensors, for example why AXOS does something, are in Swedish. Translations are made with AI and not reviewed by native speakers. Corrections are welcome on GitHub.

A ready-made dashboard is also in `dashboard/axos-dashboard.yaml`. It uses Home Assistant's own cards and works straight after installation.

1. Go to **Settings → Dashboards → Add dashboard** and create an empty dashboard.
2. Open it, press **⋮ → Edit**, then **⋮ → Raw configuration editor**.
3. Select everything, paste the contents of `axos-dashboard.yaml` and press **Save**.

The dashboard shows what AXOS is doing right now, the plan, EV charging (all cars, levels and controls), the comparison and what AXOS has learned about your installation. **You choose what is shown**: at the bottom there is the card "Customize what is shown" with a switch per card and per car button. Everything is on from the start. The choices only affect what the dashboard shows; AXOS plans and controls the same either way. (The switches are also on the AXOS device under Configuration.)

The entity names in the file (`sensor.axos_batteriplan` and so on) assume the device is called "AXOS". If you renamed an entity, change the same name in the file. The "Which car is charging" control appears when you have more than one car.

### AXOS's own cards

AXOS has its own dashboard cards that ship with the integration, so nothing needs to be installed from HACS. A ready-made dashboard with the cards is in `dashboard/axos-kort.yaml`. It has five tabs (LIVE, ENERGY, AXOS, CONTROL and MORE) and shows:
- the house and today's key figures,
- history,
- what AXOS is doing now and the plan,
- electricity price and grid flow,
- the comparison and what AXOS has learned,
- a menu at the bottom.

Replace the sensor names in the house card with your own. The cards read AXOS's sensors and show "–" when a value is missing.

| Card | Shows |
|---|---|
| `custom:axos-header-card` | Logo, tab name, whether AXOS controls or is in shadow mode, weather and clock |
| `custom:axos-flow-card` | Solar, house, battery and grid right now |
| `custom:axos-now-card` | What AXOS is doing, why, the price and the next change |
| `custom:axos-plan-card` | The plan as a time list with the battery level after each period |
| `custom:axos-chart-card` | Price, grid charging and battery level in the plan |
| `custom:axos-comparison-card` | The comparison between systems |
| `custom:axos-learned-card` | The most important things AXOS has learned |
| `custom:axos-nav-card` | The menu at the bottom |
| `custom:axos-kpi-card` | Produced and consumed today, battery level and own solar share |
| `custom:axos-energy-card` | Production and consumption as bars: Day (per hour), Week and Month (per day) |
| `custom:axos-soc-card` | Battery level back in time |
| `custom:axos-power-card` | The house's power (and solar's) over the last hours |
| `custom:axos-feedback-card` | Questions and ideas: opens a ready-made issue on GitHub |

The history cards read Home Assistant's own statistics for the sensors you specify (the same statistics the energy panel uses). Power in W or kW is converted to kWh. Own solar share is the part of the house's consumption that came from your own solar (produced minus sold).

## Comparison with other systems (for example EMHASS)

Once a minute AXOS calculates what your house would have cost with four different battery strategies, all on **the same house, the same prices and the same battery model**, each with its own virtual battery:

| System | What it does |
|---|---|
| No battery | Just the solar panels |
| Self Use | The battery covers the house's own consumption (the inverter's normal mode) |
| AXOS | Follows AXOS's plan, with the same rules as the control |
| Other system | Optional, e.g. EMHASS: follows the battery power in a sensor you point out |

The result is shown in the dashboard (today, 7 days, 30 days and since start) and is available as `sensor.axos_jamforelse`. The cost is bought power minus sold power plus battery wear, **adjusted for how full the battery is** when the period ends. A kWh left in the battery is valued at 80 % of the average price, so a system that saved power for later gets fair credit for it.

**Actual outcome.** Below the systems, the card also shows what your electricity actually cost according to the meter and the battery, valued the same way (same prices, same wear, same value for what is left in the battery). It does not compete: it is the real-world check of the control that is actually running. If AXOS controls your battery, the actual outcome and the simulated AXOS should land close to each other. The actual outcome row can be renamed under Configure → Comparison, for example to the name of the control that is running.

**Starting over.** The button *Reset comparison* on the AXOS device (or the link at the bottom of the comparison card) clears the comparison so that all systems start over from the battery's level right now. It asks "Are you sure?" first. What AXOS has learned (capacity, efficiency, power) is not affected.

**EMHASS is found automatically.** If EMHASS is in your Home Assistant (AXOS looks for its battery sensor `sensor.p_batt_forecast`), it is included in the comparison straight away. To compare with another system, or if you renamed the EMHASS sensor: *Settings → Devices & services → AXOS → Configure* and fill in "Comparison: other system" (the sensor with the system's battery power, a name, and whether a positive value means discharging, as with EMHASS). The sensor may be in W or kW.

**How we calculate, openly and fairly:**
- The other system follows the battery power in its sensor, the value an automation would read. If the value is old, the system's own schedule (`battery_scheduled_power`) for that moment is used. If neither exists, AXOS waits for the next fresh value.
- The other system is counted in the minutes where it has a fresh value, and then **all systems are compared over exactly the same minutes**. A gap on the other system's side therefore affects no side. The card shows how many hours were counted.
- All systems get the same house, the same prices and the same battery (size, power, efficiency and wear). It is tested: if the other system does exactly what Self Use does, it gets exactly the same cost, and if it is better than AXOS it wins in the table.
- Equal results give equal placing, and the dashboard says "too early for conclusions" for the first days.

**This is a simulation.** It shows what each strategy would have given under the same conditions. That is why it can be compared fairly, even when AXOS is in shadow mode. The row for another system shows what its battery plan would have given **if the battery had been allowed to follow it**. The system is judged on the battery power it publishes. If it also controls other things, such as a heat pump or a car, that part counts separately.

## Solar

The default is Forecast.Solar (https://www.home-assistant.io/integrations/forecast_solar/). Under AXOS → Configure you can choose **Open-Meteo** (https://open-meteo.com/) or **the average of both** instead. Open-Meteo uses the same panel parameters as Forecast.Solar: tilt, direction (0 = north, 90 = east, 180 = south, 270 = west) and peak power in kWp. If you leave kWp at 0, AXOS reads the values from your Forecast.Solar setup, including several panel groups. The inverter's maximum power caps the forecast, and losses (default 14 %) and panel temperature are included. With both sources chosen, one is the backup for the other. AXOS then learns how your installation actually produces compared with the forecast, whatever the source.

Open-Meteo is free for non-commercial use and requires attribution: weather data from Open-Meteo.com (CC BY 4.0).

## The battery

See [What AXOS does](#2-the-battery) for what the plan accounts for. In practice:

- **Speed near full:** the battery takes less power as it gets full. AXOS measures how much in two zones (78–90 % and 90–100 %) and the plan accounts for it.
- **Capacity:** enter the usable capacity from the battery's data sheet. That value is the yardstick for the battery's health (100 % = what you enter). The plan uses it until AXOS has measured the capacity itself (three measurements), then always the measured value.
- **Minimum and maximum level** are set in the wizard. AXOS stays within them.
- **Max charge power** can be 0 (auto): AXOS then starts at a cautious value and works its way up to the battery's real limit when AXOS controls. In shadow mode the starting value applies.
- **Freeze the battery during certain hours** and **Protect the battery while the car charges** are under *Configure*.
- **Sensors:** AXOS finds the battery's power, total charged and discharged energy and temperature itself. You can choose them yourself under *Configure*. With the energy counters AXOS measures capacity, and until then the entered value applies.

## Peak fee: shaving power peaks

If your grid company has a peak fee, i.e. a fee per kW for the month's highest hours, AXOS can keep the peaks down. Switch it on in the wizard's **Peak fee** chapter (or under *Configure*) and fill in your grid company's rules:

| Setting | Example | What it means |
| --- | --- | --- |
| Price per kW and month | 81.25 SEK | What is on the grid bill, including VAT. |
| High-season months and price other months | Nov–Mar, 0 | The price applies in high season. Other months the second price applies (0 = no fee then). |
| Number of peaks in the average | 3 | The fee is based on the average of this many of the month's highest peaks. |
| At most one peak per day | on | The peaks must come from different days. |
| Weekdays only, hours | weekdays 07–19 | Only these hours count. Public holidays are treated as weekdays, which never makes it more expensive. |
| Share counted 22–06 | 0.5 | Some grid companies only count part of the night. 1 = all. |
| Measurement period | hour | Average power per hour (most common) or per quarter. |
| Own maximum level | 5 kW | Optional. AXOS leaves peaks up to this level alone and saves the battery for what goes above. |
| Grid power | sensor | Optional. Without it, the sum of the power per phase is used (under main fuse and phases). |

**How AXOS thinks.** Only a peak that ends up among the month's N highest costs anything. Everything below the lowest of them (the threshold) is free. A day that has already become expensive counts as only one of N, so it still pays off to keep the other days down. AXOS does three things:

1. **Keeps track** of the grid's average power every hour and saves the month's peaks, also across restarts. At the start of the month there is no threshold, so the first peaks count in full.
2. **Plans** so that every kW above the day's limit costs the price divided by the number of peaks. The plan weighs that against the electricity price: the battery is saved for the afternoon peak, and grid charging and EV charging are moved to hours that do not count or kept below the limit.
3. **Guards in real time.** Every minute AXOS calculates how much the grid may take for the rest of the hour without the peak getting higher than planned. Grid charging is lowered, and if the house alone takes more than that, the battery helps. The main fuse always comes first.

The **AXOS Power peaks** sensor shows the average of the month's peaks, the peaks with times, the threshold, the fee so far, the current limit and today's planned peak. The dashboard has its own card for it, and everything can be changed under *Configure* if the grid company changes its rules. When you update from an older version, AXOS shows a notification once about where the peak fee is set.

**Limitations.** Without *Charging current to the charger*, the charger is only switched on and off, so an ongoing EV charge outside the plan is not stopped by the real-time guard. With charging current on, the car's current is lowered as the hour's limit approaches. If several days in the same plan exceed the threshold, the plan calculates cautiously. The peak fee is tested in simulation and with tests, but not against a real grid bill yet.

## Safety: what happens when something goes wrong

AXOS is built so that a failure leads to the inverter's usual mode.

- **Shadow mode by default.** Control starts when you switch it on.
- **Old plan:** if the plan gets older than 20 minutes, AXOS releases the inverter to normal mode.
- **The inverter does not respond:** after three failures in a row AXOS pauses control, alerts and releases the inverter to normal mode. If several attempts are needed, AXOS tries again every five minutes until it succeeds, and then takes control back by itself.
- **The inverter does not do what it was told:** 45 seconds after every write, AXOS compares what the inverter is actually set to with what AXOS wrote (this costs no extra writes). If the command did not stick it is shown as an error, and after three rounds in a row AXOS releases the inverter and tries again later. FoxESS Cloud is read back straight after every change.
- **Broken measurements** ("unavailable", NaN, unreasonably large or negative numbers) count as missing. AXOS always writes values within what the inverter allows.
- **Tomorrow's prices are late:** AXOS plans as far as the prices reach and extends the plan when they arrive.
- **You switch control off** or restart AXOS: the inverter is released to normal mode and a paused charger is switched on. If the release does not get through, or the inverter ignores it, AXOS tries again until it is confirmed. If control was on before a restart, AXOS takes it back by itself once the inverter and the plan are ready (up to 15 minutes).
- **Home Assistant is down:** FoxESS keeps its last mode until Home Assistant comes back, and then AXOS takes over again. In the simulations such an outage costs at most 3 SEK extra per day. Huawei, SolarEdge and SolaX get commands with a time limit and revert by themselves.
- **Minimum level:** the battery draws a little power itself (control electronics, heating) that does not go through the inverter. AXOS measures it and tops up in time, and if the battery still ends up below the minimum level it is charged up immediately.
- **Main fuse:** AXOS follows the house's load and lowers battery charging before the fuse is overloaded, and lets the battery help the house when no charging fits.
  - With current or power per phase (Configure; AXOS suggests FoxESS's own sensors) every phase is protected; otherwise AXOS uses the house's total power.
  - The guard reacts as soon as the load changes. A reduction always goes straight to the inverter, and charge power is always rounded down.
  - If the measurements disappear, the last limit stays and you get a notification after an hour. If only some phases are visible, or there are no measurements at all at startup, AXOS does not charge from the grid until the house is visible.
  - Brands that cannot control charge power only charge when the full power fits.
- **The battery does not charge despite the command:** if AXOS has ordered grid charging for half an hour in total but the battery level stays still, you get an alert. Common causes are that the inverter's remote control or work mode is not enabled, an alarm in the inverter, or a battery too cold to accept charge.
- **Something else changes the inverter** (the app, the cloud, an automation or another control system): after three changes within an hour, AXOS writes at most every fifteen minutes and tells you, so two systems do not fight over the inverter.
- **Sell to the grid (Feed-in First)** is only switched on once the inverter has confirmed that the battery's minimum level is at the current level, so the battery is not drained to the grid.
- **The inverter's memory:** AXOS only writes when something should change, and never the same thing more often than once a minute. A normal day is about 18 writes with FoxESS (4–28 depending on brand, see [docs/MARKEN.md](docs/MARKEN.md)).
- **Your own settings** that AXOS changes (for example the discharge limit or reserve level on some brands) are saved before they are changed and restored when control is switched off, also after a restart.
- **The right inverter:** AXOS only controls entities from the chosen integration and the same device. If there are two inverters of the same brand, AXOS refuses to control until you choose one under Configure → Inverter, and a chosen inverter that disappears is never replaced by another.
- **The charger and the main fuse** (with *Charging current to the charger*): the car and the battery share the same margin, per phase, and the car's current is reserved first.
  - AXOS distinguishes between what it wants, what it has sent and what the charger has proven.
  - When something is unknown, AXOS never assumes power has been freed.
  - If the car's minimum current does not fit, charging is paused, even when the plan is old.
  - The charger is only switched back on when it is at minimum current and the fuse has had room for three minutes.
  - All paths that switch the charger on go through the same check.
- **API keys** are stored in Home Assistant's own configuration.

## Tested with

An honest list of what has been tried. If you have another installation, please get in touch.

| Inverter | Connection | Battery | What is tested |
|---|---|---|---|
| FoxESS | Modbus (`foxess_modbus`) | 15.6 kWh | The battery has been controlled by AXOS's own optimizer since September 2026 (first by its predecessor, by AXOS itself since December 2026). See "Confirmed on real hardware" below. |
| FoxESS H3 | FoxESS Cloud | approx. 16.6 kWh | Night charging and hold with an earlier version. The current version has not been tried there yet. |
| Charger (Easee and others) | Switch, and optionally charging current | – | EV charging and charging current are tested in simulation and with independent tests of pause, restart, ignored commands and phases. **Not tried with a real car and charger yet.** |
| Huawei, Sungrow, SolarEdge, GoodWe, SolaX, Deye/Sunsynk, Victron, Enphase, Tesla Powerwall, sonnen, GivEnergy | Each integration in Home Assistant | – | Built in 3.4.0 from the integrations' source code, fixed in 3.4.1 and 3.6.1 after independent tests, and tested against mock devices with 30 random days per brand. **Not tried on a real installation yet.** See [docs/MARKEN.md](docs/MARKEN.md). |

**Confirmed on real hardware (FoxESS via Modbus):**
- grid charging: the inverter switches to Force Charge with the requested power,
- saving the battery: Self Use with the minimum level at the current level,
- the plan charges on the cheapest quarters, and skips charging when the price difference does not cover losses and wear,
- control switches itself back on after a restart,
- maximum power learning climbs upwards (7.5 → 7.9 kW the first night),
- the safety net charges the battery up when it has fallen below the minimum level (from 6 % to 10 %).

Next to confirm: operation over a longer time, and the fuse guard at high load on one phase.

**Tested in simulation and with mock devices (the full suite, over 1,450 tests, plus an independent tester's suites run against every version):**
- **Whole-day simulator.** Runs full days with the real planner and control across:
  - different price curves (Swedish, flat, negative, spiky, rising),
  - different weather (perfect, overcast, a forecast that misses in both directions, completely dark),
  - seasons, and houses and batteries of different sizes,
  - outages in planning, late prices for tomorrow, inverters that stop responding and come back, and Home Assistant down for hours.
- **Minute-by-minute simulation** with real inverter and battery physics, for twelve invented batteries from 5 to 20 kWh:
  - conversion loss and start-up time,
  - batteries that slow down towards full (smoothly or in steps), cold and noise,
  - battery levels that lag or jump,
  - commands that arrive several minutes late via the cloud, rejected writes, batteries that wake up slowly,
  - sensors that get stuck, and an inverter that accepts commands but never charges.
- **"Chaos monkey".** Gives every sensor random values and checks that Home Assistant always gets an orderly answer and that everything written stays within allowed limits.
- **What the tests require**, among other things:
  - a simulated winter day with price spikes saves more than 10 SEK compared with plain Self Use,
  - a safety floor: on days where there is little or nothing to gain (for example flat prices), AXOS may never end up more than 1 SEK worse than plain Self Use when the solar forecast is right,
  - even with a wrong solar forecast, the worst simulated day may cost at most 6 SEK more than Self Use, and on average AXOS must still save (or cost at most 1 SEK).

It is a model, and real installations can differ.

**Lesson from the first real run:** the inverter takes more from the grid than the battery gets. AXOS asked for 7.5 kW and the battery got 7.14 kW, about 5 % conversion loss. The simulation used the same power on both sides, so maximum power learning interpreted the loss as the battery having reached its limit, and the limit started to drop. It was noticed within minutes and fixed in 2.3.5: learning now accounts for the loss, learns the real loss, and the tests include exactly that case. That is the reason for the advice: start in shadow mode, and watch the first grid charge when you switch control on.

**Lesson from the first charge to 100 %:** when a battery approaches full it slows charging itself, in the cold already below 90 %. Learning took the slowdown for a limit and lowered the limit from 7.9 to 3.9 kW. Now AXOS only learns below 78 % battery level, lowers only when two measurements in a row show the same limit, and recognizes slowdown (power falling while the level rises). The tests include that night and twelve invented batteries that behave differently.

**Lesson from the first restart with a security update:** a capacity measurement came out at 30.53 kWh for a 16 kWh battery, because the energy counter jumped while Home Assistant restarted. Now the measurement window starts over after a restart, and a measurement that deviates more than 25 % from the earlier ones is discarded (three in agreement in a row are followed, so an old battery is still found).

**Next to try:** the overload guard against real phase sensors (tested in simulation and with mock sensors), brands other than FoxESS (the generic driver is tested against mock hardware), several batteries or inverters, price sources outside Sweden, EV charging with a real car and charger, and Open-Meteo and the official Nord Pool integration against the real services.

**Supported today:**
- one charger and one car at a time (several cars can share the charger),
- the charger is controlled with on/off, and optionally with charging current,
- the home battery is assumed to be three-phase and draw equally from all phases,
- Sweden is tried for real; other countries in simulation (see [Countries and price sources](#countries-and-price-sources)),
- solar surplus for the car is based on the forecast,
- during a Home Assistant outage the inverter keeps its last mode.

## EV charging in detail

AXOS plans the car's charging on the cheapest quarters so the car is ready in time, and the home battery is used for the house.

The simplest way:
- **With a level sensor.** Give AXOS the car's battery level (sensor) and battery size under Configure, and AXOS calculates the need itself.
- **Every day.** Choose a default target ("Car's default target", e.g. 80 %) and a ready time ("Car must be ready", e.g. 07:00).
- **Once.** If the car needs to be extra full one time, e.g. 100 % by 16:00 tomorrow, set "Car's one-off target" and "ready by". It applies once.
- **Without a level sensor.** Enter "Car needs to charge" in kWh by hand.

If the need is 0, AXOS leaves the charger alone. If you want AXOS to also switch the charger on and off, choose the charger's on/off switch under Configure and switch on "Control EV charging". If AXOS has switched charging off to wait for cheaper quarters, it always switches it back on when control is released, the plan gets old or the need is met. If you have a sensor for the charger's power, AXOS counts down the need itself while the car charges. The charger is controlled with on/off, and optionally with charging current (see below).

### The car always gets charged (safety rules)

- AXOS **delays** charging only when it is sure the car will still be ready in time. At the slightest uncertainty (the plan is missing or old, the charger does not respond, the car's level is unknown) AXOS lets go, and the charger charges as it always has.
- AXOS **lets an ongoing charge continue.** The goal is a minimum level by the ready time. The car and the charger decide where charging ends. The margin (30 min) applies when AXOS starts. If you unplug earlier or leave later than planned, charging continues as usual.
- **Home in the middle of the day with a low battery and leaving in two hours?** If the time is just enough, AXOS charges immediately. You can also switch on **"Charge the car now"** (released automatically after 12 hours or when the target is reached).
- **Minimum level:** "Car's minimum level (charged immediately)" (default 30 %, 0 = off). If the car's level is below it, AXOS charges immediately, regardless of price. Requires that AXOS sees the car's level.
- **Home at 18:00 when power is expensive and leaving at 07:00?** AXOS waits for cheaper quarters as long as the car can be ready with good margin.
- **Status is always visible:** the "EV charging" and "EV charging problem" (on/off) sensors show for example *CAR NOT CHARGING*, *NO CHARGING PLANNED BY AXOS* or *WARNING: CAR WILL NOT BE FULL IN TIME*, and you get a notification in Home Assistant (and, with "Push notification" chosen in Configure, a push to your phone).
- **The switch disappears during a pause:** if the charger's switch becomes unavailable in Home Assistant while AXOS has paused charging, AXOS switches it on as soon as it comes back. AXOS alerts (*CHARGER DISAPPEARED DURING PAUSE*) and is more cautious for 14 days afterwards (requires 3 hours of margin instead of 45 minutes). The charger's own app can always start charging.
- **Power cuts and Home Assistant down:** when AXOS starts again it releases a paused charge.
- **Plugged-in car:** with a sensor for the charger's power, AXOS can tell "the car is waiting for cheap power" from "the car is not connected".
- Push notifications: choose your notify service (e.g. `notify.mobile_app_your_phone`) under Configure.
- **One charger and one car at a time.** Several cars can share the charger (see below).

### The car's battery level

Most car brands have an integration in Home Assistant, most of them via HACS:
- Tesla (Tesla Fleet, Teslemetry, Tessie),
- Volvo, Polestar,
- Renault and Nissan Leaf,
- Kia/Hyundai/Genesis (Kia Connect / Hyundai Bluelink),
- BMW/Mini, Mercedes-Benz,
- the Volkswagen group (We Connect ID),
- Ford (FordPass).

Search for your brand under *Add integration* and in HACS, and choose the battery level sensor in percent. On Kia and Hyundai it is called *EV Battery Level* (*Car Battery Level* is the 12 V battery). The car integrations are waiting for their first trial with AXOS.

### Finding the charger's power sensor

Open *Settings > Devices & services*, click your charger and look under *Sensors* for one that shows W or kW and changes when the car charges. If the charger has no power measurement, a smart plug with power measurement between the wall socket and the charger works.

### EV charging: your own preferences

Everything below is set under AXOS → Configure. The preferences are **soft**: the car must always be ready in time, so if forbidden hours are needed to reach the target they are used anyway, and AXOS says so in the car's status. The car's minimum level and "Charge the car now" always come first.

- **Maximum price:** AXOS charges when the full electricity price (what you pay, as in the plan) is at or below your value per kWh. 0 = no limit.
- **Time window:** charge within a window, for example 22:00–06:00. Windows across midnight work.
- **Ready time on weekends:** a different ready time when it falls on Saturday or Sunday.
- **Extra margin:** AXOS aims to be done this many minutes before the ready time (default 30).
- **One continuous block:** AXOS starts charging once and lets it run in one go, for cars that prefer to charge without interruptions.
- Target in percent, ready time, minimum level, one-off target and "Charge the car now" are their own controls and fields on the AXOS device.

**The home battery belongs to the house.** The plan lets the home battery cover the house's own load, and the car is charged from grid and solar. Leave "Protect the battery while the car charges" on (default): AXOS then freezes the battery even when the car charges outside the plan, for example with the charger's own app. This requires the charger's power to be visible as a sensor in Home Assistant.

### Several cars, solar surplus and extra charging

- **Several cars on one charger:** fill in car 2–4 (name, battery, charging power and level sensor). The "Which car is charging" control then appears on the AXOS device, and AXOS uses the selected car's battery, charging power and level. You choose the car yourself when you plug it in. Target, ready time and minimum level are shared.
- **Prefer charging on solar surplus:** AXOS places charging on quarters where, according to the forecast, solar gives at least your value in kW above the house's load. If the car needs more time to be ready, AXOS charges on other quarters too.
- **Stop charging when the car has reached its target:** AXOS stops when it has seen the car's level change during a charge (so it knows the sensor is alive), the level is fresh and the target is reached. It requires the charger's power sensor and the car's battery level. If anything is uncertain, the car charges as usual until it is full by itself.
- **Charging current to the charger** (optional, Configure → Charging current to the charger): AXOS sets how many amperes the car charges with.
  - **How the current is controlled:** it is lowered immediately when the main fuse or the hour's peak limit requires it, raised at most once a minute, and follows solar surplus if the car should charge on solar. Never above the charger's maximum current and never below the car's minimum (often 6 A).
  - **If the minimum current does not fit**, charging is paused. The pause comes before the plan, even when the plan is old. The charger is only switched back on when the minimum current has fit with margin for three minutes and the charger shows minimum current. Without fuse measurements the car only charges at minimum current.
  - **The battery and the car share the margin** under the main fuse, per phase: the car's current is reserved first (a single-phase car is counted on the most loaded phase) and the battery charges with what is left.
  - **Only what is confirmed counts:** the budget uses the current the charger shows, not what AXOS sent, and after a reduction the old current for two minutes. A stop only counts once the switch shows off and the car's power meter shows it has stopped charging (or the switch has shown off for two minutes). If the charger does not obey, AXOS writes again, and if it ignores a reduction several times, charging is paused.
  - **Chargers:** with Easee the charger's dynamic limit is used, which releases by itself after 15 minutes if AXOS stops responding. Other chargers: choose the number entity for the charging current. When control is switched off, the charger gets full current again.
  - **Status:** tested in simulation and with independent tests, but not yet against a real charger.
- **Charge extra when power is cheap:** together with "stop at target". When the full price is below your limit (0 means free or negative power), AXOS keeps charging up to your extra level and pauses again when the price rises. It can mean a few more on/off switches during the night.

## Tests, diagnostics and contributing

| Folder | Contents |
|---|---|
| `custom_components/axos_energy/core/` | The planner, forecasts and learning as plain Python, independent of Home Assistant |
| `custom_components/axos_energy/drivers/` | Inverter drivers: FoxESS via Modbus, FoxESS Cloud, eleven more brands in `brands.py` and a generic one (via entities) |
| `custom_components/axos_energy/` | The integration: wizard, plan sensor, control, EV charging, diagnostics |
| `tests/` | Tests: `pip install -r requirements-dev.txt && python -m pytest tests`. Quick test (under a minute): `python -m pytest -m "not slow"`. The full suite with the long simulations: `AXOS_FULL=1 python -m pytest tests`. `tests/facit/` has the expected results for every test and exact simulation figures, and `python -m tests.golden check <facit>` compares against them. |
| `tests/stress/` | Independent stress tests that an outsider wrote against AXOS (targeted cases, random decisions, a simulated year of operation, brand tests). They run in our own suite, and only known and described limitations may fail. |
| `docs/` | Architecture, [brands](docs/MARKEN.md), [comparison with EMHASS](docs/AXOS-vs-EMHASS.md) and help reading fees from your bill |

**Questions and ideas:** the *Questions and ideas* card on the MORE tab opens a ready-made issue on GitHub (question, idea or bug) with the AXOS version filled in. You can also create an issue directly on GitHub.

**Help us get better on your installation.** AXOS guesses the sensors, and with other inverters the guess may need help. Open *Settings > Devices & services > AXOS Energy* and click **Download diagnostics**. The file is saved on your own computer, and you decide whether to attach it to an issue. It only contains the sensors' names, units and types.

To add support for another inverter, write a driver in `drivers/` that inherits `Driver` in `drivers/base.py`. Three functions are mandatory: charge from the grid, hold the level and return to normal mode. Selling solar surplus and limited discharge are optional. Contributions and issues are welcome.

## Our principle on comparisons

AXOS is free and open source, and so is EMHASS. We respect the work behind it. We want you to be able to choose what is best for your economy and your investment. Therefore:

- **Honest numbers.** The comparison uses real sensors and the same conditions for all systems, and the numbers are shown as they are. If another system is better for you, the table shows it. A written side-by-side comparison is in [docs/AXOS-vs-EMHASS.md](docs/AXOS-vs-EMHASS.md).
- **Everything is open.** The calculation rules are in this file and the code is in `core/comparison.py`. The dashboard card tells you which sensor is used and how many hours were counted.
- **We respect others' work.** EMHASS can give the same result as AXOS with the right settings. AXOS tries to adapt to your house by itself, and your numbers decide.
- **We compare with what you have.** If you have another system installed, AXOS includes it in the comparison.

## License and liability

Copyright © 2026 Joakim Höökvide. AGPL-3.0, see `LICENSE` (versions up to 4.0.0 were released under GPL-3.0). Anyone who distributes their own version, or lets others use a modified version over a network (for example as a cloud service), must share its full source code under the same license.

AXOS controls your inverter. Start in shadow mode, feel free to read the code, and use AXOS at your own risk. The software is provided as is, under AGPL-3.0.

---

AXOS is free and built in my spare time. Like it? Everything that comes in goes straight to my dentist bill. 🦷 [Support AXOS](https://ko-fi.com/axosenergy)

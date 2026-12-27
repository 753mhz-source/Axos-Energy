<p align="center"><img src="docs/assets/axos-logo.png" width="520" alt="AXOS – Adaptive Extended Operating System"></p>

# AXOS Energy (English)

*Den svenska README:n är huvudversionen: [README.md](README.md).*

**An open home energy system for Home Assistant.** AXOS looks at electricity prices, the solar forecast and how your house uses power, and controls your home battery: it buys when power is cheap, uses your own solar when it is there, and sells when it pays off. It also plans EV charging so the car is always ready in time, on the cheapest hours, without draining the home battery.

Built by Joakim Höökvide. Free and open source (GPL-3.0). Everything runs locally in your Home Assistant, with no account or cloud service from us. Built for Sweden: price areas SE1–SE4, Nord Pool prices and Swedish fees and energy tax.

> **Status: early version.** Most features are tested against simulated hardware. Control has run on a real FoxESS installation since December 2026 (and its predecessor HEOS since September 2026). Start in shadow mode.

## What AXOS does

**Solar**
- Solar forecast from Forecast.Solar, Open-Meteo or the average of both, corrected by what your panels actually produced (up to a year back).
- Own solar first; export when selling pays better than storing.

**Battery**
- An optimized plan for every 15-minute slot as far ahead as prices are known (MILP, solved locally with PuLP and HiGHS), recalculated every 15 minutes from the battery's real level.
- Four modes: normal (battery covers the house), hold (save the battery for expensive hours), charge from grid, and sell to grid.
- Full price model: spot price, VAT, retailer and grid fees, energy tax, and compensation for exported power. Battery wear and losses are included, so AXOS only cycles when it pays.
- Learns the battery: real capacity, efficiency and real maximum charge power.
- **Main-fuse protection:** follows the real house load, per phase when meter phase currents exist, and lowers grid charging immediately when, for example, the sauna turns on. *Tested in simulation; not yet confirmed under high single-phase load on a real installation.*
- **Capacity (peak) tariff:** tracks the month's peaks (number of peaks, one per day, time windows, night discount) and uses the battery to avoid new expensive peaks. *New in 3.2; tested in simulation only.*

**EV** *(tested in simulation and with mock devices; not yet with a real car and charger)*
- Charges on the cheapest slots to be ready by your deadline, with margin. Targets in percent, weekend deadlines, one-off targets, minimum level, max price, solar-only and more.
- Freezes the home battery while the car charges, so it is not emptied into the car.
- If anything is uncertain, AXOS releases the charger and it charges as usual; the fuse protection still applies.
- **Charging current (optional):** AXOS sets the charger's current in amperes so that car and home battery together stay under the main fuse and the peak limit, per phase. The car's current is reserved first; the battery charges with what is left. If even the car's minimum current doesn't fit, charging pauses, also with a stale plan, and the charger is only switched back on once it shows the minimum current. Only confirmed values count: the current the charger shows (not what AXOS sent), and a stop once the switch shows off and the car's meter shows no charging. Easee through its dynamic limit (released by itself after 15 minutes if AXOS stops answering), other chargers through a number entity. *New in 3.6, hardened in 3.6.1–3.6.6 after independent tests; not yet tried with a real charger.*

**Safety**
- Starts in **shadow mode**: AXOS plans and shows the plan, and only controls the inverter when you turn on *Styr batteriet* (Control battery).
- On errors AXOS releases the inverter to its normal mode, and keeps retrying the release until the inverter confirms it.
- Checks that the inverter actually carried out each command, and reports it if not. *New in 3.3.0; tested in simulation.*
- If the house load or phase measurements disappear, the last limit is kept and you are notified; with only some phases visible, or no measurements at startup, AXOS does not charge from the grid. Brands that cannot set the charge power only charge when full power fits under the fuse.
- Your own inverter settings that AXOS changes are saved first and restored when control is turned off, also after a restart.
- Never guesses which inverter to control: with two of the same brand, AXOS refuses until you choose one under Configure → The inverter, and it never uses another integration's entities.
- Writes to the inverter only when something must change (about 18 writes per day in simulation), to protect the inverter's memory.
- Resumes control by itself after a Home Assistant restart, if control was on before (confirmed on real hardware).

**Easy to set up**
- A guide with at most five questions per page; every field says whether it must be filled in or may be left empty.
- After the first day AXOS checks the sensors once and tells you what looks right and what to check (battery level that never changes, house power that looks like W in a kW sensor, solar at night, missing prices).
- An **AXOS dashboard appears in the sidebar** by itself, with your own sensors filled in. Five tabs (Live, Energy, Strategy, Control and More) with a floating menu, price and plan, battery, economy per day, week, month and year, strategy comparison, weather and a monthly summary. **Nothing needs to be installed from HACS:** the cards ship with AXOS, and the charts are drawn with ApexCharts 3.50 (MIT licence), also bundled. The chart CSS comes from apexcharts-card 2.1.2 (MIT licence), so the charts look the same.
- AXOS calculates power flows and today's energy itself (solar, house, bought, sold, charged, discharged, grid cost and export income) as its own sensors, so the dashboard works whatever the inverter brand. AXOS learns the battery's sign (charging or discharging) from how the battery level changes.
- **Every Home Assistant language (64):** the cards and the dashboard follow your Home Assistant profile language, with dates and numbers in your language's format. The flag switches between your language and English. If Home Assistant is set to English, the second language is your country's language (*Settings → System → General → Country*) when there is one, otherwise only English is shown. Headings, buttons, status words and key figures are translated into every language. Longer explanatory sentences exist in Swedish and English and are shown in English in the other languages. The setup guide, Configure and notifications are in Swedish and English (other languages get English). Texts AXOS writes about your system (reasons, news, battery measurements) are in Swedish. The translations were made with AI and have not been reviewed by native speakers. Corrections are welcome on GitHub.

**Compare with other systems**
- Every minute AXOS calculates what your house would have cost with AXOS, with another system such as EMHASS, with the inverter's Self Use mode, and without a battery, all with the same house, prices and battery. See [AXOS vs EMHASS](docs/AXOS-vs-EMHASS.md).

## Requirements

- Home Assistant
- A Nord Pool price sensor for your price area (the HACS integration `custom-components/nordpool`, or the official Nord Pool integration)
- A solar forecast (Forecast.Solar or Open-Meteo), optional but recommended
- A controllable inverter: **FoxESS via Modbus** (verified on real hardware) or **FoxESS Cloud**. Drivers for **Huawei, Sungrow, SolarEdge, GoodWe, SolaX, Deye/Sunsynk, Victron, Enphase, Tesla Powerwall, sonnen and GivEnergy** were added in 3.4.0, written from each Home Assistant integration's source code and tested against simulated devices. **They have not been tried on real hardware yet**; see [docs/MARKEN.md](docs/MARKEN.md) (Swedish). Other brands can use the generic driver if the inverter exposes a work-mode select in Home Assistant.
- For EV charging (optional): an on/off switch for the charger, ideally a charger power sensor and the car's battery level.

## Installation

1. *Settings → Marketplace → Add from link*, enter `753mhz-source/Axos-Energy` (type: Integration). Install AXOS Energy and restart Home Assistant.
2. *Settings → Devices & services → Add integration → AXOS Energy* and follow the guide: inverter, sensors, battery, main fuse, capacity tariff and fees. Every page has at most five questions and shows how many steps are left. Later changes are made under *Configure*, a menu of short sections saved with *Save and close*.
3. Run in shadow mode for about a week, then turn on *Styr batteriet*. After one day AXOS sends a post-install check telling you what looks right and what to check.

The setup guide, Configure and the key notifications are in English and Swedish and follow your Home Assistant profile language (other languages get English). The cards and the dashboard are available in every Home Assistant language. Texts AXOS writes about your system (reasons, news, battery measurements) are in Swedish.

## Tested with

| Inverter | Connection | Battery | Status |
|---|---|---|---|
| FoxESS | Modbus (`foxess_modbus`) | 15.6 kWh | Controlled since December 2026: grid charging, hold, cheapest-slot planning, auto-resume after restart, max-power learning, low-level safety net |
| FoxESS H3 | FoxESS Cloud | about 16.6 kWh | Night charging and hold with an earlier version |
| Huawei, Sungrow, SolarEdge, GoodWe, SolaX, Deye/Sunsynk, Victron, Enphase, Tesla Powerwall, sonnen, GivEnergy | Their own integrations | – | Drivers written from the integrations' source code and tested with simulated devices; not yet on real hardware. Testers wanted. |
| EV charger (Easee and others) | Switch, optionally charging current | – | Tested in simulation and with independent tests of pauses, restarts, ignored commands and phases; not yet with a real car and charger |

Over 1,450 automated tests plus an independent tester's suites run against every version, including a minute-by-minute simulation with realistic inverter and battery physics, and external stress tests. Simulation is a model; real installations can differ.

## Support

AXOS is free and built in my spare time. If you like it: [ko-fi.com/axosenergy](https://ko-fi.com/axosenergy). Issues and contributions are welcome.

## License

Copyright © 2026 Joakim Höökvide. GPL-3.0, see `LICENSE`. AXOS controls your inverter: start in shadow mode and use it at your own risk.

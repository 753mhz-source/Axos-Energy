# AXOS Energy vs EMHASS

*Svensk sammanfattning längst ner.*

Both AXOS Energy and EMHASS are free, open-source energy optimizers for Home Assistant. Both plan a home battery against electricity prices, solar forecasts and household load using linear programming. They take different approaches, and which one fits depends on what you want to build yourself.

This comparison is written by the AXOS author. We have tried to be fair. If something about EMHASS is wrong or outdated, please open an issue and we will correct it.

## The short version

- **EMHASS** is a mature, flexible optimization engine. It publishes an optimized schedule as Home Assistant sensors, and you write the automations that apply it to your inverter and other loads. It is a good fit if you want full control, have an inverter AXOS does not support, or want to optimize many deferrable loads (water heater, heat pump, pool pump).
- **AXOS** is a complete battery controller. It plans and also drives the inverter itself, with safety layers built in, and needs no automations. It is a good fit if you have a supported inverter (FoxESS is verified on real hardware; eleven more brands have untested drivers) and want something that works out of the box, with protection for the main fuse and the EV, in a Swedish setup.

## Side by side

| | AXOS Energy | EMHASS |
|---|---|---|
| Type | Home Assistant custom integration (installed via the Marketplace) | Python module, runs as a Home Assistant add-on or a Docker container |
| Optimization | MILP every 15 minutes, 15-minute slots (PuLP + HiGHS) | LP/MILP, with day-ahead and model predictive control (MPC) modes |
| Applying the plan | AXOS controls the inverter directly (work mode, charge power, minimum SoC) | Publishes sensors such as `sensor.p_batt_forecast`; you write the automations that control the inverter |
| Inverters | FoxESS via Modbus (verified on real hardware) and FoxESS Cloud. Drivers for Huawei, Sungrow, SolarEdge, GoodWe, SolaX, Deye/Sunsynk, Victron, Enphase, Tesla Powerwall, sonnen and GivEnergy (written from the integrations' source code, not yet tried on real hardware). A generic driver for other inverters with a work-mode select | Any inverter you can control from Home Assistant automations |
| Other controllable loads | EV charger (on/off) | Any number of deferrable loads, including thermal models for water heaters and heat pumps |
| Main-fuse protection | Built in: follows the real house load, per phase when meter phase currents exist, and lowers grid charging immediately (tested in simulation) | A grid power limit can be set in the optimization; real-time reaction is up to your automations |
| EV | Plans charging to be ready by a deadline, freezes the home battery while the car charges (not yet tested with a real car) | Can be modelled as a deferrable load |
| Capacity (peak) tariffs | Built in: tracks the month's peaks, number of peaks, one per day, time windows, night discount (tested in simulation) | We have not found a dedicated feature; check the EMHASS documentation |
| Safety when things fail | Shadow mode at install; releases the inverter to its normal mode on errors; checks that the inverter actually carried out each command (new in 3.3.0); limits writes to protect inverter memory (about 18 per day in simulation) | Depends on your automations |
| Learning | Learns solar correction, battery capacity, efficiency and real max power from your sensors | Load forecasting, including machine-learning based options |
| Region | Built for Sweden (SE1–SE4, Nord Pool, Swedish fees and tax) | International |
| Maturity | Young project (2026). The author's own battery has been controlled by AXOS's predecessor HEOS since September 2026, and by AXOS since December 2026 | Established project with a large user community and a long Home Assistant forum thread |
| Tests | Over 1,400 automated tests, including external stress tests and random days for every brand | See the EMHASS repository |

## Measure it on your own house

AXOS has a built-in comparison. Every minute it calculates what your house would have cost with AXOS, with EMHASS, with the inverter's normal Self Use mode, and without a battery. All of them get the same house, the same prices and the same battery model. If EMHASS is installed, AXOS finds its battery sensor (`sensor.p_batt_forecast`) by itself. If EMHASS does better on your house, the table shows it. The rules are in the README and the code is in `core/comparison.py`.

We do not publish savings figures against EMHASS. Results depend on the house, the prices and how each system is configured, and EMHASS can reach the same results with the right settings.

## Can I run both?

Yes, as long as only one of them controls the inverter. You can let EMHASS keep publishing its plan while AXOS controls the battery, and let the comparison show which plan would have cost less.

---

## Svensk sammanfattning

AXOS och EMHASS är båda gratis och öppen källkod, och båda planerar ett hemmabatteri mot elpris, solprognos och förbrukning.

- **EMHASS** är en mogen och flexibel optimerare. Den publicerar en plan som sensorer, och du skriver själv automationerna som styr växelriktaren och andra laster. Passar dig som vill bygga själv, har en växelriktare som AXOS inte stöder, eller vill styra många laster som varmvatten och värmepump.
- **AXOS** är en färdig batteristyrning. Den planerar och styr växelriktaren själv, med säkringsskydd, bilskydd, effektavgift och kontroll av kommandon inbyggt, utan egna automationer. Passar dig som har FoxESS (provat på riktigt) eller något av elva märken med otestade drivrutiner, och vill ha något som fungerar direkt i ett svenskt hus.

Den inbyggda jämförelsen i AXOS visar vad båda hade gett på ditt eget hus.

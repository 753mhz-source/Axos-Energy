from custom_components.axos_energy.guess import guess_load, guess_price, guess_soc, guess_solar

P = {"device_class": "power", "unit_of_measurement": "kW"}
FOX = "FoxESS - Modbus (FoxESS Modbus) "

# Sensorer som liknar de som finns i ett riktigt hem med FoxESS Modbus, EMHASS och Forecast.Solar.
HOME = [
    ("sensor.nordpool_kwh_se3_sek_3_10_025", {"raw_today": [], "raw_tomorrow": []}),
    ("sensor.foxess_modbus_battery_soc_1", {"unit_of_measurement": "%", "friendly_name": FOX + "Battery 1 SoC (FoxESS Modbus)"}),
    ("sensor.foxess_modbus_min_soc", {"unit_of_measurement": "%", "friendly_name": FOX + "Min SoC (FoxESS Modbus)"}),
    ("sensor.foxess_modbus_max_soc", {"unit_of_measurement": "%", "friendly_name": FOX + "Max SoC (FoxESS Modbus)"}),
    ("sensor.emhass_load_power_w", {**P, "unit_of_measurement": "W", "friendly_name": "EMHASS Load Power W"}),
    ("sensor.emhass_pv_power_w", {**P, "unit_of_measurement": "W", "friendly_name": "EMHASS PV Power W"}),
    ("sensor.foxess_modbus_load_power", {**P, "friendly_name": FOX + "Load Power (FoxESS Modbus)"}),
    ("sensor.foxess_modbus_grid_consumption", {**P, "friendly_name": FOX + "Grid Consumption (FoxESS Modbus)"}),
    ("sensor.foxess_modbus_battery_charge", {**P, "friendly_name": FOX + "Battery Charge (FoxESS Modbus)"}),
    ("sensor.foxess_modbus_pv1_power", {**P, "friendly_name": FOX + "PV1 Power (FoxESS Modbus)"}),
    ("sensor.foxess_modbus_pv2_power", {**P, "friendly_name": FOX + "PV2 Power (FoxESS Modbus)"}),
    ("sensor.foxess_modbus_foxess_modbus_pv_power_foxess_modbus", {**P, "friendly_name": FOX + "PV Power (FoxESS Modbus)"}),
    ("sensor.power_production_now", {**P, "friendly_name": "Power production now"}),
    ("sensor.energy_production_today", {"device_class": "energy", "friendly_name": "Energy production today"}),
    ("sensor.my_car_battery", {"unit_of_measurement": "%", "friendly_name": "Car battery level"}),
]


def test_picks_foxess_not_emhass():
    assert guess_load(HOME) == "sensor.foxess_modbus_load_power"
    assert guess_solar(HOME) == "sensor.foxess_modbus_foxess_modbus_pv_power_foxess_modbus"


def test_picks_battery_soc_not_min_max_or_car():
    assert guess_soc(HOME) == "sensor.foxess_modbus_battery_soc_1"


def test_picks_price_by_attributes():
    assert guess_price(HOME) == "sensor.nordpool_kwh_se3_sek_3_10_025"


def test_never_picks_emhass_even_if_only_candidate():
    only_emhass = [h for h in HOME if "emhass" in h[0]]
    assert guess_load(only_emhass) is None and guess_solar(only_emhass) is None


def test_returns_none_when_nothing_fits():
    assert guess_price([]) is None and guess_soc([]) is None
    assert guess_load([("sensor.temperature", {"device_class": "temperature"})]) is None


def test_solar_prefers_total_over_strings():
    strings_only = [h for h in HOME if "pv1" in h[0] or "pv2" in h[0]]
    assert guess_solar(strings_only) is None

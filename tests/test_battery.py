from custom_components.axos_energy.battery import detect_battery

FOX = "FoxESS - Modbus (FoxESS Modbus) "
HOME = [
    ("sensor.foxess_modbus_batvolt_1", {"unit_of_measurement": "V", "friendly_name": FOX + "Battery 1 Voltage (FoxESS Modbus)"}, "180.2"),
    ("sensor.foxess_modbus_batvolt_2", {"unit_of_measurement": "V", "friendly_name": FOX + "Battery 2 Voltage (FoxESS Modbus)"}, "0.0"),
    ("sensor.foxess_modbus_invbatvolt_1", {"unit_of_measurement": "V", "friendly_name": FOX + "Inverter Battery 1 Voltage"}, "180.4"),
    ("sensor.foxess_modbus_pv1_voltage", {"unit_of_measurement": "V", "friendly_name": FOX + "PV1 Voltage"}, "0.0"),
    ("number.foxess_modbus_max_discharge_current", {"unit_of_measurement": "A", "friendly_name": FOX + "Max Discharge Current"}, "50.0"),
    ("sensor.foxess_modbus_max_discharge_current", {"unit_of_measurement": "A", "friendly_name": FOX + "Max Discharge Current"}, "50.0"),
    ("number.foxess_modbus_min_soc_on_grid", {"unit_of_measurement": "%", "friendly_name": FOX + "Min SoC On Grid"}, "10"),
    ("sensor.foxess_modbus_battery_charge_total", {"unit_of_measurement": "kWh", "friendly_name": FOX + "Battery Charge Total"}, "1873.4"),
]


def test_max_power_from_current_and_voltage_with_margin():
    found = detect_battery(HOME)
    assert found["max_power_kw"] == 8.0           # 50 A x 180,2 V x 0,9 = 8,1 kW, avrundat ner till 8,0


def test_capacity_missing_is_left_out_not_guessed():
    found = detect_battery(HOME)
    assert "capacity_kwh" not in found and "capacity_kwh" not in found["sources"]


def test_capacity_sensor_is_used_when_it_exists():
    extra = HOME + [("sensor.foxess_modbus_battery_capacity", {"unit_of_measurement": "kWh", "friendly_name": FOX + "Battery Capacity"}, "15.6")]
    assert detect_battery(extra)["capacity_kwh"] == 15.6
    wh = HOME + [("sensor.some_battery_capacity", {"unit_of_measurement": "Wh", "friendly_name": "Battery capacity"}, "10240")]
    assert detect_battery(wh)["capacity_kwh"] == 10.24


def test_energy_counters_are_never_mistaken_for_capacity():
    only_counters = [e for e in HOME if "total" in e[0]]
    assert "capacity_kwh" not in detect_battery(only_counters)


def test_nothing_found_gives_empty_result():
    assert detect_battery([]) == {"sources": {}}


def test_no_voltage_means_no_power_guess():
    no_volt = [e for e in HOME if "volt" not in e[0]]
    assert "max_power_kw" not in detect_battery(no_volt)


def test_min_soc_on_grid_is_never_used_as_the_floor():
    # Styrningen sätter "Min SoC on grid" till nuvarande nivå vid hold (hemma: 90). Det är inte batteriets golv.
    controlled = [("number.foxess_modbus_min_soc_on_grid", {"unit_of_measurement": "%", "friendly_name": FOX + "Min SoC On Grid"}, "90"),
                  ("number.foxess_modbus_min_soc", {"unit_of_measurement": "%", "friendly_name": FOX + "Min SoC"}, "90")]
    assert "soc_min_pct" not in detect_battery(HOME + controlled)


def test_max_soc_is_read_when_it_exists():
    extra = HOME + [("number.foxess_modbus_max_soc", {"unit_of_measurement": "%", "friendly_name": FOX + "Max SoC"}, "100")]
    assert detect_battery(extra)["soc_max_pct"] == 100

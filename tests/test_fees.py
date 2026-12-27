from custom_components.axos_energy.fees import check_fees

OK = {"vat_multiplier": 1.25, "buy_trade_fee_sek_kwh": 0.0636, "grid_transfer_ex_vat_sek_kwh": 0.2104,
      "energy_tax_inc_vat_sek_kwh": 0.45, "sell_deduction_sek_kwh": 0.1213, "sell_grid_benefit_sek_kwh": 0.0341}


def test_real_values_pass():
    assert check_fees(OK) is None


def test_ore_instead_of_kronor_is_caught():
    assert check_fees({**OK, "grid_transfer_ex_vat_sek_kwh": 21.04}, "SEK") == "implausible_fee"
    assert check_fees({**OK, "buy_trade_fee_sek_kwh": 6.36}, "SEK") == "implausible_fee"
    assert check_fees({**OK, "grid_transfer_ex_vat_sek_kwh": 21.04}, "EUR") == "implausible_fee"   # cent


def test_limit_follows_currency():
    assert check_fees({**OK, "grid_transfer_ex_vat_sek_kwh": 25.0}, "HUF") is None     # forint har stora tal
    assert check_fees({**OK, "grid_transfer_ex_vat_sek_kwh": 5.0}) is None             # okänd valuta: ingen gräns


def test_negative_and_garbage_are_caught():
    assert check_fees({**OK, "sell_deduction_sek_kwh": -0.1}) == "implausible_fee"
    assert check_fees({**OK, "energy_tax_inc_vat_sek_kwh": "abc"}) == "implausible_fee"


def test_vat_must_look_like_a_multiplier():
    assert check_fees({**OK, "vat_multiplier": 25}) == "implausible_vat"
    assert check_fees({**OK, "vat_multiplier": 0.25}) == "implausible_vat"

"""Konstanter för AXOS."""
from __future__ import annotations

DOMAIN = "axos_energy"

# Växelriktare
CONF_INVERTER = "inverter"
INVERTER_FOXESS_MODBUS = "foxess_modbus"
INVERTER_FOXESS_CLOUD = "foxess_cloud"
INVERTER_GENERIC = "generic"          # valfri växelriktare via entiteter i Home Assistant
CONF_GEN_MODE = "generic_mode_entity"           # väljaren (select) för arbetsläge
CONF_GEN_NORMAL = "generic_normal_option"       # alternativet som betyder normalläge
CONF_GEN_CHARGE = "generic_charge_option"       # alternativet som betyder ladda från nätet
CONF_GEN_HOLD = "generic_hold_option"           # valfritt: håll nivån
CONF_GEN_FEEDIN = "generic_feed_in_option"      # valfritt: sälj till nätet
CONF_GEN_POWER = "generic_power_entity"         # valfritt: laddeffekt (W eller kW)
CONF_GEN_MINSOC = "generic_min_soc_entity"      # valfritt: lägsta batterinivå (%)
CONF_API_KEY = "api_key"              # FoxESS Cloud, hemlig: visas aldrig i diagnostik
CONF_SERIAL = "serial_number"         # växelriktarens serienummer i FoxESS Cloud

# Entiteter som AXOS läser
CONF_PRICE_ENTITY = "price_entity"        # Nord Pool, med raw_today / raw_tomorrow
CONF_SOC_ENTITY = "soc_entity"            # batterinivå i %
CONF_LOAD_ENTITY = "load_power_entity"    # husets effekt
CONF_SOLAR_ENTITY = "solar_power_entity"  # solproduktion, effekt
CONF_EV_ENTITY = "ev_power_entity"        # laddboxens effekt (valfri)

# Batteri
CONF_CAPACITY = "battery_capacity_kwh"
CONF_SOC_MIN = "soc_min_pct"
CONF_SOC_MAX = "soc_max_pct"
CONF_CAPACITY_DETECTED = "battery_capacity_detected_kwh"
CONF_MAX_POWER = "max_battery_power_kw"        # 0 = auto
CONF_MAX_POWER_DETECTED = "max_power_detected_kw"  # hämtat från växelriktaren i installationen
CONF_POWER_CALIBRATE = "power_calibrate"           # AXOS lär sig det verkliga taket (standard: på)

# Avgifter (svenska elpriser). Allt per kWh.
CONF_VAT = "vat_multiplier"
CONF_TRADE_FEE = "buy_trade_fee_sek_kwh"                # exkl. moms
CONF_GRID_FEE = "grid_transfer_ex_vat_sek_kwh"          # exkl. moms
CONF_ENERGY_TAX = "energy_tax_inc_vat_sek_kwh"          # inkl. moms
CONF_SELL_DEDUCTION = "sell_deduction_sek_kwh"
CONF_SELL_BENEFIT = "sell_grid_benefit_sek_kwh"

# Styrning
CONF_SHADOW = "shadow_mode"   # True = planera men styr inget
CONF_EV_PROTECT = "ev_protect"
CONF_EV_ONE_BLOCK = "ev_one_block"
CONF_EV_THRESHOLD_KW = "ev_threshold_kw"
CONF_QUIET_HOURS = "quiet_hours"          # valfritt nattlås, av som standard
CONF_QUIET_START = "quiet_start_h"
CONF_QUIET_END = "quiet_end_h"

DEFAULT_SCAN_MINUTES = 15

# Sensorer som AXOS försöker hitta själv. Hittas de inte kan kunden peka ut dem under Konfigurera.
CONF_BATTERY_POWER_ENTITY = "battery_power_entity"
CONF_CHARGED_ENTITY = "battery_charged_total_entity"
CONF_DISCHARGED_ENTITY = "battery_discharged_total_entity"
CONF_TEMP_ENTITY = "battery_temperature_entity"

CONF_BATTERY_TYPE = "battery_type"       # lfp (förvalt), other_lithium, unknown
BATTERY_LFP = "lfp"

# Billaddning i planen (valfri)
CONF_EV_SWITCH_ENTITY = "ev_switch_entity"   # laddboxens på/av-brytare; utan den visar AXOS bara planen
CONF_EV_MAX_KW = "ev_max_kw"                  # 0 = auto (lärd laddeffekt, annars 3,7 kW)
EV_DEFAULT_MAX_KW = 3.7
CONF_EV_SOC_ENTITY = "ev_soc_entity"          # bilens batterinivå i % (om bilens integration ger den)
CONF_EV_BATTERY_KWH = "ev_battery_kwh"        # bilens batteristorlek, för att räkna om procent till kWh
EV_CHARGE_EFFICIENCY = 0.9                    # växelström till bilbatteri: ca 10 % förlust
CONF_NOTIFY_SERVICE = "notify_service"     # t.ex. notify.mobile_app_min_telefon: då skickas viktiga varningar som pushnotis

CONF_PHASE_CURRENTS = "phase_current_entities"   # valfritt: strömsensorer per fas (A) från elmätaren, för belastningsskyddet
CONF_PEAK_GRID_ENTITY = "peak_grid_entity"         # valfritt: nätets effekt (köp), för effektavgiften
CONF_PHASE_POWERS = "phase_power_entities"       # valfritt: effekt per fas (kW eller W) från nätet, om ström per fas saknas

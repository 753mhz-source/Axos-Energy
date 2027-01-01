from datetime import datetime, timedelta, timezone

from custom_components.axos_energy.core.connection_watch import BACK, LOST, ConnectionWatch, Source

T0 = datetime(2026, 12, 30, 13, 0, tzinfo=timezone.utc)


def src(ok=True, last=T0, label="batterinivån", integ="FoxESS - Modbus", stale=30):
    return Source("sensor.soc", label, integ, ok, last, timedelta(minutes=stale))


def test_a_short_blip_is_not_reported():
    w = ConnectionWatch()
    assert w.observe(T0 + timedelta(minutes=1), [src(ok=False, last=T0)]) is None
    assert w.observe(T0 + timedelta(minutes=3), [src(ok=True, last=T0 + timedelta(minutes=3))]) is None


def test_lost_contact_names_what_and_where_then_comes_back():
    # 30 dec 2026: värdena från FoxESS Modbus stannade, och dashboarden visade 0,00 kW utan förklaring.
    w = ConnectionWatch()
    events = [w.observe(T0 + timedelta(minutes=m), [src(ok=False, last=T0)]) for m in range(1, 8)]
    assert events.count(LOST) == 1
    assert w.integrations == ["FoxESS - Modbus"] and "otillgänglig" in w.problems[0]
    back = T0 + timedelta(minutes=9)
    assert w.observe(back, [src(ok=True, last=back)]) == BACK


def test_a_sensor_that_stops_reporting_counts_as_lost_when_everything_stops():
    w = ConnectionWatch()
    now = T0 + timedelta(minutes=40)
    assert w.observe(now, [src(ok=True, last=T0)]) == LOST          # 40 min utan rapport, gränsen är 30
    assert "har inte uppdaterats sedan" in w.problems[0]


def test_a_resting_battery_is_not_lost_contact():
    # 30 dec 2026 kl 23: batteriet vilade på 12 % och 0 kW. FoxESS Modbus skickar inte om oförändrade värden, så
    # nivån och effekten "stod still" i en timme medan husets effekt ändrades hela tiden. Det är ingen förlorad kontakt.
    w = ConnectionWatch()
    events = []
    for m in range(0, 70, 5):
        now = T0 + timedelta(minutes=m)
        events.append(w.observe(now, [
            Source("sensor.soc", "batterinivån", "FoxESS - Modbus", True, T0, timedelta(minutes=30)),
            Source("sensor.batt", "batteriets effekt", "FoxESS - Modbus", True, T0, timedelta(minutes=15)),
            Source("sensor.load", "husets effekt", "FoxESS - Modbus", True, now, timedelta(minutes=15))]))
    assert LOST not in events


def test_frozen_inverter_is_found_even_when_the_price_is_fresh():
    w = ConnectionWatch()
    now = T0 + timedelta(minutes=40)
    out = w.observe(now, [src(ok=True, last=T0),
                          Source("sensor.price", "elpriset", "Nord Pool", True, now, timedelta(days=2))])
    assert out == LOST and w.integrations == ["FoxESS - Modbus"]


def test_a_silent_integration_counts_even_if_another_source_moves():
    # 31 dec 2026: FoxESS Modbus slutade svara men sensorerna stod kvar som tillgängliga med gamla värden, medan
    # husets effekt kom från en annan källa och rörde sig. AXOS visade REALTID. Nu tittar vakten på alla värden
    # från integrationen: har inget av dem rapporterats på tio minuter är kontakten borta.
    w = ConnectionWatch()
    events = []
    for m in range(0, 30, 2):
        now = T0 + timedelta(minutes=m)
        events.append(w.observe(now, [
            Source("sensor.load", "husets effekt", "P1", True, now, timedelta(minutes=15)),
            Source("entry:alla", "värdena från FoxESS - Modbus", "FoxESS - Modbus", True, T0,
                   timedelta(minutes=10), counts_alone=True)]))
    assert events.count(LOST) == 1 and w.integrations == ["FoxESS - Modbus"]
    assert "Värdena från FoxESS - Modbus har inte uppdaterats" in (w.problems[0][0].upper() + w.problems[0][1:])


def test_english_texts():
    w = ConnectionWatch(text_unavailable="{label} is unavailable", text_stale="{label} has not updated since {time}")
    for m in range(1, 8):
        w.observe(T0 + timedelta(minutes=m), [src(ok=False, last=T0, label="the battery level")])
    assert w.problems == ["the battery level is unavailable"]

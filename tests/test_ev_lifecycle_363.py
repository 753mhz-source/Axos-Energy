"""3.6.3: en lastökning precis i återstartsrundan ger inget påslag (testarens fall med rätt tidpunkt)."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "tests" / "stress" / "tester361"
SCRIPT = r"""
import asyncio, sys
import axos_361_lifecycle_tests as old
async def main():
    ha, co, c, ch = old.fixture(real_fuse=True)
    ha.states['sensor.load_kw'].state = '12.11'; await old.tick(ha, co, 0)
    assert ha.states['switch.ev'].state == 'off'
    ha.states['sensor.load_kw'].state = '8.11'
    for i in range(1, 4):
        await old.tick(ha, co, i)
    assert ha.states['switch.ev'].state == 'off'
    ha.states['sensor.load_kw'].state = '12.11'; ha.service_calls.clear()
    await old.tick(ha, co, 4)
    assert not [x for x in ha.service_calls if x[1] == 'turn_on'], ha.service_calls
    ha.states['sensor.load_kw'].state = '8.11'
    for i in range(5, 9):
        final = await old.tick(ha, co, i)
    assert final[0] == 'on' and final[1] <= 7, final
    print("ok")
asyncio.run(main())
"""


def test_load_jump_in_the_recovery_round_gives_no_switch_on(tmp_path):
    script = tmp_path / "s.py"
    script.write_text(SCRIPT)
    out = subprocess.run([sys.executable, str(script), str(ROOT / "custom_components" / "axos_energy")],
                         capture_output=True, text=True, timeout=120, env={**os.environ, "PYTHONPATH": str(HERE)},
                         cwd=str(HERE))
    assert out.stdout.strip().endswith("ok"), out.stdout + out.stderr

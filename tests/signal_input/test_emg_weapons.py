"""
基準測試：給定一段「力度訊號」，目前蓄力武器邏輯會算出什麼結果。
不需要硬體、不需要任何第三方套件。

執行（在專案根目錄）：
    python -m unittest discover -s tests/force_input -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "rail_escape", "signal_input"))
from emg_weapons import ChargeWeapon, WeaponSystem, IDLE, CHARGING, READY  # noqa: E402

DT = 0.02  # 秒，模擬 50 Hz


def run(weapon, segments):
    """segments = [(level 0~1, active, 持續秒數), ...]；回傳所有攻擊事件"""
    out = []
    for level, active, duration in segments:
        for _ in range(int(round(duration / DT))):
            a = weapon.update(level, active, DT)
            if a:
                out.append(a)
    return out


class BellTests(unittest.TestCase):
    def make(self):  # 與 WeaponSystem 預設值相同：蓄力 0.8 s，範圍 60~160
        return ChargeWeapon("bell", charge_time=0.8, min_range=60, max_range=160)

    def test_early_release_no_attack(self):
        # 力量 0.6 只蓄 0.5 s（< 0.8 s）就放開 -> 不攻擊
        self.assertEqual(run(self.make(), [(0.6, True, 0.5), (0, False, 0.5)]), [])

    def test_full_charge_release_attacks(self):
        # 力量 0.6 蓄 1.0 s 後放開 -> force 0.6，range = 60 + 100*0.6 = 120
        a = run(self.make(), [(0.6, True, 1.0), (0, False, 0.5)])
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0]["weapon"], "bell")
        self.assertAlmostEqual(a[0]["force"], 0.6, places=3)
        self.assertAlmostEqual(a[0]["range"], 120.0, places=1)

    def test_force_locked_after_full(self):
        # 蓄滿後再把力量加到 1.0，這次攻擊的力量仍維持 0.6
        a = run(self.make(), [(0.6, True, 0.9), (1.0, True, 0.6), (0, False, 0.5)])
        self.assertEqual(len(a), 1)
        self.assertAlmostEqual(a[0]["force"], 0.6, places=3)
        self.assertAlmostEqual(a[0]["range"], 120.0, places=1)

    def test_short_dip_does_not_cancel(self):
        # 蓄力中低於閾值 0.06 s（< release_debounce 0.10 s）不取消
        a = run(self.make(), [(0.6, True, 0.4), (0, False, 0.06), (0.6, True, 0.5), (0, False, 0.5)])
        self.assertEqual(len(a), 1)

    def test_states(self):
        w = self.make()
        self.assertEqual(w.state, IDLE)
        run(w, [(0.6, True, 0.3)])
        self.assertEqual(w.state, CHARGING)
        run(w, [(0.6, True, 0.7)])
        self.assertEqual(w.state, READY)


class LanternTests(unittest.TestCase):
    def test_slower_charge(self):
        # 提燈蓄力 1.5 s：1.0 s 時未蓄滿，放開不攻擊；1.7 s 蓄滿放開才攻擊
        ws = WeaponSystem()
        self.assertEqual(run(ws.lantern, [(0.5, True, 1.0), (0, False, 0.5)]), [])
        a = run(ws.lantern, [(0.5, True, 1.7), (0, False, 0.5)])
        self.assertEqual(len(a), 1)
        self.assertAlmostEqual(a[0]["force"], 0.5, places=3)
        self.assertAlmostEqual(a[0]["range"], 150.0, places=1)   # 80 + 140*0.5


if __name__ == "__main__":
    unittest.main()

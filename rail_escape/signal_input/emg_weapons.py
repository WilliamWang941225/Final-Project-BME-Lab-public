"""
emg_weapons.py
依「施力程度」運作的蓄力武器邏輯（純 Python，不依賴任何套件，可直接放進你的遊戲）

規則：
  1. 開始用力 (active=True) -> 進入蓄力；蓄力期間持續累計「平均力量」。
  2. 蓄力未滿就放開 -> 取消，不攻擊。
  3. 蓄力時間到 -> 進入 READY，此刻把平均力量「鎖定」。
     之後無論力道怎麼變，這次攻擊的力量都不再改變，可以等待時機。
  4. READY 後放開 -> 攻擊。攻擊範圍 = min_range + (max_range - min_range) * 鎖定力量。

用法：
    ws = WeaponSystem()
    attacks = ws.update(left_level, left_active, right_level, right_active, dt)
    for a in attacks:  # a = {"weapon": "bell", "force": 0.62, "range": 112.0, ...}
        ...
    ws.bell.state / ws.bell.progress / ws.bell.force   # 供畫面顯示蓄力條
"""

IDLE, CHARGING, READY = "idle", "charging", "ready"


class ChargeWeapon:
    def __init__(self, name, charge_time, min_range, max_range, release_debounce=0.10):
        self.name = name
        self.charge_time = charge_time            # 蓄滿所需秒數
        self.min_range, self.max_range = min_range, max_range
        self.release_debounce = release_debounce  # 低於放開閾值多久才算「放開」，避免 EMG 抖動誤判
        self.reset()

    def reset(self):
        self.state = IDLE
        self.progress = 0.0     # 蓄力進度 0~1
        self.force = 0.0        # CHARGING：目前平均力量；READY：已鎖定的力量
        self._t = 0.0           # 已蓄力時間（只有用力時才累計）
        self._integral = 0.0    # level 對時間的積分，用來算平均
        self._off_t = 0.0       # 連續「沒用力」的時間

    def attack_range(self, force=None):
        f = self.force if force is None else force
        return self.min_range + (self.max_range - self.min_range) * f

    def update(self, level, active, dt):
        """回傳攻擊事件 dict；沒有攻擊則回傳 None"""
        attack = None

        if self.state == IDLE and active:
            self.reset()
            self.state = CHARGING

        if self.state == CHARGING:
            if active:
                self._off_t = 0.0
                self._t += dt
                self._integral += level * dt
                self.force = self._integral / self._t           # 蓄力期間的平均力量
                self.progress = min(self._t / self.charge_time, 1.0)
                if self._t >= self.charge_time:
                    self.state = READY                          # 蓄滿：force 此刻鎖定
                    self.progress = 1.0
            else:
                self._off_t += dt
                if self._off_t >= self.release_debounce:        # 提前放開 -> 取消，不攻擊
                    self.reset()

        elif self.state == READY:
            if active:
                self._off_t = 0.0                               # force 不再更新
            else:
                self._off_t += dt
                if self._off_t >= self.release_debounce:        # 蓄滿後放開 -> 出招
                    attack = {
                        "weapon": self.name,
                        "force": round(self.force, 3),
                        "range": round(self.attack_range(), 1),
                        "charge_time": self.charge_time,
                    }
                    self.reset()
        return attack


class WeaponSystem:
    """左手 = 鈴鐺（藍色幽靈），右手 = 提燈（琥珀色幽靈）。蓄力時間與範圍可自行調整。"""

    def __init__(self,
                 bell=dict(charge_time=0.8, min_range=60, max_range=160),
                 lantern=dict(charge_time=1.5, min_range=80, max_range=220)):
        self.bell = ChargeWeapon("bell", **bell)
        self.lantern = ChargeWeapon("lantern", **lantern)

    def update(self, left_level, left_active, right_level, right_active, dt):
        out = []
        for w, lv, ac in ((self.bell, left_level, left_active),
                          (self.lantern, right_level, right_active)):
            a = w.update(lv, ac, dt)
            if a:
                out.append(a)
        return out

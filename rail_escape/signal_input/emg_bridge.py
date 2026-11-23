"""
emg_bridge.py —— 給 pygame 遊戲使用的 EMG 蓄力武器介面

    from rail_escape.signal_input.emg_bridge import EMGWeaponInput
    emg = EMGWeaponInput(port="COM5")      # 沒接硬體：EMGWeaponInput(sim=True)，用 F / J 鍵模擬
    emg.start()                            # 在終端機做 4 段校準；請在開 pygame 視窗之前呼叫

    # 遊戲主迴圈每一幀：
    if emg.sim:
        emg.feed_keyboard(pygame.key.get_pressed())   # 模擬模式：F = 左手，J = 右手
    for a in emg.poll_attacks():
        # a = {"weapon": "bell"/"lantern", "force": 0.62, "range": 112.0, "charge_time": 0.8}
        ...
    s = emg.state()
    # s["bell"], s["lantern"] = {"state": "idle"/"charging"/"ready", "progress": 0~1, "force": 0~1, "range": ...}
    # s["live"] = {"left": 0~1, "right": 0~1}

    emg.stop()
"""
import queue
import threading
import time

if __package__:                                   # imported as rail_escape.signal_input.emg_bridge
    from .emg_weapons import WeaponSystem
else:                                             # imported by a script in this folder
    from emg_weapons import WeaponSystem


class EMGWeaponInput:
    def __init__(self, port=None, sim=False, smooth=0.3, on_th=0.30, off_th=0.15,
                 weapons=None, rate=100):
        """
        weapons 可自訂武器，例如
            {"bell": dict(charge_time=0.8, min_range=60, max_range=160),
             "lantern": dict(charge_time=1.5, min_range=80, max_range=220)}
        """
        self.port, self.sim = port, sim
        self.smooth, self.on_th, self.off_th, self.rate = smooth, on_th, off_th, rate
        self.sim_force = 0.7                     # 模擬模式下，按住按鍵時的力量 (0~1)
        self.ws = WeaponSystem(**(weapons or {}))
        self._emg = None
        self._q = queue.Queue()
        self._lock = threading.Lock()
        self._inj = (0.0, False, 0.0, False)
        self._live = (0.0, 0.0)
        self._running = False
        self._thread = None

    def start(self):
        if not self.sim:
            if __package__:                               # sim 模式不需要 pyserial / numpy
                from .emg_game_input_dual import EMGReader
            else:
                from emg_game_input_dual import EMGReader
            self._emg = EMGReader(self.port, smooth=self.smooth,
                                  on_th=self.on_th, off_th=self.off_th)
            self._emg.calibrate()
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=1)
        if self._emg:
            self._emg.close()

    def poll_attacks(self):
        """取出（並清空）累積的攻擊事件"""
        out = []
        while True:
            try:
                out.append(self._q.get_nowait())
            except queue.Empty:
                return out

    def state(self):
        with self._lock:
            def snap(w):
                return {"state": w.state, "progress": round(w.progress, 3),
                        "force": round(w.force, 3), "range": round(w.attack_range(), 1)}
            return {"bell": snap(self.ws.bell), "lantern": snap(self.ws.lantern),
                    "live": {"left": round(self._live[0], 3), "right": round(self._live[1], 3)},
                    "connected": self.connected}

    @property
    def connected(self):
        """模擬模式永遠為 True；真實 EMG 超過 0.25 秒沒收到資料就是 False。"""
        return self.sim or (self._emg is not None and self._emg.connected)

    def feed_keyboard(self, keys):
        """模擬模式：F = 左手（鈴鐺）、J = 右手（提燈）；keys 為 pygame.key.get_pressed()"""
        import pygame
        l, r = bool(keys[pygame.K_f]), bool(keys[pygame.K_j])
        f = self.sim_force
        self._inj = (f if l else 0.0, l, f if r else 0.0, r)

    def _loop(self):
        last = time.perf_counter()
        while self._running:
            now = time.perf_counter()
            dt, last = now - last, now
            if self.sim:
                ll, la, rl, ra = self._inj
            elif not self._emg.connected:
                # 斷線時 level 停在最後的值：取消蓄力 (不是「放開」，否則蓄滿的武器會出招)
                with self._lock:
                    self._live = (0.0, 0.0)
                    self.ws.bell.reset()
                    self.ws.lantern.reset()
                time.sleep(1.0 / self.rate)
                continue
            else:
                ll, la = self._emg.left.level, self._emg.left.active
                rl, ra = self._emg.right.level, self._emg.right.active
            with self._lock:
                self._live = (ll, rl)
                attacks = self.ws.update(ll, la, rl, ra, dt)
            for a in attacks:
                self._q.put(a)
            time.sleep(1.0 / self.rate)

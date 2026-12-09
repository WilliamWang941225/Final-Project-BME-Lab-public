"""
emg_game_input_dual.py —— 讀取雙通道 EMG（Arduino）、4 段校準、正規化成 0~1

單獨測試（只看左右手力度條，不開遊戲；在 repo 根目錄）：
    python rail_escape/signal_input/emg_game_input_dual.py --port COM5

在程式中使用：
    from rail_escape.signal_input.emg_game_input_dual import EMGReader
    emg = EMGReader("COM5"); emg.calibrate()
    emg.left.level, emg.left.active      # 左手 0~1 / 是否用力
    emg.right.level, emg.right.active    # 右手 0~1 / 是否用力
    emg.connected                        # False = 超過 0.25 秒沒收到資料 (斷線時 level 會停在最後的值)
"""
import argparse
import threading
import time

import numpy as np
import serial
import serial.tools.list_ports

if __package__:                                   # imported as rail_escape.signal_input.emg_game_input_dual
    from .emg_calibration import EMG_STEPS, FLEX_SECONDS, REST_SECONDS, step_value, weak_contrast
else:                                             # python rail_escape/signal_input/emg_game_input_dual.py
    from emg_calibration import EMG_STEPS, FLEX_SECONDS, REST_SECONDS, step_value, weak_contrast


class Channel:
    """單一通道：正規化 + EMA 平滑 + 遲滯判斷"""

    def __init__(self, name, smooth, on_th, off_th):
        self.name = name
        self.smooth, self.on_th, self.off_th = smooth, on_th, off_th
        self.rest = 0.0       # 放鬆時的 RMS（雜訊底）
        self.mvc = 1.0        # 最大用力時的 RMS
        self.raw = 0.0
        self.level = 0.0
        self.active = False

    def update(self, v):
        self.raw = v
        x = (v - self.rest) / max(self.mvc - self.rest, 1e-6)
        x = min(max(x, 0.0), 1.0)
        self.level += self.smooth * (x - self.level)
        if not self.active and self.level > self.on_th:
            self.active = True
        elif self.active and self.level < self.off_th:
            self.active = False


STALE_AFTER = 0.25   # 秒；Arduino 每 20 ms 送一行，超過這麼久沒收到就視為斷線
RETRY_WAIT = 0.2     # 秒；序列埠出錯 (例如 USB 被拔掉) 後，隔多久重新開一次


def pick_port():
    """沒指定 --port 時：只有一個序列埠就用它；有多個就請使用者指定 (可能接著 BrainLink 的藍牙埠)。"""
    ports = [p.device for p in serial.tools.list_ports.comports()]
    if not ports:
        raise RuntimeError("找不到序列埠，請確認 Arduino 已接上")
    if len(ports) > 1:
        raise RuntimeError(f"找到多個序列埠（{', '.join(ports)}），請用 --port 指定 Arduino 的那一個")
    return ports[0]


class EMGReader:
    def __init__(self, port=None, baud=115200, smooth=0.3, on_th=0.30, off_th=0.15, *, ser=None):
        """ser：已開啟的序列埠物件 (測試用)；給了就不再開埠、也不等 Arduino 重啟。"""
        if ser is None:
            port = port or pick_port()
            ser = serial.Serial(port, baud, timeout=1)
            time.sleep(2.5)                  # 等 Arduino 重啟 + 自我校準 DC
            ser.reset_input_buffer()
        self.port = port
        self.ser = ser
        self.stale_after = STALE_AFTER

        self.left = Channel("左手", smooth, on_th, off_th)
        self.right = Channel("右手", smooth, on_th, off_th)
        self.t_last = None                   # 最後一次收到有效資料的時間 (time.monotonic())
        self.error = None                    # 最近一次序列埠錯誤；收到資料後清除
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    @property
    def age(self):
        """距離上一筆有效資料幾秒；從未收到則為 None。"""
        return None if self.t_last is None else time.monotonic() - self.t_last

    @property
    def connected(self):
        """最近 stale_after 秒內有收到資料。斷線時 level 會停在最後的值，使用前請先檢查這個。"""
        age = self.age
        return age is not None and age <= self.stale_after

    def _loop(self):
        while self._running:
            try:
                raw = self.ser.readline()
            except serial.SerialException as exc:   # USB 被拔掉 / 埠被關閉
                self.error = exc
                self._reopen()
                continue
            try:
                l, r = raw.decode(errors="ignore").strip().split(",")
                l, r = float(l), float(r)
            except ValueError:                   # 不完整的一行、逾時回傳空字串
                continue
            self.t_last = time.monotonic()
            self.error = None
            self.left.update(l)
            self.right.update(r)

    def _reopen(self):
        """等一下再重開序列埠；Arduino 重新接上後就能恢復，不會空轉吃滿 CPU。"""
        time.sleep(RETRY_WAIT)
        if not self._running:
            return
        try:
            self.ser.close()
            self.ser.open()
        except (serial.SerialException, OSError) as exc:
            self.error = exc

    def _collect(self, seconds):
        L, R = [], []
        t0 = time.time()
        while time.time() - t0 < seconds:
            L.append(self.left.raw)
            R.append(self.right.raw)
            time.sleep(0.02)
        return np.array(L), np.array(R)

    def calibrate(self, rest_s=REST_SECONDS, flex_s=FLEX_SECONDS):
        """終端機版 4 段校準：左手放鬆 → 左手用力 → 右手放鬆 → 右手用力（各手只記錄自己的通道）。

        遊戲（run_game.py --emg）改在視窗裡校準，見 rail_escape/calibration.py；兩者共用 emg_calibration 的步驟與算法。
        """
        for number, step in enumerate(EMG_STEPS, start=1):
            action = "按 Enter 開始..." if step.kind == "rest" else "按 Enter 後持續用力..."
            input(f"【校準 {number}/{len(EMG_STEPS)}】{step.zh}，{action}")
            L, R = self._collect(rest_s if step.kind == "rest" else flex_s)
            channel = self.left if step.hand == "left" else self.right
            value = step_value(step, L if step.hand == "left" else R)
            print(f"  {step.short[0]} RMS = {value:.2f}")
            if step.kind == "rest":
                channel.rest = value
            else:
                channel.mvc = value
                self._warn(channel)

        for ch in (self.left, self.right):
            print(f"{ch.name}：rest={ch.rest:.2f}, mvc={ch.mvc:.2f} (ADC counts RMS)")

    @staticmethod
    def _warn(ch):
        if weak_contrast(ch.rest, ch.mvc):
            print(f"警告：{ch.name}用力與放鬆差距太小，請檢查電極接觸或增益")

    def close(self):
        self._running = False
        self.ser.close()
        self._thread.join(timeout=2)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default=None, help="Arduino 序列埠；電腦只有一個序列埠時可省略")
    args = ap.parse_args()
    emg = EMGReader(args.port)
    emg.calibrate()
    try:
        while True:
            if emg.connected:
                bl, br = "#" * int(emg.left.level * 20), "#" * int(emg.right.level * 20)
                line = f"左 {bl:<20} {emg.left.level:4.2f} | 右 {br:<20} {emg.right.level:4.2f}"
            else:
                line = f"{'訊號中斷，檢查 USB 線與 Arduino…':<56}"
            print(f"\r{line}", end="", flush=True)
            time.sleep(0.02)
    except KeyboardInterrupt:
        pass
    finally:
        emg.close()

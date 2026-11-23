"""
emg_game_input_dual.py —— 讀取雙通道 EMG（Arduino）、4 段校準、正規化成 0~1

單獨測試（只看左右手力度條，不開遊戲；在 repo 根目錄）：
    python rail_escape/signal_input/emg_game_input_dual.py --port COM5

在程式中使用：
    from rail_escape.signal_input.emg_game_input_dual import EMGReader
    emg = EMGReader("COM5"); emg.calibrate()
    emg.left.level, emg.left.active      # 左手 0~1 / 是否用力
    emg.right.level, emg.right.active    # 右手 0~1 / 是否用力
"""
import argparse
import threading
import time

import numpy as np
import serial
import serial.tools.list_ports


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


class EMGReader:
    def __init__(self, port=None, baud=115200, smooth=0.3, on_th=0.30, off_th=0.15):
        if port is None:
            ports = list(serial.tools.list_ports.comports())
            if not ports:
                raise RuntimeError("找不到序列埠，請確認 Arduino 已接上")
            port = ports[0].device
        self.ser = serial.Serial(port, baud, timeout=1)
        time.sleep(2.5)                      # 等 Arduino 重啟 + 自我校準 DC
        self.ser.reset_input_buffer()

        self.left = Channel("左手", smooth, on_th, off_th)
        self.right = Channel("右手", smooth, on_th, off_th)
        self._running = True
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while self._running:
            try:
                line = self.ser.readline().decode(errors="ignore").strip()
                l, r = line.split(",")
                l, r = float(l), float(r)
            except (ValueError, serial.SerialException):
                continue
            self.left.update(l)
            self.right.update(r)

    def _collect(self, seconds):
        L, R = [], []
        t0 = time.time()
        while time.time() - t0 < seconds:
            L.append(self.left.raw)
            R.append(self.right.raw)
            time.sleep(0.02)
        return np.array(L), np.array(R)

    def calibrate(self, rest_s=3, flex_s=3):
        """4 段校準：左手放鬆 → 左手用力 → 右手放鬆 → 右手用力（各手只記錄自己的通道）"""
        input("【校準 1/4】請讓「左手」完全放鬆（右手維持實際遊玩的姿勢），按 Enter 開始...")
        L, _ = self._collect(rest_s)
        self.left.rest = float(np.mean(L))

        input("【校準 2/4】請用「左手」盡全力收縮，按 Enter 後持續用力...")
        L, _ = self._collect(flex_s)
        self.left.mvc = float(np.percentile(L, 95))   # 95 百分位，避免突波影響
        self._warn(self.left)

        input("【校準 3/4】請讓「右手」完全放鬆（左手維持實際遊玩的姿勢），按 Enter 開始...")
        _, R = self._collect(rest_s)
        self.right.rest = float(np.mean(R))

        input("【校準 4/4】請用「右手」盡全力收縮，按 Enter 後持續用力...")
        _, R = self._collect(flex_s)
        self.right.mvc = float(np.percentile(R, 95))
        self._warn(self.right)

        for ch in (self.left, self.right):
            print(f"{ch.name}：rest={ch.rest:.2f}, mvc={ch.mvc:.2f} (ADC counts RMS)")

    @staticmethod
    def _warn(ch):
        if ch.mvc <= ch.rest * 1.5:
            print(f"警告：{ch.name}用力與放鬆差距太小，請檢查電極接觸或增益")

    def close(self):
        self._running = False
        self.ser.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default=None)
    args = ap.parse_args()
    emg = EMGReader(args.port)
    emg.calibrate()
    try:
        while True:
            bl, br = "#" * int(emg.left.level * 20), "#" * int(emg.right.level * 20)
            print(f"\r左 {bl:<20} {emg.left.level:4.2f} | 右 {br:<20} {emg.right.level:4.2f}",
                  end="", flush=True)
            time.sleep(0.02)
    except KeyboardInterrupt:
        pass
    finally:
        emg.close()

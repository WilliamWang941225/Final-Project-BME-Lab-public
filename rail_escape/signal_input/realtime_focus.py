#!/usr/bin/env python3
"""
realtime_focus.py -- 即時「專注 / 放鬆」判斷

做法：保留最近 5 秒的 512 Hz 原始訊號 (環形緩衝)，每隔 hop 秒用
bci_core 算同樣的 6 維特徵，丟進 train_focus_relax.py 訓練好的模型，輸出
P(Focus)。不使用 B-1，所以可以逐窗即時輸出。

模式 (見 MODES；另外指定 --hop / --ema / --hi / --lo 會覆蓋模式的值)
  fast (預設) : 每 0.5 秒輸出、不平滑 (hop 0.5, ema 1, hi 0.85, lo 0.65)
  slow (--slow): 每 1 秒輸出、平滑   (hop 1.0, ema 0.5, hi 0.8, lo 0.65)

延遲：第一個輸出要等累積 5 秒資料；之後每 hop 秒更新一次，反映的是「最近 5 秒」。

輸出
  p_focus : 0~1 的連續值 (可直接當遊戲 / 裝置的控制量)
  state   : "Focus" / "Relax"，看 P(Focus) 的走向：下降且 <=hi 轉 Relax，上升且 >=lo 轉 Focus
            (高於 hi 一定是 Focus、低於 lo 一定是 Relax；見 next_state)

資料來源 (--source)
  replay    : 把一個 txt (單欄 EEG，512 Hz) 當成即時串流播放，用來測試
  stdin     : 從標準輸入逐行讀取數值 (任何擷取程式都能 pipe 進來)
  brainlink : 藍牙序列埠 + BrainLinkParser-Python  (依官方 README 實作，未用實機測試)

個人校正 (選用，--calibrate 秒數)：先錄 Relax、再錄 Focus 各 N 秒 (建議 40 秒)，
程式會訓練一個個人模型，與群體模型各占 50% 混合 (評估結果見 results_focus_relax.txt)。
搭配遊戲時改用 --game-calibrate (預設每段 20 秒，需要 --udp)：校正步驟顯示在遊戲視窗、由遊戲指揮，
依序錄 放鬆 → 專注 → 放鬆 → 專注 (每類共 2 段；放鬆閉眼、專注注視紅點，紅點消失就按 Space)，
遊戲每次開啟都從第 1 段開始，遊戲裡按 C 可以重新校正 (協定見 eeg_game_calibration.py)。

範例 (在 repo 根目錄；--model 只寫檔名時，會到這個資料夾找)
  python rail_escape/signal_input/realtime_focus.py --source replay --file test.txt --speed 0
  python rail_escape/signal_input/realtime_focus.py --source replay --file test.txt --calib-relax r.txt --calib-focus f.txt
  python rail_escape/signal_input/realtime_focus.py --source brainlink --port COM5 --calibrate 40 --udp 127.0.0.1:9000
  python rail_escape/signal_input/realtime_focus.py --source brainlink --port COM5 --game-calibrate --udp 127.0.0.1:9000
  python rail_escape/signal_input/realtime_focus.py --source brainlink --port COM5 --slow          # 慢速、平滑模式
"""
import argparse
import collections
import json
import queue
import socket
import sys
import threading
import time
from pathlib import Path

import joblib
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

if __package__:                                   # imported as rail_escape.signal_input.realtime_focus
    from . import bci_core as core
    from . import eeg_game_calibration as game_calib
else:                                             # python rail_escape/signal_input/realtime_focus.py
    import bci_core as core
    import eeg_game_calibration as game_calib

HERE = Path(__file__).resolve().parent

# 輸出模式：輸出間隔 hop (秒)、P(Focus) 平滑係數 ema (1 = 不平滑)、狀態門檻 hi / lo (見 next_state)
MODES = {
    "fast": dict(hop=0.5, ema=1.0, hi=0.85, lo=0.65),   # 預設：低延遲，不平滑
    "slow": dict(hop=1.0, ema=0.5, hi=0.8, lo=0.65),    # 每 1 秒、平滑，狀態較穩
}
DEFAULT_MODE = "fast"


def resolve_model(path):
    """Use the path as given if it exists; otherwise look for that file name in this folder."""
    p = Path(path)
    if p.exists():
        return p
    local = HERE / p.name
    return local if local.exists() else p


# ====================================================================== engine
class FocusEngine:
    def __init__(self, bundle, hop_seconds=1.0, ema=0.5, hi=0.6, lo=0.4):
        self.bundle = bundle
        self.pipe = bundle["pipeline"]
        self.fs = int(bundle["fs"])
        self.window_seconds = float(bundle["window_seconds"])
        self.overlap_ratio = float(bundle["overlap_ratio"])
        self.mode = bundle.get("feature_mode", "meanpsd")   # 舊模型檔沒有這個欄位
        self.nperseg = int(bundle.get("nperseg", core.NPERSEG))
        self.win = int(self.window_seconds * self.fs)
        self.hop = max(1, int(hop_seconds * self.fs))
        self.ema, self.hi, self.lo = ema, hi, lo
        self.personal = None
        self.reset()

    def reset(self):
        self.buf = collections.deque(maxlen=self.win)
        self.since = 0
        self.n_total = 0
        self.p_smooth = None
        self.state = None

    # ---- optional personal calibration -------------------------------------
    def calibrate(self, relax, focus, skip_seconds=3.0, min_windows=5):
        """relax / focus: 一段連續的原始訊號 (1-D 陣列)，或多段 (list，例如遊戲內校正的兩段)。

        每段的前 skip_seconds 秒丟掉 (狀態轉換期)，各段分開切窗再合併，所以不會有窗跨過兩段的接縫。
        """
        X, y = [], []
        for segments, label in ((relax, 0), (focus, 1)):
            if isinstance(segments, np.ndarray) and segments.ndim == 1:
                segments = [segments]
            feats = np.vstack([
                core.recording_to_features(np.asarray(seg, dtype=np.float64)[int(skip_seconds * self.fs):],
                                           self.window_seconds, self.overlap_ratio, self.mode, self.nperseg)
                for seg in segments
            ])
            if len(feats) < min_windows:
                raise ValueError(f"{core.CLASS_NAMES[label]} 校正資料太短或無效，只得到 {len(feats)} 個窗，"
                                 f"至少需要 {min_windows} 個 (約 {int(self.window_seconds + 2 * min_windows)} 秒)")
            X.append(feats)
            y.append(np.full(len(feats), label))
        X, y = np.vstack(X), np.concatenate(y)
        self.personal = make_pipeline(
            StandardScaler(), LogisticRegression(C=float(self.bundle["personal_C"]), max_iter=1000)
        ).fit(X, y)
        return len(y)

    # ---- streaming ---------------------------------------------------------
    def push(self, samples):
        """餵入新取樣點；每累積 hop 個點且緩衝已滿，就回傳一筆結果 (list，可能為空)。"""
        samples = np.asarray(samples, dtype=np.float64).ravel()
        if samples.size == 0:
            return []
        self.buf.extend(samples)
        self.n_total += samples.size
        self.since += samples.size
        if len(self.buf) < self.win or self.since < self.hop:
            return []
        self.since %= self.hop
        return [self._predict()]

    def _predict(self):
        t = self.n_total / self.fs
        clean = core.preprocess_window(np.fromiter(self.buf, dtype=np.float64, count=self.win))
        if clean is None:    # 訊號中斷 / 全平 / 含 NaN
            return dict(t=t, valid=False, p_raw=None, p_focus=self.p_smooth, state=self.state)
        feat = core.window_features(clean, self.mode, self.nperseg)[None, :]
        p = float(self.pipe.predict_proba(feat)[0, 1])
        if self.personal is not None:
            w = float(self.bundle["blend_pop_weight"])
            p = w * p + (1 - w) * float(self.personal.predict_proba(feat)[0, 1])
        previous = self.p_smooth
        self.p_smooth = p if previous is None else self.ema * p + (1 - self.ema) * previous
        self.state = next_state(self.state, previous, self.p_smooth, self.hi, self.lo)
        return dict(t=t, valid=True, p_raw=p, p_focus=self.p_smooth, state=self.state)


def next_state(state, previous, p, hi, lo):
    """依 P(Focus) 的走向判斷狀態（不會在 lo~hi 之間每筆來回跳）。

    * 第一筆 (state 為 None)：p >= hi 為 Focus，否則 Relax。
    * P(Focus) 下降且 <= hi：Relax。
    * P(Focus) 上升且 >= lo：Focus。
    * 其他情況（持平、在門檻外往反方向動）維持原狀態。
    結果：高於 hi 一定是 Focus、低於 lo 一定是 Relax，lo~hi 之間跟著走向。
    """
    if state is None or previous is None:
        return "Focus" if p >= hi else "Relax"
    if p < previous and p <= hi:
        return "Relax"
    if p > previous and p >= lo:
        return "Focus"
    return state


# ====================================================================== sources
class ReplaySource:
    """把 txt 檔當成即時串流播放。speed=1 為即時速度，speed=0 為不等待 (最快)。"""

    def __init__(self, path, fs=core.FS, speed=1.0, chunk_seconds=0.1):
        self.data = np.atleast_1d(np.loadtxt(path))
        self.fs, self.speed = fs, speed
        self.n = max(1, int(chunk_seconds * fs))
        self.i = 0
        self.t0 = None

    def start(self):
        self.t0 = time.time()

    def read(self):
        if self.i >= len(self.data):
            return None
        chunk = self.data[self.i:self.i + self.n]
        self.i += len(chunk)
        if self.speed > 0:
            delay = self.t0 + (self.i / self.fs) / self.speed - time.time()
            if delay > 0:
                time.sleep(delay)
        return chunk

    def stop(self):
        pass


class QueueSource:
    """由別的執行緒 / callback 用 feed() 塞資料，主迴圈用 read() 取走。"""

    def __init__(self):
        self.q = queue.Queue()
        self.closed = False
        self.error = None
        self.n_fed = 0
        self.t_first = None

    def feed(self, value):
        if self.t_first is None:
            self.t_first = time.time()
        self.n_fed += 1
        self.q.put(float(value))

    def measured_rate(self):
        """實際收到的取樣率 (點/秒)；資料不足時回傳 None。"""
        if self.t_first is None or time.time() - self.t_first < 5:
            return None
        return self.n_fed / (time.time() - self.t_first)

    def clear(self):
        while not self.q.empty():
            try:
                self.q.get_nowait()
            except queue.Empty:
                break

    def read(self):
        items = []
        while True:
            try:
                items.append(self.q.get_nowait())
            except queue.Empty:
                break
        if not items and self.closed:
            return None
        return np.asarray(items, dtype=np.float64)

    def start(self):
        pass

    def stop(self):
        self.closed = True


class StdinSource(QueueSource):
    """每行一個數值 (原始 EEG)。"""

    def start(self):
        def worker():
            for line in sys.stdin:
                try:
                    self.feed(float(line.strip()))
                except ValueError:
                    pass
            self.closed = True
        threading.Thread(target=worker, daemon=True).start()


class BrainLinkSource(QueueSource):
    """
    BrainLink Lite / Pro (藍牙序列埠) + BrainLinkParser-Python (Macrotellect)。
    依官方 README 的介面實作：
        parser = BrainLinkParser(eeg_cb, eeg_extend_cb, gyro_cb, rr_cb, raw_cb)
        parser.parse(bytes)         # raw_cb(int) 每個原始取樣點呼叫一次
    使用前提：
      * BrainLinkParser.pyd (Windows) 或 .so (macOS) 放在同一個資料夾，且要用 Python 3.11 執行
        (官方 .pyd 連結的是 python311.dll，其他版本無法 import)。
      * pip install -r requirements-eeg.txt (含 pyserial)
      * Windows 要選「輸出 (outgoing)」的那個 COM 埠 (README 的 FAQ 有說明)。
    尚未用實機測試 (我沒有硬體)；接線邏輯用模擬的序列埠 / 解析器驗證過。
    """

    def __init__(self, port, baud=115200):
        super().__init__()
        self.port, self.baud = port, baud

    def _on_raw(self, raw_value):
        self.feed(raw_value)

    def start(self):
        import serial                              # pip install pyserial
        if str(HERE) not in sys.path:              # SDK 檔放在這個資料夾
            sys.path.insert(0, str(HERE))
        from BrainLinkParser import BrainLinkParser

        noop = lambda *a: None
        parser = BrainLinkParser(noop, noop, noop, noop, self._on_raw)
        ser = serial.Serial(self.port, self.baud, timeout=0.1)

        def worker():
            try:
                while not self.closed:
                    data = ser.read(ser.in_waiting or 1)
                    if data:
                        parser.parse(data)
            except Exception as exc:               # 藍牙斷線等
                self.error = exc
            finally:
                self.closed = True
                try:
                    ser.close()
                except Exception:
                    pass
        threading.Thread(target=worker, daemon=True).start()


# ====================================================================== helpers
def record_phase(source, seconds, fs, label):
    """即時錄一段校正資料並顯示倒數。"""
    if hasattr(source, "clear"):
        source.clear()
    buf, last_print = [], -1
    need = int(seconds * fs)
    while sum(len(b) for b in buf) < need:
        chunk = source.read()
        if chunk is None:
            raise RuntimeError("串流在校正過程中結束")
        if len(chunk):
            buf.append(chunk)
        else:
            time.sleep(0.01)
        done = int(sum(len(b) for b in buf) / fs)
        if done != last_print:
            last_print = done
            print(f"\r  {label}: {done:3d}/{int(seconds)} 秒", end="", flush=True)
    print()
    return np.concatenate(buf)[:need]


def bar(p, width=20):
    n = int(round(p * width))
    return "█" * n + "░" * (width - n)


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default="focus_relax_model.joblib",
                    help="模型檔；只寫檔名時會在 realtime_focus.py 所在資料夾尋找")
    ap.add_argument("--source", choices=["replay", "stdin", "brainlink"], default="replay")
    ap.add_argument("--file", help="replay 用的單欄 txt")
    ap.add_argument("--speed", type=float, default=1.0, help="replay 播放速度；0 = 不等待")
    ap.add_argument("--port", help="brainlink 序列埠，例如 COM5 或 /dev/rfcomm0")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--calibrate", type=float, default=0.0, help="即時個人校正：每個狀態錄幾秒 (建議 40；0=不校正)")
    ap.add_argument("--game-calibrate", type=float, nargs="?", default=0.0, const=game_calib.DEFAULT_SECONDS,
                    metavar="SECONDS",
                    help=f"由遊戲視窗指揮的個人校正：放鬆→專注→放鬆→專注，每段錄幾秒 (只寫 --game-calibrate = "
                         f"{game_calib.DEFAULT_SECONDS:g} 秒；需要 --udp)")
    ap.add_argument("--calib-relax", help="replay 模式的 Relax 校正檔")
    ap.add_argument("--calib-focus", help="replay 模式的 Focus 校正檔")
    mode = ap.add_mutually_exclusive_group()
    fast, slow = MODES["fast"], MODES["slow"]
    mode.add_argument("--fast", dest="mode", action="store_const", const="fast",
                      help=f"快速模式 (預設)：每 {fast['hop']:g} 秒輸出、不平滑 (hop {fast['hop']:g}, ema {fast['ema']:g}, "
                           f"hi {fast['hi']:g}, lo {fast['lo']:g})")
    mode.add_argument("--slow", dest="mode", action="store_const", const="slow",
                      help=f"慢速模式：每 {slow['hop']:g} 秒輸出、平滑 (hop {slow['hop']:g}, ema {slow['ema']:g}, "
                           f"hi {slow['hi']:g}, lo {slow['lo']:g})；狀態較穩但反應較慢")
    ap.set_defaults(mode=DEFAULT_MODE)
    ap.add_argument("--hop", type=float, help="輸出間隔 (秒)；預設依模式")
    ap.add_argument("--ema", type=float, help="P(Focus) 的指數平滑係數 (1=不平滑)；預設依模式")
    ap.add_argument("--hi", type=float,
                    help="P(Focus) 下降且 <= hi 時轉 Relax；第一筆 >= hi 才算 Focus；預設依模式")
    ap.add_argument("--lo", type=float, help="P(Focus) 上升且 >= lo 時轉 Focus；預設依模式")
    ap.add_argument("--udp", help="把每筆結果以 JSON 送到 host:port，例如 127.0.0.1:9000")
    return ap


def apply_mode(args):
    """--hop / --ema / --hi / --lo 沒有指定的，用 --fast / --slow 模式的值補上 (明確指定的優先)。"""
    for name, value in MODES[args.mode].items():
        if getattr(args, name) is None:
            setattr(args, name, value)
    return args


def main():
    # 輸出導向檔案 / pipe 時，Windows 用系統編碼 (例如 cp950)，進度條的 █░ 會讓 print 當掉。
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    ap = build_parser()
    args = apply_mode(ap.parse_args())
    if args.game_calibrate > 0 and not args.udp:
        ap.error("--game-calibrate 需要 --udp (遊戲透過同一個 UDP 通道指揮校正)")
    if args.game_calibrate > 0 and (args.calibrate > 0 or args.calib_relax or args.calib_focus):
        ap.error("--game-calibrate 不能和 --calibrate / --calib-relax / --calib-focus 一起用")

    bundle = joblib.load(resolve_model(args.model))
    engine = FocusEngine(bundle, hop_seconds=args.hop, ema=args.ema, hi=args.hi, lo=args.lo)
    print(f"模型: {bundle['model_name']}  (用 {bundle['n_subjects']} 人訓練, "
          f"LOSO 準確率 {bundle['loso_mean']:.3f} +/- {bundle['loso_std']:.3f})")
    print(f"模式: {args.mode} (每 {args.hop:g} 秒輸出, ema={args.ema:g}, hi={args.hi:g}, lo={args.lo:g})")

    if args.source == "replay":
        if not args.file:
            ap.error("--source replay 需要 --file")
        source = ReplaySource(args.file, speed=args.speed)
    elif args.source == "stdin":
        source = StdinSource()
    else:
        if not args.port:
            ap.error("--source brainlink 需要 --port")
        source = BrainLinkSource(args.port, args.baud)

    udp = None
    if args.udp:
        host, port = args.udp.rsplit(":", 1)
        udp = (socket.socket(socket.AF_INET, socket.SOCK_DGRAM), (host, int(port)))
        if args.game_calibrate > 0:
            # The game replies to this socket's address; bind it now so it can receive.
            loopback = host in ("127.0.0.1", "localhost")
            udp[0].bind(("127.0.0.1" if loopback else "", 0))
            udp[0].setblocking(False)

    def game_calibration():
        return game_calib.run_game_calibration(source, engine, udp[0], udp[1], args.game_calibrate)

    # ---- optional personal calibration
    started = False
    if args.calib_relax and args.calib_focus:
        n = engine.calibrate(np.loadtxt(args.calib_relax), np.loadtxt(args.calib_focus))
        print(f"已用校正檔訓練個人模型 ({n} 個窗)，與群體模型各占 {bundle['blend_pop_weight']:.0%} 混合")
    elif args.calibrate > 0:
        source.start()
        started = True
        input("\n【校正 1/2】請放鬆 (閉眼或看空白畫面)，準備好按 Enter 開始 ...")
        relax = record_phase(source, args.calibrate, engine.fs, "放鬆")
        input("【校正 2/2】請專注 (例如心算 / Stroop)，準備好按 Enter 開始 ...")
        focus = record_phase(source, args.calibrate, engine.fs, "專注")
        n = engine.calibrate(relax, focus)
        print(f"個人模型完成 ({n} 個窗)\n")
        if hasattr(source, "clear"):
            source.clear()
        engine.reset()
    if not started:
        source.start()

    rate_checked = False
    try:
        if args.game_calibrate > 0:
            game_calibration()                  # steps shown and driven from the game window
        print(f"\n即時判斷開始 (第一筆輸出需累積 {engine.window_seconds:.0f} 秒)；Ctrl-C 結束")
        while True:
            if args.game_calibrate > 0:
                commands = game_calib.poll_commands(udp[0])
                if any(cmd["cmd"] == game_calib.CMD_RESTART for cmd in commands):
                    game_calibration()          # the game asked to recalibrate (key C)
            chunk = source.read()
            if chunk is None:
                if getattr(source, "error", None):
                    print(f"\n資料來源中斷: {source.error}")
                break
            if not rate_checked and hasattr(source, "measured_rate"):
                rate = source.measured_rate()
                if rate is not None:
                    rate_checked = True
                    if abs(rate - engine.fs) > 0.1 * engine.fs:
                        print(f"\n警告: 實際取樣率約 {rate:.0f} Hz，與訓練資料的 {engine.fs} Hz 差異過大，"
                              f"特徵會失真，判斷結果不可信。")
                    else:
                        print(f"(實際取樣率約 {rate:.0f} Hz，正常)")
            if len(chunk) == 0:
                time.sleep(0.005)
                continue
            for r in engine.push(chunk):
                if r["valid"]:
                    print(f"[{r['t']:7.1f}s] {r['state']:5s} P(Focus)={r['p_focus']:.2f} |{bar(r['p_focus'])}|")
                else:
                    print(f"[{r['t']:7.1f}s] 訊號無效 (中斷 / 平坦 / NaN)，沿用上一筆")
                if udp:
                    udp[0].sendto(json.dumps(r).encode(), udp[1])
    except KeyboardInterrupt:
        pass
    except RuntimeError as exc:                 # the stream ended during an in-game calibration
        print(f"\n{exc} {getattr(source, 'error', None) or ''}")
    finally:
        source.stop()
        print("\n結束")


if __name__ == "__main__":
    main()

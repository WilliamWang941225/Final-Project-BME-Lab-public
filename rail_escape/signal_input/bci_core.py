"""
bci_core.py -- 共用的前處理與特徵擷取

訓練 (train_focus_relax.py) 和即時推論 (realtime_focus.py) 都 import 這個檔案，
確保兩邊算出來的特徵完全一致。內容對應 main.py 的最終流程：
  去 DC -> 1-40 Hz 4 階 Butterworth 帶通 (零相位) -> Welch PSD ->
  5 個 log10 頻帶功率 + Alpha/Gamma 比值，共 6 維。

特徵模式 (mode)
  "meanpsd": 先把 Welch 各子窗的功率平均，再取 log           (舊版，模型檔沒有標記時用這個)
  "logmean": 每個 Welch 子窗各自取 log，再平均；比值取 log    (新版，預設)
  差別：meanpsd 的功率平均會被高振幅片段主導，Focus -> Relax 的反應比 Relax -> Focus
  慢很多 (實測 4.5 秒 vs 1 秒)；logmean 兩個方向比較對稱。兩者逐窗準確率相當。

注意：只要改了這裡的任何參數，就必須重新訓練模型。
"""
import numpy as np
from scipy.signal import butter, sosfiltfilt, welch

FS = 512                      # BrainLink 取樣率 (Hz)
NPERSEG = 1024                # Welch 子窗 2 秒
NOVERLAP = 512
EPS = 1e-12

BANDS = {
    "delta": (1.0, 4.0),
    "theta": (4.0, 8.0),
    "alpha": (8.0, 13.0),
    "low_beta": (13.0, 20.0),
    "high_beta": (20.0, 30.0),
    "gamma": (30.0, 40.0),
}
LOG_BANDS = ("delta", "theta", "low_beta", "high_beta", "gamma")
RATIOS = (("alpha", "gamma"),)

FEATURE_NAMES = [f"log10_{b}" for b in LOG_BANDS] + [f"{a}/{b}" for a, b in RATIOS]
DEFAULT_MODE = "logmean"


def feature_names(mode=DEFAULT_MODE):
    if mode == "meanpsd":
        return FEATURE_NAMES
    return [f"log10_{b}" for b in LOG_BANDS] + [f"log10({a}/{b})" for a, b in RATIOS]
CLASS_NAMES = ("Relax", "Focus")   # label 0 = Relax, 1 = Focus

_trapz = getattr(np, "trapezoid", None) or np.trapz
_SOS = butter(4, [1.0, 40.0], btype="bandpass", fs=FS, output="sos")


def preprocess_window(x):
    """一個窗的時域前處理。無效窗 (含 NaN/Inf 或完全平坦) 回傳 None。"""
    x = np.asarray(x, dtype=np.float64).copy()
    if x.ndim != 1 or len(x) == 0 or not np.all(np.isfinite(x)) or np.ptp(x) == 0:
        return None
    x -= x.mean()
    return sosfiltfilt(_SOS, x)


def _band_powers(clean, average, nperseg=NPERSEG):
    f, psd = welch(
        clean, fs=FS, window="hann", nperseg=nperseg, noverlap=nperseg // 2,
        nfft=nperseg, detrend="constant", return_onesided=True,
        scaling="density", average=average,
    )
    return {name: float(_trapz(psd[(f >= lo) & (f <= hi)], f[(f >= lo) & (f <= hi)]))
            for name, (lo, hi) in BANDS.items()}


def window_features(clean, mode=DEFAULT_MODE, nperseg=NPERSEG):
    """前處理後的一個窗 -> 6 維特徵向量。nperseg = Welch 子窗長度 (取樣點)；
    5 秒窗用 1024 (2 秒子窗)，3 秒窗建議 512 (1 秒子窗)。"""
    if len(clean) < nperseg:
        raise ValueError(f"window has {len(clean)} samples, need >= {nperseg}")
    if mode == "meanpsd":
        p = _band_powers(clean, "mean", nperseg)
        feats = [np.log10(max(p[b], EPS)) for b in LOG_BANDS]
        feats += [p[a] / max(p[b], EPS) for a, b in RATIOS]
        return np.asarray(feats, dtype=np.float64)
    if mode != "logmean":
        raise ValueError(f"unknown feature mode: {mode}")
    step = nperseg // 2
    logs = []   # 每個 Welch 子窗各自的 log10 頻帶功率
    for start in range(0, len(clean) - nperseg + 1, step):
        p = _band_powers(clean[start:start + nperseg], "mean", nperseg)
        logs.append({k: np.log10(max(v, EPS)) for k, v in p.items()})
    m = {k: float(np.mean([d[k] for d in logs])) for k in BANDS}
    feats = [m[b] for b in LOG_BANDS] + [m[a] - m[b] for a, b in RATIOS]
    return np.asarray(feats, dtype=np.float64)


def sliding_windows(data, window_samples, hop_samples):
    """依序產生長度 window_samples、步長 hop_samples 的窗 (尾端不足就丟棄)。"""
    for start in range(0, len(data) - window_samples + 1, hop_samples):
        yield data[start:start + window_samples]


def recording_to_features(data, window_seconds=5.0, overlap_ratio=0.6, mode=DEFAULT_MODE, nperseg=NPERSEG):
    """一個錄音檔 (1-D 陣列) -> (n_windows, 6) 特徵。與 main.py 的切段方式相同。"""
    win = int(window_seconds * FS)
    hop = win - int(win * overlap_ratio)
    rows = []
    for w in sliding_windows(np.asarray(data, dtype=np.float64), win, hop):
        clean = preprocess_window(w)
        if clean is None:
            continue
        rows.append(window_features(clean, mode, nperseg))
    return np.asarray(rows, dtype=np.float64).reshape(-1, len(FEATURE_NAMES))

"""
EEG 部分的基準測試：給定一段固定的合成訊號，目前會算出什麼結果。
之後整合 / 重構時，這些數值就是比較基準；如果刻意改了特徵或模型，要連同這裡的數字一起更新並說明原因。

執行 (在 repo 根目錄):  python -m pytest tests/signal_input -q
或不裝 pytest:          python tests/signal_input/test_eeg_baseline.py
"""
import sys
from pathlib import Path

import numpy as np

SRC = Path(__file__).resolve().parents[2] / "rail_escape" / "signal_input"
sys.path.insert(0, str(SRC))

import bci_core as core                      # noqa: E402
from realtime_focus import FocusEngine       # noqa: E402
import joblib                                # noqa: E402


def synthetic_signal():
    """12 秒、512 Hz：10 Hz 正弦 (振幅 20) + 20 Hz 正弦 (振幅 6) + 高斯雜訊 (sd 5) + 直流 100，固定亂數種子。"""
    rng = np.random.default_rng(0)
    t = np.arange(512 * 12) / 512
    return 20 * np.sin(2 * np.pi * 10 * t) + 6 * np.sin(2 * np.pi * 20 * t) + rng.normal(0, 5, len(t)) + 100


def test_features_of_synthetic_signal():
    # 3 秒窗、重疊 0.6667、Welch 子窗 512 點 (3 秒版模型的設定)；6 維: 5 個 log10 頻帶功率 + log10(alpha/gamma)
    F = core.recording_to_features(synthetic_signal(), 3.0, 0.6667, "logmean", 512)
    assert F.shape == (10, 6)
    expected = [-0.512572, -0.475301, 0.917776, 0.958762, -0.31291, 2.620327]
    assert np.allclose(F[0], expected, atol=1e-4)


def test_engine_on_synthetic_stream():
    bundle = joblib.load(SRC / "focus_relax_model_3s.joblib")
    engine = FocusEngine(bundle, hop_seconds=1.0, ema=1.0, hi=0.5, lo=0.5)
    x = synthetic_signal()
    results = []
    for i in range(0, len(x), 128):          # 模擬分段到達的串流
        results += engine.push(x[i:i + 128])
    assert len(results) == 10                # 12 秒資料、3 秒窗、每秒一筆
    assert all(r["valid"] for r in results)
    assert all(0.0 <= r["p_raw"] <= 1.0 for r in results)
    # 目前模型對這段 (只有 10/20 Hz 正弦的合成訊號) 的輸出；容許少量差異 (不同 scikit-learn 版本)
    assert np.allclose([r["p_raw"] for r in results[:5]], [0.0019, 0.0016, 0.0016, 0.0021, 0.0024], atol=0.01)
    assert results[-1]["state"] == "Relax"


def test_flat_signal_is_invalid():
    bundle = joblib.load(SRC / "focus_relax_model_3s.joblib")
    engine = FocusEngine(bundle, hop_seconds=1.0)
    results = engine.push(np.zeros(512 * 4))
    assert results and not results[-1]["valid"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)

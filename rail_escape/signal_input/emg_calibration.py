"""
emg_calibration.py —— EMG 4 段校準的步驟定義與計算（終端機版與遊戲視窗版共用）

左手放鬆 → 左手用力 → 右手放鬆 → 右手用力；每段只記錄該手自己的通道。
放鬆取平均（雜訊底 rest），用力取 95 百分位（mvc，避免突波影響）。

只用標準函式庫，不依賴 numpy / pygame。
"""
from dataclasses import dataclass
from math import floor
from statistics import fmean

REST_SECONDS = 3.0
FLEX_SECONDS = 3.0
WEAK_RATIO = 1.5          # mvc <= rest * 1.5：用力與放鬆差距太小


@dataclass(frozen=True)
class EMGStep:
    hand: str             # "left" / "right"
    kind: str             # "rest" / "flex"
    zh: str
    en: str

    @property
    def seconds(self) -> float:
        return REST_SECONDS if self.kind == "rest" else FLEX_SECONDS

    @property
    def short(self) -> tuple[str, str]:
        """短名稱 (中, 英)，例如 ("左手放鬆", "Left rest")。"""
        zh = ("左手" if self.hand == "left" else "右手") + ("放鬆" if self.kind == "rest" else "用力")
        en = ("Left" if self.hand == "left" else "Right") + (" rest" if self.kind == "rest" else " flex")
        return zh, en


EMG_STEPS = (
    EMGStep("left", "rest", "請讓「左手」完全放鬆（右手維持實際遊玩的姿勢）",
            "Relax your LEFT hand completely (keep the right hand in its playing pose)"),
    EMGStep("left", "flex", "請用「左手」盡全力收縮，並持續用力",
            "Squeeze your LEFT hand as hard as you can and hold it"),
    EMGStep("right", "rest", "請讓「右手」完全放鬆（左手維持實際遊玩的姿勢）",
            "Relax your RIGHT hand completely (keep the left hand in its playing pose)"),
    EMGStep("right", "flex", "請用「右手」盡全力收縮，並持續用力",
            "Squeeze your RIGHT hand as hard as you can and hold it"),
)


def rest_value(values) -> float:
    """放鬆時的 RMS：平均值。"""
    return float(fmean(values))


def flex_value(values, percentile: float = 95.0) -> float:
    """最大用力的 RMS：線性內插的百分位數（與 numpy.percentile 預設相同）。"""
    ordered = sorted(float(value) for value in values)
    if not ordered:
        raise ValueError("沒有資料可以計算百分位數")
    position = (len(ordered) - 1) * percentile / 100
    low = floor(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def step_value(step: EMGStep, values) -> float:
    return rest_value(values) if step.kind == "rest" else flex_value(values)


def weak_contrast(rest: float, mvc: float) -> bool:
    """用力與放鬆差距太小：多半是電極接觸不良或增益不足。"""
    return mvc <= rest * WEAK_RATIO

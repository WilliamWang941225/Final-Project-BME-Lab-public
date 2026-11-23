"""Create input sources from command-line names without importing pygame."""

from .base import BrainSource, ForceSource, InputSourceError


def create_brain_source(spec: str = "keyboard") -> BrainSource:
    """``keyboard`` for 1/2/3 mock input, or ``udp`` / ``udp:PORT`` for realtime_focus.py.

    The EEG source is wrapped so key 3 still selects Stroop, which the
    Focus/Relax classifier cannot report.
    """
    kind, _, port_text = spec.lower().partition(":")
    if kind == "keyboard" and not port_text:
        from .keyboard import KeyboardBrain
        return KeyboardBrain()
    if kind != "udp":
        raise InputSourceError(f"未知的腦波來源 {spec!r}：請用 keyboard、udp 或 udp:9000")
    from .eeg_udp import DEFAULT_PORT, EEGBrainSource
    try:
        port = int(port_text) if port_text else DEFAULT_PORT
    except ValueError:
        raise InputSourceError(f"腦波來源的埠號不是數字：{spec!r}") from None
    if not 0 <= port <= 65535:
        raise InputSourceError(f"腦波來源的埠號超出範圍：{port}")
    try:
        source = EEGBrainSource(port)
    except OSError as exc:
        raise InputSourceError(f"無法在 UDP {port} 接收腦波資料（埠可能已被其他程式使用）：{exc}") from exc
    from .keyboard import StroopOverrideBrain
    return StroopOverrideBrain(source)


def create_force_source(spec: str = "keyboard", *, rest_threshold: float) -> ForceSource:
    """``keyboard`` for F/J mock input, otherwise a serial port such as ``COM5``.

    ``rest_threshold`` is the game's ``force_off``; hardware sources use it to
    decide when the player is at rest (``ForceStatus.release_required``).
    Serial EMG lives in ``rail_escape/inputs/emg_serial.py`` and needs
    ``requirements-hardware.txt``.
    """
    if spec.lower() == "keyboard":
        from .keyboard import KeyboardForce
        return KeyboardForce()
    try:
        from .emg_serial import EMGSerialForce
    except ModuleNotFoundError as exc:
        raise InputSourceError(
            f"EMG 輸入缺少套件 {exc.name}，請執行 pip install -r requirements-hardware.txt") from exc
    try:
        return EMGSerialForce(spec, rest_threshold=rest_threshold)
    except InputSourceError:
        raise
    except (OSError, RuntimeError) as exc:   # serial.SerialException is an OSError
        raise InputSourceError(f"無法開啟 EMG 序列埠 {spec}：{exc}") from exc

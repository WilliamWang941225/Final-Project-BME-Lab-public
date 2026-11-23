"""Create input sources from command-line names without importing pygame."""

from .base import ForceSource, InputSourceError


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

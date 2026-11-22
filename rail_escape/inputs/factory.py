"""Create input sources from command-line names without importing pygame."""

from .base import ForceSource, InputSourceError

EMG_MODULE = __package__ + ".emg_serial"


def create_force_source(spec: str = "keyboard", *, rest_threshold: float) -> ForceSource:
    """``keyboard`` for F/J mock input, otherwise a serial port such as ``COM5``.

    ``rest_threshold`` is the game's ``force_off``; hardware sources use it to
    decide when the player is at rest (``ForceStatus.release_required``).

    The EMG receiver lives in ``rail_escape/inputs/emg_serial.py`` and must
    provide ``EMGSerialForce(port, *, rest_threshold)`` implementing
    ``ForceSource``.
    """
    if spec.lower() == "keyboard":
        from .keyboard import KeyboardForce
        return KeyboardForce()
    try:
        from .emg_serial import EMGSerialForce
    except ModuleNotFoundError as exc:
        if exc.name == EMG_MODULE:
            raise InputSourceError(
                "EMG 序列輸入尚未合併（需要 rail_escape/inputs/emg_serial.py）。"
                "目前請使用 --emg keyboard。") from exc
        raise InputSourceError(
            f"EMG 輸入缺少套件 {exc.name}，請執行 pip install -r requirements-hardware.txt") from exc
    return EMGSerialForce(spec, rest_threshold=rest_threshold)

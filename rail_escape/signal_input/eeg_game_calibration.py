"""
eeg_game_calibration.py —— 由遊戲視窗操作的腦波個人校正（UDP 協定 + 腦波端流程）

realtime_focus.py --game-calibrate --udp 127.0.0.1:9000 時（每段預設 20 秒），校正不在終端機按 Enter，
而是由遊戲視窗指揮。兩邊共用同一個 UDP 通道（遊戲回覆到狀態封包的來源位址，不需要第二個埠）：

腦波程式 → 遊戲（約每 0.25 秒一筆）
    {"type": "calibration", "step": "relax"|"focus",
     "status": "waiting"|"recording"|"review"|"fitting"|"failed"|"done",
     "done": 已錄秒數, "total": 每段秒數, "message": 說明或錯誤訊息}
    校正完成後照常送出判斷結果 {"t": ..., "valid": ..., "p_focus": ..., "state": ...}（沒有 "type"）。

遊戲 → 腦波程式
    {"cmd": "record", "step": "relax"|"focus"}   開始錄這一段（review 時錄 focus = 只重錄專注）
    {"cmd": "fit"}                               review 時：專注那段可用，建立個人模型
    {"cmd": "skip"}                              略過校正，用群體模型（也丟掉之前的個人模型）
    {"cmd": "restart"}                           從放鬆重新校正（判斷中也可以）；遊戲每次開啟都會先送這個

流程：放鬆 (閉眼) → 專注 (注視亮點、變暗時按 Space) → review：遊戲依命中率決定 fit 或重錄專注。
Stroop 不校正。

這個檔案只在 run_game_calibration() 內 import numpy，遊戲端只用到協定常數與函式。
"""
import json
import time

TYPE = "calibration"
RELAX, FOCUS = "relax", "focus"
STEPS = (RELAX, FOCUS)
WAITING, RECORDING, REVIEW, FITTING, FAILED, DONE = "waiting", "recording", "review", "fitting", "failed", "done"
CMD_RECORD, CMD_FIT, CMD_SKIP, CMD_RESTART = "record", "fit", "skip", "restart"
COMMANDS = (CMD_RECORD, CMD_FIT, CMD_SKIP, CMD_RESTART)
DEFAULT_SECONDS = 20.0         # --game-calibrate without a number
STATUS_INTERVAL = 0.25


def status_message(step, state, done=0.0, total=0.0, message=None):
    return {"type": TYPE, "step": step, "status": state, "done": round(float(done), 2),
            "total": float(total), "message": message}


def is_status(msg) -> bool:
    return isinstance(msg, dict) and msg.get("type") == TYPE


def command(cmd, step=None):
    msg = {"cmd": cmd}
    if step is not None:
        msg["step"] = step
    return msg


def encode(msg) -> bytes:
    return json.dumps(msg).encode("utf-8")


def parse_command(data: bytes):
    """一筆遊戲指令；格式不對就回傳 None。"""
    try:
        msg = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(msg, dict) or msg.get("cmd") not in COMMANDS:
        return None
    if msg["cmd"] == CMD_RECORD and msg.get("step") not in STEPS:
        return None
    return msg


def poll_commands(sock):
    """讀出所有待處理的遊戲指令（非阻塞）。"""
    commands = []
    while True:
        try:
            data, _ = sock.recvfrom(4096)
        except BlockingIOError:
            break
        except ConnectionResetError:     # Windows：上一筆送到還沒開的埠，忽略
            continue
        except OSError:
            break
        cmd = parse_command(data)
        if cmd is not None:
            commands.append(cmd)
    return commands


def run_game_calibration(source, engine, sock, addr, seconds, *, clock=time.monotonic, sleep=time.sleep,
                         log=print):
    """依遊戲指令錄 Relax / Focus 各 seconds 秒並訓練個人模型。

    專注那段錄完後進入 review，等遊戲判斷命中率：fit 才建模型，record focus 則只重錄專注。
    回傳 True = 完成個人校正，False = 遊戲選擇略過。source.read() 回傳 None (串流結束) 時丟出 RuntimeError。
    """
    import numpy as np

    need = int(seconds * engine.fs)
    step, state, message = 0, WAITING, None
    buf, recordings = [], {}
    last_status = None

    def send(msg):
        try:
            sock.sendto(encode(msg), addr)
        except OSError:                    # 遊戲還沒開：之後會再送
            pass

    def clear():
        if hasattr(source, "clear"):
            source.clear()

    log(f"\n等待遊戲視窗開始腦波校正（每段 {seconds:g} 秒）…")
    while True:
        for cmd in poll_commands(sock):
            if cmd["cmd"] == CMD_SKIP:
                engine.personal = None     # 「用群體模型」：之前校正留下的個人模型也不用
                send(status_message(STEPS[step], DONE, total=seconds, message="skipped"))
                log("遊戲選擇略過校正，使用群體模型")
                return False
            if cmd["cmd"] == CMD_RESTART:
                step, state, message, buf = 0, WAITING, None, []
                recordings.clear()
            elif (cmd["cmd"] == CMD_RECORD and cmd["step"] == STEPS[step]
                  and (state == WAITING or (state == REVIEW and step == 1))):
                clear()
                buf, state = [], RECORDING
                log(f"錄製「{'放鬆' if step == 0 else '專注'}」{seconds:g} 秒…")
            elif cmd["cmd"] == CMD_FIT and state == REVIEW:
                send(status_message(FOCUS, FITTING, total=seconds))
                try:
                    n = engine.calibrate(recordings[RELAX], recordings[FOCUS])
                except ValueError as exc:
                    step, state, message = 0, FAILED, str(exc)
                    recordings.clear()
                    log(f"校正失敗：{exc}")
                else:
                    send(status_message(FOCUS, DONE, seconds, seconds, message=f"{n}"))
                    log(f"個人模型完成 ({n} 個窗)")
                    clear()
                    engine.reset()
                    return True

        chunk = source.read()
        if chunk is None:
            raise RuntimeError("串流在校正過程中結束")
        got = 0
        if state == RECORDING:
            if len(chunk):
                buf.append(np.asarray(chunk, dtype=np.float64))
            got = sum(len(b) for b in buf)
            if got >= need:
                recordings[STEPS[step]] = np.concatenate(buf)[:need]
                buf = []
                if step == 0:
                    step, state = 1, WAITING
                else:
                    state = REVIEW
                    log("專注錄製完成，等待遊戲確認命中率…")
        elif hasattr(source, "clear"):
            source.clear()                 # 等待指令時丟掉累積的資料

        now = clock()
        if last_status is None or now - last_status >= STATUS_INTERVAL:
            if state == RECORDING:
                done = min(got, need) / engine.fs
            else:
                done = seconds if state == REVIEW else 0.0
            send(status_message(STEPS[step], state, done, seconds, message))
            last_status = now
        if len(chunk) == 0:
            sleep(0.005)

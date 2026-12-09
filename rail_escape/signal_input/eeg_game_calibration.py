"""
eeg_game_calibration.py —— 由遊戲視窗操作的腦波個人校正（UDP 協定 + 腦波端流程）

realtime_focus.py --game-calibrate --udp 127.0.0.1:9000 時（每段預設 20 秒），校正不在終端機按 Enter，
而是由遊戲視窗指揮。兩邊共用同一個 UDP 通道（遊戲回覆到狀態封包的來源位址，不需要第二個埠）：

腦波程式 → 遊戲（約每 0.25 秒一筆）
    {"type": "calibration", "step": "relax"|"focus", "stage": 第幾段 (1 起算), "stages": 總段數,
     "status": "waiting"|"recording"|"review"|"fitting"|"failed"|"done",
     "done": 已錄秒數, "total": 每段秒數, "message": 說明或錯誤訊息}
    校正完成後照常送出判斷結果 {"t": ..., "valid": ..., "p_focus": ..., "state": ...}（沒有 "type"）。

遊戲 → 腦波程式（"stage" 不是目前這一段的指令會被忽略，避免晚到的重送作用在後面的段落）
    {"cmd": "record", "step": "relax"|"focus", "stage": n}   開始錄這一段（review 時 = 只重錄這段專注）
    {"cmd": "accept", "stage": n}                          review 時：這段專注可用；還有下一段就往下，最後一段則建立個人模型
    {"cmd": "skip"}                                        略過校正，用群體模型（也丟掉之前的個人模型）
    {"cmd": "restart"}                                     從第 1 段重新校正（判斷中也可以）；遊戲每次開啟都會先送這個

流程（SEQUENCE）：放鬆 → 專注 → 放鬆 → 專注，每段 N 秒，所以每類共 2N 秒。
放鬆閉眼；專注注視紅點、紅點消失就按 Space。每段專注錄完進入 review：遊戲依命中率送 accept 或重錄這段專注。
Stroop 不校正。

這個檔案只在 run_game_calibration() 內 import numpy，遊戲端只用到協定常數與函式。
"""
import json
import time

TYPE = "calibration"
RELAX, FOCUS = "relax", "focus"
STEPS = (RELAX, FOCUS)
SEQUENCE = (RELAX, FOCUS, RELAX, FOCUS)      # the stages, in order; each class is recorded twice
STAGES = len(SEQUENCE)
WAITING, RECORDING, REVIEW, FITTING, FAILED, DONE = "waiting", "recording", "review", "fitting", "failed", "done"
CMD_RECORD, CMD_ACCEPT, CMD_SKIP, CMD_RESTART = "record", "accept", "skip", "restart"
COMMANDS = (CMD_RECORD, CMD_ACCEPT, CMD_SKIP, CMD_RESTART)
DEFAULT_SECONDS = 20.0         # --game-calibrate without a number: seconds per stage
STATUS_INTERVAL = 0.25


def status_message(step, state, done=0.0, total=0.0, message=None, stage=1, stages=STAGES):
    return {"type": TYPE, "step": step, "stage": int(stage), "stages": int(stages), "status": state,
            "done": round(float(done), 2), "total": float(total), "message": message}


def is_status(msg) -> bool:
    return isinstance(msg, dict) and msg.get("type") == TYPE


def command(cmd, step=None, stage=None):
    msg = {"cmd": cmd}
    if step is not None:
        msg["step"] = step
    if stage is not None:
        msg["stage"] = int(stage)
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
    stage = msg.get("stage")
    if stage is not None and (type(stage) is not int or not 1 <= stage <= STAGES):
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
    """依遊戲指令依序錄 SEQUENCE 的每一段 (放鬆 → 專注 → 放鬆 → 專注，各 seconds 秒) 並訓練個人模型。

    每段專注錄完後進入 review，等遊戲判斷命中率：accept 才往下一段 (最後一段則建模型)，
    record focus 則只重錄這段專注。
    回傳 True = 完成個人校正，False = 遊戲選擇略過。source.read() 回傳 None (串流結束) 時丟出 RuntimeError。
    """
    import numpy as np

    need = int(seconds * engine.fs)
    idx, state, message = 0, WAITING, None      # idx: 目前這一段在 SEQUENCE 的位置
    buf, segments = [], [None] * STAGES
    last_status = None

    def status(state, done=0.0, message=None):
        return status_message(SEQUENCE[idx], state, done, seconds, message, stage=idx + 1)

    def for_this_stage(cmd):
        return cmd.get("stage") in (None, idx + 1)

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
                send(status(DONE, message="skipped"))
                log("遊戲選擇略過校正，使用群體模型")
                return False
            if cmd["cmd"] == CMD_RESTART:
                idx, state, message, buf = 0, WAITING, None, []
                segments = [None] * STAGES
            elif not for_this_stage(cmd):
                continue                   # 晚到的重送，屬於別的段落
            elif (cmd["cmd"] == CMD_RECORD and cmd["step"] == SEQUENCE[idx]
                  and (state == WAITING or (state == REVIEW and SEQUENCE[idx] == FOCUS))):
                clear()
                buf, state = [], RECORDING
                log(f"錄製「{'放鬆' if SEQUENCE[idx] == RELAX else '專注'}」({idx + 1}/{STAGES}) {seconds:g} 秒…")
            elif cmd["cmd"] == CMD_ACCEPT and state == REVIEW and idx + 1 < STAGES:
                idx, state = idx + 1, WAITING          # this focus stage is good: on to the next stage
            elif cmd["cmd"] == CMD_ACCEPT and state == REVIEW:
                send(status(FITTING))                  # the last stage: build the personal model
                relax = [seg for seg, kind in zip(segments, SEQUENCE) if kind == RELAX]
                focus = [seg for seg, kind in zip(segments, SEQUENCE) if kind == FOCUS]
                try:
                    n = engine.calibrate(relax, focus)
                except ValueError as exc:
                    idx, state, message = 0, FAILED, str(exc)
                    segments = [None] * STAGES
                    log(f"校正失敗：{exc}")
                else:
                    send(status(DONE, seconds, message=f"{n}"))
                    log(f"個人模型完成 ({n} 個窗，每類 {len(relax)} 段)")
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
                segments[idx] = np.concatenate(buf)[:need]
                buf = []
                if SEQUENCE[idx] == RELAX:
                    idx, state = idx + 1, WAITING
                else:
                    state = REVIEW
                    log(f"專注 ({idx + 1}/{STAGES}) 錄製完成，等待遊戲確認命中率…")
        elif hasattr(source, "clear"):
            source.clear()                 # 等待指令時丟掉累積的資料

        now = clock()
        if last_status is None or now - last_status >= STATUS_INTERVAL:
            if state == RECORDING:
                done = min(got, need) / engine.fs
            else:
                done = seconds if state == REVIEW else 0.0
            send(status(state, done, message))
            last_status = now
        if len(chunk) == 0:
            sleep(0.005)

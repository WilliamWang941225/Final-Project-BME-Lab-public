"""
brain_receiver.py -- 遊戲端接收 realtime_focus.py 送來的專注 / 放鬆結果

realtime_focus.py 加 --udp 127.0.0.1:9000 之後，每次輸出會送一筆 JSON 到這個埠：
    {"t": 12.5, "valid": true, "p_raw": 0.71, "p_focus": 0.68, "state": "Focus"}

這個檔案不依賴 pygame，也可以用在別的遊戲引擎或一般 Python 程式。

用法 (放在遊戲主迴圈)：
    brain = BrainReceiver(port=9000)
    while running:
        dt = clock.tick(60) / 1000
        brain.update(dt)                 # 每個 frame 呼叫一次，會把收到的封包全部讀掉
        if brain.connected:
            speed = brain.display        # 0~1，已對 60 FPS 做平滑，適合直接控制畫面
            if brain.state == "Focus": ...
        else:
            # 還沒收到資料，或超過 timeout 秒沒更新 (藍牙斷線 / 程式沒開)
            ...
"""
import json
import math
import socket
import time


class BrainReceiver:
    def __init__(self, port=9000, host="127.0.0.1", timeout=2.0):
        self.timeout = timeout
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((host, port))
        self.sock.setblocking(False)

        self.p_focus = None      # 最新一筆 P(Focus)，0~1；還沒收到則為 None
        self.state = None        # "Focus" / "Relax" / None
        self.valid = False       # 最新一筆的訊號是否有效 (False = 訊號中斷 / 平坦)
        self.display = 0.5       # 給畫面用的平滑值 (每 frame 向 p_focus 靠近)
        self.t_last = None       # 最後一次收到封包的時間 (time.time())
        self.n_received = 0
        self.n_predictions = 0   # 判斷結果封包的數量 (不含校正狀態)
        self.calibration = None  # 最新一筆遊戲內校正狀態 (realtime_focus.py --game-calibrate)，沒有則為 None
        self.peer = None         # 腦波程式的位址；send() 會回覆到這裡

    # ---- status ------------------------------------------------------------
    @property
    def age(self):
        """距離上一次收到資料多少秒；從未收到則為 None。"""
        return None if self.t_last is None else time.time() - self.t_last

    @property
    def connected(self):
        """最近 timeout 秒內有收到資料。"""
        a = self.age
        return a is not None and a <= self.timeout

    @property
    def is_focus(self):
        return self.connected and self.state == "Focus"

    # ---- main call ---------------------------------------------------------
    def update(self, dt=0.0, tau=0.4):
        """讀取所有待處理封包，並更新平滑值。dt = 距上個 frame 的秒數，tau = 平滑時間常數 (秒)。"""
        while True:
            try:
                data, addr = self.sock.recvfrom(4096)
            except BlockingIOError:
                break
            except ConnectionResetError:     # Windows 偶爾會在 UDP 丟這個，忽略
                continue
            except OSError:
                break
            try:
                msg = json.loads(data.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            if not isinstance(msg, dict):
                continue
            self.t_last = time.time()
            self.n_received += 1
            self.peer = addr
            if msg.get("type") == "calibration":     # 校正狀態，不是判斷結果
                self.calibration = msg
                continue
            self.n_predictions += 1
            self.valid = bool(msg.get("valid", False))
            if msg.get("p_focus") is not None:
                self.p_focus = float(msg["p_focus"])
            if msg.get("state") is not None:
                self.state = msg["state"]
        if self.p_focus is not None and dt > 0:
            self.display += (self.p_focus - self.display) * (1.0 - math.exp(-dt / tau))
        return self.state

    def send(self, msg):
        """回覆一筆 JSON 給腦波程式 (例如遊戲內校正的指令)。還沒收到過封包就回傳 False。"""
        if self.peer is None:
            return False
        try:
            self.sock.sendto(json.dumps(msg).encode("utf-8"), self.peer)
        except OSError:
            return False
        return True

    def close(self):
        self.sock.close()

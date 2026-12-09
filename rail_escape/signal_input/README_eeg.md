# EEG 專注 / 放鬆 即時判斷（signal_input）

用 BrainLink（單通道 Fp1，512 Hz）即時判斷使用者目前是「專注 (Focus)」還是「放鬆 (Relax)」，
再把結果用 UDP 傳給遊戲。模型用 21 人的實驗資料訓練，逐窗判斷，不使用 B-1 後處理（B-1 需要整批資料與已知類別比例，無法即時使用）。

## 1. 檔案一覽

| 檔案 | 用途 |
|---|---|
| `realtime_focus.py` | 即時判斷主程式：讀 EEG 串流 → 算特徵 → 輸出 P(Focus) 與狀態，可選 UDP 送出 |
| `brain_receiver.py` | 遊戲端的 UDP 接收類別（不依賴 pygame）；也接收遊戲內校正的狀態、回送指令 |
| `eeg_game_calibration.py` | `--game-calibrate`：由遊戲視窗指揮個人校正的 UDP 協定與錄製流程 |
| `pygame_eeg_demo.py` | 最小的 pygame 範例：球與能量條跟著專注程度移動 |
| `bci_core.py` | 共用的前處理與特徵擷取（訓練與即時都用這個，確保特徵一致） |
| `train_focus_relax.py` | 用多位受試者的資料訓練模型並評估 |
| `focus_relax_model.joblib` | 5 秒窗模型（較準） |
| `focus_relax_model_3s.joblib` | 3 秒窗模型（反應較快） |
| `results_focus_relax.txt`、`results_focus_relax_3s.txt` | 5 秒窗、3 秒窗模型的評估結果（3 秒窗結果最後一行的 `model_3s.joblib` 是訓練時的檔名，之後改名為 `focus_relax_model_3s.joblib`） |
| `../../requirements-eeg.txt` | 需要的 Python 套件（版本已固定） |
| `../../tests/signal_input/test_eeg_baseline.py` | 基準測試（固定合成訊號 → 固定輸出） |

## 2. 安裝

在 repo 根目錄、專案的虛擬環境中：

```
pip install -r requirements-eeg.txt
```

遊戲使用的是 `pygame-ce`（已在 `requirements.txt`）；**不要另外 `pip install pygame`**，兩者會裝進同一個 `pygame` 資料夾而互相覆蓋。

連接真實 BrainLink 還需要官方 SDK：從 GitHub 的 `Macrotellect/BrainLinkParser-Python` 下載
`BrainLinkParser.pyd`（Windows）或 `BrainLinkParser.so`（macOS），**放在和 `realtime_focus.py` 同一個資料夾**。
<!-- SDK 檔不要提交到 Git（`*.pyd`、`*.so` 已在 `.gitignore`）。 -->

### 接頭戴裝置時要另開一個 Python 3.11 環境

官方的 `BrainLinkParser.pyd` 連結的是 `python311.dll`，**只能在 Python 3.11 載入**；遊戲的 `.venv` 是 Python 3.12，所以
`realtime_focus.py --source brainlink` 要在另一個 3.11 環境執行，再用 UDP 把結果傳給遊戲（兩個程式本來就分開跑）：

```
py -3.11 -m venv .venv-eeg
.venv-eeg\Scripts\python.exe -m pip install -r requirements-eeg.txt
.venv-eeg\Scripts\python.exe rail_escape/signal_input/realtime_focus.py --source brainlink --port <COM埠> ...
```

`requirements-eeg.txt` 會依 Python 版本挑套件：3.11 用 numpy 2.4.6、scipy 1.17.1（numpy 2.5、scipy 1.18 沒有 3.11 版），
scikit-learn 一律 1.9.1。這個 3.11 環境不需要 pygame-ce 或 shapely。`--source replay` / `stdin` 不需要 SDK，在遊戲的 `.venv` 也能跑。

模型檔是用 scikit-learn 1.9.1 存的（`requirements-eeg.txt` 已固定這個版本），換了版本可能載入失敗；遇到時用第 6 節重新訓練即可。

## 3. 找到你電腦的序列埠（每台電腦不同）

先把 BrainLink 與電腦藍牙配對，再找出它的序列埠，之後的 `--port` 就填這個。

- **Windows：** 配對後會出現**兩個**藍牙 COM 埠，要選「輸出 (outgoing)」那個。判斷方式：
  藍牙設定 → 更多藍牙選項 → COM 連接埠分頁，看哪一個方向是「傳出」。也可以在裝置管理員的「連接埠 (COM 和 LPT)」看有哪些 COM 埠。
  配對時若出現兩個 BrainLink 名稱，選名稱前面有耳機圖示的那個。
- **macOS：** 終端機執行 `ls /dev/cu.*`，通常是 `/dev/cu.BrainLink_Pro` 這類路徑。
- **Linux：** 通常是 `/dev/rfcomm0`。
- 重新配對或換 USB 孔後，埠號可能改變，連不上時重新確認一次。

下面所有範例用 `<COM埠>` 代表你查到的那個。

## 4. 即時判斷：`realtime_focus.py`

### 運作方式

保留最近 N 秒（5 秒或 3 秒，由模型決定）的原始訊號，每隔 `--hop` 秒（預設的快速模式 0.5 秒，`--slow` 為 1 秒）算一次 6 維特徵
（5 個 log10 頻帶功率 + log10(Alpha/Gamma)），丟進模型得到 P(Focus)（0 到 1），再平滑，並依 P(Focus) 的走向判斷狀態
（`--hi` / `--lo`，見下表）。
第一筆輸出要等累積滿一個窗（3 或 5 秒）。

### 常用指令

```
# 搭配遊戲：接 BrainLink，個人校正（放鬆→專注→放鬆→專注，每段 20 秒）顯示在遊戲視窗、由遊戲指揮，完成後輸出送給遊戲
python rail_escape/signal_input/realtime_focus.py --model focus_relax_model_3s.joblib --source brainlink --port <COM埠> --game-calibrate --udp 127.0.0.1:9000

# 不開遊戲：在終端機按 Enter 做個人校正（每個狀態 40 秒）
python rail_escape/signal_input/realtime_focus.py --model focus_relax_model_3s.joblib --source brainlink --port <COM埠> --calibrate 40

# 不校正，直接用群體模型；慢速模式（每 1 秒一筆、平滑，狀態較穩但反應較慢）
python rail_escape/signal_input/realtime_focus.py --model focus_relax_model_3s.joblib --source brainlink --port <COM埠> --slow

# 沒有頭戴裝置時，用錄好的檔案當串流測試 (--speed 0 = 不等待)
python rail_escape/signal_input/realtime_focus.py --model focus_relax_model_3s.joblib --source replay --file 某個錄音.txt --speed 0

# 重播 + 用檔案做個人校正
python rail_escape/signal_input/realtime_focus.py --model focus_relax_model_3s.joblib --source replay --file test.txt --calib-relax relax.txt --calib-focus focus.txt

# 從標準輸入讀 (每行一個原始取樣值)，可接任何自己的擷取程式
python rail_escape/signal_input/realtime_focus.py --model focus_relax_model_3s.joblib --source stdin < raw_values.txt
```

以上都在 repo 根目錄執行；`--model` 只寫檔名時，會到 `realtime_focus.py` 所在的資料夾找模型檔，所以在任何資料夾執行都可以。

### 參數

| 參數 | 說明 | 預設 |
|---|---|---|
| `--model` | 模型檔 | `focus_relax_model.joblib`（5 秒窗） |
| `--source` | `brainlink` / `replay` / `stdin` | `replay` |
| `--port` | BrainLink 序列埠（見第 3 節） | 無，`brainlink` 時必填 |
| `--baud` | 序列埠鮑率 | 115200 |
| `--file` | `replay` 用的單欄 txt（512 Hz） | |
| `--speed` | `replay` 播放速度，0 = 最快 | 1 |
| `--calibrate N` | 即時個人校正：放鬆、專注各錄 N 秒（建議 40） | 0（不校正） |
| `--calib-relax` / `--calib-focus` | `replay` 模式的校正檔 | |
| `--game-calibrate [N]` | 由遊戲視窗指揮的個人校正：放鬆 → 專注 → 放鬆 → 專注，每段 N 秒（只寫 `--game-calibrate` = 20 秒，每類共 40 秒）；需要 `--udp`，不能和上面兩種校正同時用 | 不使用 |
| `--fast` | 快速模式：`--hop 0.5 --ema 1 --hi 0.85 --lo 0.65`（每 0.5 秒一筆、不平滑） | **預設** |
| `--slow` | 慢速模式：`--hop 1 --ema 0.5 --hi 0.8 --lo 0.65`（每 1 秒一筆、平滑，狀態較穩但反應較慢）；不能和 `--fast` 同時用 | 關 |
| `--hop` | 輸出間隔（秒） | 依模式（0.5 / 1.0） |
| `--ema` | P(Focus) 指數平滑係數，1 = 不平滑 | 依模式（1 / 0.5） |
| `--hi` / `--lo` | 狀態門檻（看 P(Focus) 的走向）：下降且 ≤hi 轉 Relax、上升且 ≥lo 轉 Focus；高於 hi 一定是 Focus、低於 lo 一定是 Relax；第一筆 ≥hi 才算 Focus | 依模式（0.85 / 0.65、0.8 / 0.65） |
| `--udp host:port` | 把每筆結果以 JSON 送出 | 不送 |

`--hop` / `--ema` / `--hi` / `--lo` 有明確指定時會覆蓋模式的值，例如 `--slow --hi 0.9`。啟動時會印出目前的模式與數值。

### 個人校正

加 `--calibrate 40` 後，程式會提示：先請使用者**放鬆**（閉眼或看空白畫面）按 Enter，錄 40 秒；再請**專注**（例如心算、Stroop）按 Enter，錄 40 秒。
每段的前 3 秒會丟掉（狀態轉換期）。之後用這些資料訓練一個個人模型，與群體模型各占 50% 混合。
個人模型**不會存檔**，每次使用前都要重新校正。校正結束後程式才開始輸出。

加 `--game-calibrate`（每段預設 20 秒；需要 `--udp`）時，不在終端機按 Enter，而是由遊戲視窗指揮，並顯示錄製進度。
依序錄 **放鬆 → 專注 → 放鬆 → 專注** 四段（每段都按 Space 開始），每類共 2 段、預設共 40 秒：

- **放鬆**：閉眼休息 20 秒，錄完遊戲會「嗶」一聲提示睜眼。
- **專注**：注視紅點 20 秒。紅點在隨機時間瞬間消失（每段最多 6 次），消失後一直不見，直到按 Space 才回來
  （同樣的紅色，深淺不變），下一次消失排在紅點回來之後。消失後 1 秒內按算命中，超過 1 秒才按算未命中，紅點還在時按算誤按。
  每段專注錄完後本程式進入 `review` 等遊戲判斷：命中率 = 命中 ÷（消失次數 + 誤按次數），≥ 80% 遊戲送 `accept`
  （第一段專注 → 進入下一段；最後一段專注 → 建立個人模型），否則遊戲送 `record focus`，**只重錄這一段專注**（其他段保留）。
- **Stroop 不校正。**

遊戲端按 `S` 可略過校正（只用群體模型，之前校正留下的個人模型也會丟掉），`R` 從第 1 段重錄；失敗時（例如有效窗太少）會顯示原因並可重錄。
遊戲**每次開啟**都會先送 `restart`，直到本程式回報「第 1 段放鬆／等待中」才開始，所以上一個遊戲視窗留下的進度（例如已錄到第 3 段）不會讓兩邊步驟錯開；
本程式已在輸出判斷結果時也會照樣重新校正。開始輸出後，遊戲按 `C` 會請本程式重新校正。
兩邊共用同一個 UDP 通道：遊戲把指令回送到狀態封包的來源位址，指令帶有段落編號，屬於別段的指令（例如晚到的重送）會被忽略；協定見 `eeg_game_calibration.py`。

每段扣掉開頭 3 秒的轉換期後各段分開切窗（不會有窗跨過兩段的接縫）。每類兩段合計，5 秒窗約有 14 個、3 秒窗約有 30 個校正窗（每類至少需要 5 個）。

### 輸出

終端機每筆一行：`[ 12.5s] Focus P(Focus)=0.68 |██████████████░░░░░░|`。
加 `--udp` 時，每筆送一個 JSON：

```json
{"t": 12.5, "valid": true, "p_raw": 0.71, "p_focus": 0.68, "state": "Focus"}
```

| 欄位 | 意思 |
|---|---|
| `t` | 從串流開始的秒數 |
| `valid` | 訊號是否有效（False = 中斷 / 平坦 / NaN，此時沿用上一筆） |
| `p_raw` | 這一窗的原始 P(Focus) |
| `p_focus` | 平滑後的 P(Focus)（0 到 1，可直接當連續控制量） |
| `state` | `"Focus"` 或 `"Relax"` |

收到資料 5 秒後會印出實際取樣率；若和 512 Hz 差超過 10% 會警告，這時判斷結果不可信。

### 選 5 秒窗還是 3 秒窗

| | 5 秒窗 | 3 秒窗 |
|---|---|---|
| 檔案 | `focus_relax_model.joblib` | `focus_relax_model_3s.joblib` |
| 21 人 LOSO 準確率 | 71.3% | 70.5% |
| 個人校正後（40 / 60 秒） | 約 79.3% / 80.0% | 約 77.6% / 79.1% |
| 第一筆輸出 | 5 秒後 | 3 秒後 |
| Relax→Focus 反應\* | 約 1.6 秒 | 約 1.1 秒 |
| Focus→Relax 反應\* | 約 3.3 秒 | 約 2.3 秒 |

\* 用 Focus 振幅變化明顯的 4 位受試者的錄音、快速模式（預設）重播量到的，實機通常更慢；`--slow` 會再多約 1 秒以上。

## 5. 接遊戲

兩個程式分開跑、在同一台電腦上，用 UDP 傳遞：

1. 終端機 A：執行第 4 節的指令（含 `--game-calibrate --udp 127.0.0.1:9000`）。
2. 終端機 B：執行遊戲 `.\.venv\Scripts\python.exe run_game.py --eeg udp`（埠不是 9000 時用 `--eeg udp:<埠>`），
   依遊戲視窗的指示完成放鬆／專注校正，暖機完成後就會進入開始畫面。
   用舊的 `--calibrate 40` 在終端機校正也可以：遊戲會偵測到已有判斷結果，直接進入開始畫面。
   最小範例 `python rail_escape/signal_input/pygame_eeg_demo.py` 不支援遊戲內校正，請用 `--calibrate`。

遊戲端由 `rail_escape/inputs/eeg_udp.py` 接收：`Focus`／`Relax` 對應遊戲的 FOCUS／RELAX；分類器分不出 Stroop，
所以按 `3` 強制 Stroop、按 `1`／`2` 交回腦波。超過 2 秒沒收到資料或 `valid` 為 False 時，遊戲以「訊號中斷」暫停。

### `brain_receiver.py`

```python
from rail_escape.signal_input.brain_receiver import BrainReceiver
brain = BrainReceiver(port=9000)            # host 預設 127.0.0.1，timeout 預設 2 秒

while running:
    dt = clock.tick(60) / 1000
    brain.update(dt)                        # 每個 frame 呼叫一次
    if brain.connected:
        level = brain.display               # 0~1，已針對 60 FPS 平滑，畫面控制用這個
        if brain.state == "Focus": ...
    else:
        ...                                 # 還沒收到資料，或腦波程式斷線
```

| 屬性 | 意思 |
|---|---|
| `display` | 平滑後的專注程度（0 到 1），`update(dt, tau=0.4)` 的 `tau` 可調平滑速度 |
| `p_focus` | 最新一筆 P(Focus)，沒收到前是 `None` |
| `state` | `"Focus"` / `"Relax"` / `None` |
| `valid` | 最新一筆訊號是否有效 |
| `connected` | 最近 `timeout` 秒內有收到資料 |
| `is_focus` | `connected` 且 `state == "Focus"` |
| `age`、`n_received` | 距上次收到的秒數、累計封包數 |

### `pygame_eeg_demo.py`

執行 `python rail_escape/signal_input/pygame_eeg_demo.py`，球的高度與能量條跟著 `display`。沒收到腦波資料時，按住空白鍵可模擬專注，方便沒戴頭戴裝置時開發。

### 設計建議

- 預設的快速模式每 0.5 秒一筆、不平滑，`state` 跟著每一筆 P(Focus) 的走向（`--hi` / `--lo`）變化，反應快但在 lo～hi 之間可能較常切換。實際遊玩時若狀態跳動太頻繁，改用 `--slow`（每 1 秒一筆、平滑）。
- `valid` 為 False（電極接觸不良、訊號平坦）時 `state` 是沿用上一筆，遊戲應當作「沒有輸入」處理，而不是繼續用舊狀態。
- 準確率有限（見第 9 節），遊戲設計要能容忍判斷錯誤。
- 一定處理 `brain.connected == False`（藍牙隨時會斷），並保留鍵盤操作的備案。

## 6. 訓練：`train_focus_relax.py`

### 資料格式

```
<dataset>/<受試者>/<受試者>_1_<輪次>.txt     # Relax，單欄 EEG 數值，512 Hz，約 20 秒
<dataset>/<受試者>/<受試者>_2_<輪次>.txt     # Focus
```

受試者資料夾名稱不限（學號或匿名代號都可以）。`_3_`（Stroop）等其他類別會被忽略。**資料集不要提交到 Git。**

### 指令

```
# 完整訓練 (巢狀調參 + 巢狀 LOSO；單核心 CPU 約 5 分鐘)
python rail_escape/signal_input/train_focus_relax.py --dataset <資料夾>

# 快速版 (不調參，約 30 秒)
python rail_escape/signal_input/train_focus_relax.py --dataset <資料夾> --quick

# 3 秒窗版本 (窗數多一倍，建議只比較 LR,LDA 以節省時間)
python rail_escape/signal_input/train_focus_relax.py --dataset <資料夾> --window-seconds 3 --overlap 0.6667 --nperseg 512 --models LR,LDA --out focus_relax_model_3s.joblib --summary results_focus_relax_3s.txt
```

| 參數 | 說明 | 預設 |
|---|---|---|
| `--dataset` | 資料夾 | `bci_dataset_115-1` |
| `--out` | 輸出模型檔 | `focus_relax_model.joblib` |
| `--summary` | 輸出結果摘要 | `results_focus_relax.txt` |
| `--models` | 要比較的模型，逗號分隔（`SVM,LR,LDA,RF,MLP`） | 全部 |
| `--window-seconds` | 窗長（秒） | 5 |
| `--overlap` | 窗重疊比例（5 秒用 0.6、3 秒用 0.6667） | 0.6 |
| `--nperseg` | Welch 子窗取樣點數（5 秒窗 1024、3 秒窗 512） | 1024 |
| `--feature-mode` | `logmean`（兩個切換方向較對稱）或 `meanpsd`（舊版） | `logmean` |
| `--quick` | 不調參，只用預設超參數 | 關 |

### 評估方式

- 每個模型做**巢狀** Leave-One-Subject-Out：外層留下一位受試者當測試者，內層只用其餘受試者做 GroupKFold 挑超參數，測試者完全不參與，所以回報的準確率不會因調參而偏樂觀。
- 以外層準確率最好的模型為最終模型，用全部受試者重新挑參數、訓練並存檔。
- 同時評估「個人校正」：假設使用者先錄前 k 輪（每輪約 20 秒）Relax 與 Focus，其後的輪次當測試。
- 逐窗判斷，不含 B-1。

## 7. 特徵與前處理：`bci_core.py`

每個窗：去掉平均（DC）→ 4 階 Butterworth 帶通 1–40 Hz（前向加反向，零相位）→ Welch PSD
（Hann 窗、子窗重疊 50%）→ 頻帶功率（Delta 1–4、Theta 4–8、Alpha 8–13、Low Beta 13–20、High Beta 20–30、Gamma 30–40 Hz）。
6 維特徵：log10 的 Delta、Theta、Low Beta、High Beta、Gamma 功率，加上 Alpha 與 Gamma 的 log10 比值。含 NaN / Inf 或完全平坦的窗視為無效。

`logmean` 模式是每個 Welch 子窗各自取 log 再平均；舊的 `meanpsd` 是先平均功率再取 log，Focus→Relax 的反應會慢很多（約 4.5 秒對 1 秒）。

**只要改了 `bci_core.py` 的任何參數，就必須重新訓練模型。**
`realtime_focus.py` 會從模型檔讀取窗長、子窗長與特徵模式，所以兩邊不會不一致，除非你手動改了 `bci_core.py`。

## 8. 測試

在 repo 根目錄：

```
python -m pytest tests/signal_input -q
```

沒裝 EEG 套件時，`test_eeg_baseline.py` 會顯示 skipped，不會影響其他測試。用一段固定的合成訊號，檢查特徵值、引擎輸出筆數與 P(Focus)，以及平坦訊號會被標為無效。若刻意改了特徵或模型，請連同測試裡的數字一起更新並說明原因。

## 9. 限制（請在報告 / 展示中如實說明）

- 只有單通道 Fp1，21 位受試者；跨受試者逐窗準確率約 70%，21 人中只有 8 到 9 人超過 75%，個體差異很大，部分受試者接近或低於隨機猜測。
- 準確率高的受試者，專注時訊號振幅明顯變大（振幅比與準確率的 Spearman 相關係數 0.79）。這可能反映眼動或額頭肌肉活動，而不只是腦波；這一點沒有驗證。
- 個人校正的混合權重與參數是看過這 21 人的結果後決定的，校正後的準確率略偏樂觀。
- 反應延遲主要來自窗長；預設的快速模式已去掉平滑造成的延遲（`--slow` 會多出這部分）。
- 沒有使用 B-1：它需要整批資料與已知類別比例，無法即時。

## 10. 疑難排解

| 狀況 | 處理 |
|---|---|
| `No module named 'joblib'`（或 sklearn、serial） | 在 repo 根目錄執行 `pip install -r requirements-eeg.txt`；用 uv 的話在專案環境執行 `uv pip install -r requirements-eeg.txt` 與 `uv run` |
| `No module named 'BrainLinkParser'` / `DLL load failed` | SDK 檔不在 `realtime_focus.py` 的資料夾，或不是用 Python 3.11 執行（見第 2 節，另開 `.venv-eeg`） |
| 找不到 / 連不上序列埠 | 照第 3 節重新確認埠號；Windows 要選「輸出」的那個 COM 埠；重新配對後埠號可能改變 |
| 警告實際取樣率偏離 512 Hz | 判斷不可信；檢查藍牙連線與是否選對 COM 埠 |
| 判斷一直偏向同一類 | 先做個人校正（`--game-calibrate` 或 `--calibrate 40`）；確認 raw 數值範圍與訓練資料（txt）相近 |
| 載入模型出現版本錯誤 | 用第 6 節指令在本機重新訓練 |
| 遊戲收不到資料 | 先開腦波程式（`--game-calibrate` 時在遊戲視窗完成校正）；確認 `--udp` 的埠與 `BrainReceiver(port=...)` 相同；防火牆是否擋住本機 UDP |
| 模型 / 特徵不一致 | 改過 `bci_core.py` 後沒有重新訓練；重新訓練 |

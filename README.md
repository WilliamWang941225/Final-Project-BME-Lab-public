# 森林礦車逃脫

以鍵盤模擬 EEG 狀態與左右手 EMG 力量的可遊玩版本。礦車沿森林鐵軌前進，玩家在躲避追逐怪物的同時，使用兩把蓄力武器驅散幽靈。

## 開始遊玩

Windows 雙擊 **`play.cmd`**。目前已在本資料夾建立獨立的 `.venv` 環境。

若換到另一台電腦，請先安裝 Python 3.12，執行 `setup.cmd` 準備套件，再執行 `play.cmd`。啟動器會自動切換到專案目錄，不需要手動設定工作資料夾。

也可在此資料夾執行：

```powershell
.\.venv\Scripts\python.exe run_game.py
```

## 鍵盤操作

| 按鍵 | 操作 |
| --- | --- |
| `Space` | 開始、暫停或繼續 |
| `1` / `2` / `3` | Relax／Focus／Stroop：礦車快／中／慢（EEG 模式：`3` 強制 Stroop，`1`／`2` 交回腦波） |
| 按住 `F`，再放開 | 左手鈴鐺蓄力；蓄滿後放開，發出圓形攻擊 |
| 按住 `J`，再放開 | 右手提燈蓄力；蓄滿後放開，朝適用目標發出扇形攻擊 |
| `Q` / `E` | 左手模擬力量減少／增加 10% |
| `U` / `O` | 右手模擬力量減少／增加 10% |
| `R` | 重新開始 |
| `H` | 顯示／隱藏操作說明 |
| `Esc` | 關閉遊戲 |

初始模擬力量為左右手各 75%。鍵盤不會量測真正肌肉力量；畫面上的百分比是可調整的模擬輸入。

目前預設難度偏低，以便先檢查輸入與技能。預設種子下，保持 Focus 或 Relax 也可能不出招就通關；這不是正式難度設定。可以切到 Stroop 測試追逐失敗，或主動使用 F／J 測試兩種攻擊，再調整參數比較效果。

## 玩法

- **藍色幽靈使用左手鈴鐺，琥珀色幽靈使用右手提燈。** 幽靈也會標示對應按鍵。
- 兩把武器的蓄力時間不同。提前放開不會攻擊；蓄滿後可以等待時機，放開才出招。
- 蓄滿時固定平均力量。力量會影響攻擊範圍；蓄滿後再調整百分比不會改變這次攻擊。
- 武器會自動瞄準可驅散的目標，兩把武器都能處理左右側。太早釋放可能打不到幽靈，空揮仍會產生後座力。
- 出招使礦車沿鐵軌後退；幽靈附身造成暫時減速。被怪物追上失敗，到達終點通關。
- 暫停、切離視窗或嚴重卡頓時取消蓄力，冷卻與世界暫停。先放開兩個武器鍵，再按 Space 繼續。

若按著武器鍵切到別的視窗，並在視窗外放開，遊戲可能沒有收到這次放開。回到遊戲後，將對應的 F／J 再按一下並放開，接著按 Space，即可重新備妥。這樣可避免恢復遊戲時把舊的用力狀態當成新操作。

## 程式分工

| 模組 | 責任 |
| --- | --- |
| `rail_escape/model.py` | 設定、狀態與輸入／輸出資料 |
| `rail_escape/geometry.py` | 鐵軌、範圍與接觸幾何 |
| `rail_escape/weapons.py` | 各手蓄力、平均力量、冷卻與攻擊策略 |
| `rail_escape/simulation.py` | 唯一修改遊戲世界的核心 |
| `rail_escape/inputs/base.py` | 輸入來源介面（`ForceSource`、`BrainSource`）與 `InputStatus`；不匯入 Pygame |
| `rail_escape/inputs/combined.py` | 組合指令鍵、腦波來源與力量來源，產生核心使用的 `InputFrame` |
| `rail_escape/inputs/keyboard.py` | 鍵盤指令鍵、腦波／力量的鍵盤模擬來源，以及 EEG 模式下的 Stroop 按鍵覆寫 |
| `rail_escape/inputs/emg_serial.py` | 序列埠 EMG 力量來源（`--emg COM5`）；不匯入 Pygame |
| `rail_escape/inputs/eeg_udp.py` | UDP 腦波來源（`--eeg udp`），接收 `realtime_focus.py` 的結果；不匯入 Pygame |
| `rail_escape/inputs/factory.py` | 依 `--emg`／`--eeg` 參數建立力量／腦波來源 |
| `rail_escape/signal_input/` | EMG（Arduino）與 EEG（BrainLink 專注／放鬆分類）訊號處理；說明見該資料夾的 `README.md`、`README_eeg.md` |
| `rail_escape/view.py` | 等角森林畫面、鏡頭、HUD 與視覺回饋 |
| `rail_escape/app.py` | 視窗事件與固定步進遊戲迴圈 |

遊戲核心不匯入 Pygame。EEG／EMG 來源在輸入邊界產生相同格式的標準化資料，沿用目前玩法規則。

## 輸入來源

指令鍵（Space、R、H、Esc）固定由鍵盤處理；腦波狀態與左右手力量來自可替換的來源：

```text
KeyboardCommands ─┐
BrainSource ──────┼─> CombinedInput ─> InputFrame ─> GameSimulation（門檻、蓄力、冷卻）
ForceSource ──────┘        └─> InputStatus ─> GameView（HUD、連線狀態）
```

- 來源只回報標準化數值：腦波狀態，以及左右手 0～1 的力量。用力／放開門檻、蓄力與冷卻只在核心的 `GameConfig` 設定，不要在來源中再做一次門檻判斷。
- `sample(timestamp)` 回傳 `None` 表示目前沒有有效輸入。硬體來源停止收到資料時，`status()` 應回報 `connected=False`；遊戲會以「訊號中斷」暫停，訊號恢復且雙手放鬆後才能按 Space 繼續。
- 啟動參數 `--emg` 選擇力量來源、`--eeg` 選擇腦波來源，預設都是 `keyboard`，可以分開切換：

```powershell
.\.venv\Scripts\python.exe run_game.py                          # 全部鍵盤模擬（預設）
.\.venv\Scripts\python.exe run_game.py --emg COM5               # 雙手力量來自 Arduino EMG
.\.venv\Scripts\python.exe run_game.py --eeg udp                # 腦波狀態來自 realtime_focus.py（UDP 9000）
.\.venv\Scripts\python.exe run_game.py --emg COM5 --eeg udp     # 兩者都用硬體
```

### EMG（`--emg COM5`）

先安裝 `pyserial`，Arduino 燒錄 `rail_escape/signal_input/arduino/emg_to_pc_dual/emg_to_pc_dual.ino`：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-hardware.txt
```

開遊戲時會先在終端機做 4 段校準（左手放鬆／用力、右手放鬆／用力），完成後才開視窗。來源只回報 0～1 的力量；用力／放開門檻仍由 `GameConfig.force_on`／`force_off` 決定。超過 0.25 秒沒收到資料（例如 USB 被拔掉）就視為訊號中斷，遊戲暫停；接回後會自動重開序列埠。

### EEG（`--eeg udp`）

腦波分類在另一個終端機執行，結果用本機 UDP 傳給遊戲。接真實 BrainLink 時，官方 SDK 只能在 **Python 3.11** 載入，所以要另開 `.venv-eeg`（詳見 `rail_escape/signal_input/README_eeg.md`）：

```powershell
# 終端機 A（只需設定一次）
py -3.11 -m venv .venv-eeg
.\.venv-eeg\Scripts\python.exe -m pip install -r requirements-eeg.txt
# 終端機 A：個人校正 40 秒×2 後開始送出結果（不要加 --fast，保留遲滯）
.\.venv-eeg\Scripts\python.exe rail_escape\signal_input\realtime_focus.py --model focus_relax_model_3s.joblib --source brainlink --port <BrainLink COM 埠> --calibrate 40 --udp 127.0.0.1:9000

# 終端機 B
.\.venv\Scripts\python.exe run_game.py --eeg udp
```

- 分類器只分得出 Relax／Focus。EEG 模式下按 `3` 強制切到 **Stroop**，按 `1` 或 `2` 交回腦波控制；HUD 的來源名稱會顯示目前模式。
- 還沒收到資料、超過 2 秒沒有更新，或分類程式回報訊號無效（電極接觸不良）時，遊戲不會開始或以「訊號中斷」暫停。
- 跨受試者準確率約 70%，個人校正後約 78%（見 `README_eeg.md` 第 9 節），難度設計要能容忍判斷錯誤；隨時可改回 `--eeg keyboard`。
- 不接頭戴裝置也能測試整條路徑：終端機 A 改用 `--source replay --file <512 Hz 單欄 txt>`，在遊戲的 `.venv` 安裝 `requirements-eeg.txt` 即可執行。

平衡參數與武器設定集中在 `model.py` 的設定資料類別；它們是原型初值，仍需透過遊玩調整。

常用的對照如下（距離為世界單位，時間為秒）：

| 計畫中的設定 | 程式設定 |
| --- | --- |
| 初始追逐距離 `d_initial` | `cart_initial_s - monster_initial_s` |
| 三種礦車速度 | `v_relax`、`v_focus`、`v_stroop` |
| 怪物速度 `v_monster` | `monster_speed` |
| 幽靈生成最小軌道距離 `r` | `spawn_track_distance` |
| 幽靈生成間隔 | `spawn_interval` |
| 附身減速倍率／時間 | `slow_multiplier`、`slow_duration` |
| 武器蓄力／冷卻／後退 | `WeaponDefinition.charge_time`、`cooldown`、`recoil` |

新增範圍或力量公式時，從 `geometry.py` 的攻擊策略介面擴充；只改數值的武器可以新增武器設定。

目前畫面上的武器名稱與 F／J 幽靈標示針對內建鈴鐺／提燈；若更換武器名稱或 tag，需要同步擴充顯示對照。另有一項自訂設定限制：`press_confirm` 目前不可長於武器 `charge_time`，兩把預設武器不受影響。

## 驗證

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -B -m pytest -q
```

沒裝 `requirements-hardware.txt`／`requirements-eeg.txt` 時，需要 pyserial 或 scipy 的測試會顯示 skipped；兩者都裝才會跑完全部測試。

無視窗的畫面檢查：

```powershell
.\.venv\Scripts\python.exe run_game.py --headless --demo --frames 316 --screenshot artifacts\preview.png
```

## 此階段範圍

此版用簡單幾何圖形繪製森林、礦車、怪物與幽靈，供接入硬體前測試玩法。Tiled 關卡載入、TCP 訊號服務、完整輸入記錄重播及正式美術依新版計畫留待後續階段。現有 `doc/` 提案資料保留。

已進行核心與真實 Pygame 事件的自動測試、無視窗畫面檢查，以及原生視窗顯示檢查。桌面自動化工具未能可靠注入按鍵，所以未把實體鍵盤／Windows 輸入法相容性列為已驗證；遊戲啟動時會停用自身的 SDL 文字輸入模式，不更改系統輸入法設定。

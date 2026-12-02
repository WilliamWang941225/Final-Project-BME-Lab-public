# signal_input：雙手 EMG 蓄力武器輸入

左手 EMG → 鈴鐺（藍色幽靈，鍵盤模擬 F）；右手 EMG → 提燈（琥珀色幽靈，鍵盤模擬 J）。

**接遊戲**：`run_game.py --emg COM5` 由 `rail_escape/inputs/emg_serial.py` 使用這裡的 `EMGReader`，
只取 0～1 的 `level`；蓄力、門檻與冷卻由遊戲核心負責（見 repo 根目錄 `README.md` 的「輸入來源」）。
下面的 `emg_weapons.py`／`emg_bridge.py`／`emg_weapons_demo.py` 是獨立的示範版蓄力邏輯，遊戲本身不使用。

## 檔案
| 檔案 | 用途 |
|---|---|
| `arduino/emg_to_pc_dual/emg_to_pc_dual.ino` | Arduino：雙通道取樣、去 DC、移動 RMS，經 USB 傳 `左RMS,右RMS` |
| `emg_game_input_dual.py` | 讀 Arduino、4 段校準、正規化成 0~1 |
| `emg_weapons.py` | 蓄力邏輯（純 Python，無依賴） |
| `emg_bridge.py` | 遊戲端介面：`start()` / `poll_attacks()` / `state()` / `stop()` |
| `emg_weapons_demo.py` | pygame 測試畫面（`--sim` 用 F / J 模擬） |

## 執行
以下指令都在 repo 根目錄、專案的虛擬環境中執行。

    pip install pyserial==3.5     # pygame-ce、numpy 已在 requirements.txt；不要另裝 pygame（會覆蓋 pygame-ce）
    python rail_escape/signal_input/emg_weapons_demo.py --sim          # 無感測器，鍵盤模擬
    python rail_escape/signal_input/emg_weapons_demo.py --port COM_    # 接 Arduino
    python rail_escape/signal_input/emg_game_input_dual.py --port COM_ # 只測 EMG 讀取與校準（不開遊戲）
    python -m pytest tests/signal_input -q                             # 基準測試（免硬體）

## emg_game_input_dual.py 用法
讀取 Arduino 送來的 `左RMS,右RMS`，完成校準後輸出左右手各自的力度（0~1）。

**單獨測試**（確認電路、接線、校準都正常，不開遊戲）：

    python rail_escape/signal_input/emg_game_input_dual.py --port COM5

`--port` 為 Arduino 序列埠（Windows 如 `COM5`，Mac/Linux 如 `/dev/ttyACM0`）。電腦只有一個序列埠時可省略；有多個時（例如也配對了 BrainLink 藍牙）會列出全部並要求指定，避免連錯裝置。
執行後依終端機提示完成 **4 段校準**（每段 3 s，按 Enter 開始）：

1. 左手完全放鬆（右手維持實際遊玩的姿勢）
2. 左手盡全力收縮
3. 右手完全放鬆（左手維持實際遊玩的姿勢）
4. 右手盡全力收縮

校準完成會顯示左右手的 `rest` / `mvc`（單位：ADC counts RMS），之後即時顯示左右力度條，Ctrl+C 結束。
放鬆時力度應接近 0、用力時接近 1；否則請重新校準，或檢查電極與接線。

**在程式中使用**：

    from rail_escape.signal_input.emg_game_input_dual import EMGReader
    emg = EMGReader("COM_")
    emg.calibrate()
    emg.left.level, emg.left.active      # 左手：力度 0~1 / 是否用力
    emg.right.level, emg.right.active    # 右手：力度 0~1 / 是否用力
    emg.connected                        # False = 超過 0.25 s 沒收到資料（USB 被拔掉等）
    emg.close()

斷線時 `level` 會停在最後的值，所以使用前一定要先看 `connected`。USB 重新接上後會自動重開序列埠
（每 0.2 s 試一次）；Arduino 重開機後約 1 s 完成直流校準，資料就會恢復。

遊戲透過 `rail_escape/inputs/emg_serial.py` 使用它（`run_game.py --emg COM5`）。遊戲版的 4 段校準顯示在遊戲視窗內、開始遊戲前進行（每段按 Space 後 2 秒準備倒數再錄 3 秒，最後用即時力量條確認各力量等級），步驟與 `rest`／`mvc` 的計算和終端機版共用 `emg_calibration.py`；
獨立示範則用 `emg_bridge.py` 的 `EMGWeaponInput`（內部同樣會建立 `EMGReader` 並校準）。

**注意**：序列埠一次只能被一個程式開啟。執行時請先關閉 Arduino IDE 的 Serial Monitor，也不要同時開其他會連 Arduino 的程式。

## 硬體接線
右手電路輸出 → A0；左手電路輸出 → A1；兩套電路 GND 與 Arduino GND 共地。USB 連電腦。

## 參數（保留原始名稱、數值、單位）
| 參數 | 值 | 單位 | 位置 |
|---|---|---|---|
| `FS`（取樣率，每通道） | 1000 | Hz | .ino |
| `WIN`（RMS 視窗） | 100 | ms（=100 筆） | .ino |
| `SEND_EVERY` | 20（=50 Hz 輸出） | 筆 | .ino |
| `BAUD` | 115200 | baud | .ino / EMGReader |
| `DC_ALPHA` | 0.0005 | 無 | .ino |
| `smooth`（EMA） | 0.3 | 無 | EMGReader |
| `on_th`（開始用力） | 0.30 | 正規化力度 0~1 | EMGReader |
| `off_th`（放開） | 0.15 | 正規化力度 0~1 | EMGReader |
| `rest_s` / `flex_s`（校準時間） | 3 / 3 | s | calibrate() |
| `release_debounce` | 0.10 | s | ChargeWeapon |
| 鈴鐺 `charge_time` / 範圍 | 0.8 / 60~160 | s / 遊戲座標單位 | WeaponSystem |
| 提燈 `charge_time` / 範圍 | 1.5 / 80~220 | s / 遊戲座標單位 | WeaponSystem |

## 規則
1. 力度超過 `on_th` 開始蓄力，蓄力期間累計平均力量。
2. 蓄力未滿就放開：取消，不攻擊。
3. 蓄滿後鎖定平均力量，可等待時機，放開才出招。
4. 攻擊範圍 = `min_range + (max_range − min_range) × 鎖定力量`。

## 基準結果（tests/signal_input/test_emg_weapons.py）
| 給定訊號 | 結果 |
|---|---|
| 鈴鐺，力量 0.6 持續 0.5 s 後放開 | 無攻擊 |
| 鈴鐺，力量 0.6 持續 1.0 s 後放開 | 攻擊：force 0.6，range 120.0 |
| 鈴鐺，力量 0.6 蓄 0.9 s、再以 1.0 持續 0.6 s 後放開 | 攻擊：force 0.6（已鎖定），range 120.0 |
| 提燈，力量 0.5 持續 1.0 s 後放開 | 無攻擊 |
| 提燈，力量 0.5 持續 1.7 s 後放開 | 攻擊：force 0.5，range 150.0 |

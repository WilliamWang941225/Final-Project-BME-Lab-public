# 森林礦車逃脫

以鍵盤模擬 EEG 狀態與左右手 EMG 力量的可遊玩版本。礦車沿森林鐵軌前進，玩家在躲避追逐怪物的同時，用右手武器驅散幽靈，左手依迷霧濃度使用護盾或加速。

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
| `Space` | 開始、暫停或繼續（校正畫面中：開始錄製；專注校正時：紅點消失就按，按下後紅點回來） |
| 同時按住 `F` + `J` 約 1 秒 | 開始或繼續（等同雙手全力握緊；模擬力量需達最高力量等級 70%，預設 75% 即可） |
| `1` / `2` / `3` | Relax／Focus／Stroop：礦車快／中／慢（EEG 模式：`3` 強制 Stroop，`1`／`2` 交回腦波）。HUD 只列 Relax／Focus；按 `3` 時腦波狀態條多一個 Stroop 標籤 |
| 按住 `J`，再放開 | 右手武器：按住越久，扇形 → 圓形；放開才出招（太早放開不攻擊） |
| 按住 `F`，再放開 | 左手：高霧切護盾，低霧切加速；蓄力越久效果越長 |
| `Q` / `E` | 左手模擬力量減少／增加 10% |
| `U` / `O` | 右手模擬力量減少／增加 10% |
| `R` | 重新開始（校正畫面中：重錄） |
| `S` | 校正畫面中：略過腦波個人校正 |
| `C` | 重新校正（只在使用 EMG／EEG 硬體時） |
| `H` | 顯示／隱藏操作說明 |
| `Esc` | 關閉遊戲 |

初始模擬力量為左右手各 75%。鍵盤不會量測真正肌肉力量；武器卡下方力量條上的白色指針就是目前的模擬力量。

**畫面模式**：預設是主要模式，畫面上只顯示操控遊戲設定的按鍵（`Space`、`R`、`C`、`H`、`Esc`，以及校正畫面的 `S`），
不顯示 `F`／`J`／`1`–`3`／`Q`／`E`／`U`／`O` 等遊戲按鍵（左右手卡改用握拳圖示）；這些按鍵仍然可以使用。
加 `--keyboard-assist`（例如 `play.cmd --keyboard-assist`）切換到鍵盤輔助模式，畫面會標出所有遊戲按鍵。
開始／暫停畫面的按鈕：主要模式只寫「雙手握緊開始／繼續」；鍵盤輔助模式寫「Space 或雙手握緊開始／繼續」（力量來源是鍵盤時為「Space 或按住 F＋J 開始／繼續」）。兩種模式都可以按 Space。

目前預設難度偏低，以便先檢查輸入與技能。預設種子下，保持 Focus 或 Relax 也可能不出招就通關；這不是正式難度設定。可以切到 Stroop 測試追逐失敗，或主動使用 F／J 測試攻擊與護盾／加速，再調整參數比較效果。

## 玩法

- **幽靈只有一種**，不分顏色或按鍵；右手武器可以驅散任何幽靈。
- **右手武器（J）**：按住時間 T 決定出招形狀。T < T1 只是蓄力，放開不攻擊；T1 ≤ T < T2 放開發出扇形；T ≥ T2 放開發出以礦車為中心的圓形，之後一直維持圓形。扇形會自動瞄準範圍內最近的幽靈。
- **力量決定範圍**：按住期間的平均力量對應到力量等級（預設 5–30%、30–50%、50–70%、70–100% 四級），等級越高半徑越大。超過 T3 後取「任一段長度 T3 的時間窗」中最高的平均，所以多按不會讓等級下降。
- **左手（F）**：迷霧達 60% 時切到**護盾**，降到 45% 時切回**加速**，中間維持目前技能。切換時保留已累積的蓄力百分比。等待開始時便依有效輸入更新迷霧，開場沿用該值。蓄力不足（卡片上的刻度）放開沒有效果；效果結束後才開始冷卻。
- **冷卻中持續按住**：冷卻期間不累積；冷卻一結束就從那一刻開始蓄力，不必先放開。
- 出招使礦車暫時減速；幽靈附身造成暫時減速。被怪物追上失敗，到達終點通關。
- **附身時的左手蓄力**：蓄力在 0.2 秒內歸零（`possession_drain_time`，短於所有冷卻），歸零期間不累積、放開也不出招；歸零時若仍按著，就從那一刻重新蓄力，不必先放開。右手不受影響。
- 暫停、切離視窗或嚴重卡頓時取消蓄力，冷卻與世界暫停。按 Space 或雙手握緊即可繼續，不必先放鬆。開始或繼續時仍握著（按著）的手不會蓄力，要先放開一次才重新備妥，舊的用力不會被當成新操作。
- **握拳開始／繼續**：等待或暫停畫面上，雙手同時握緊並保持，也能開始或繼續（`StartGrip`，在 `rail_escape/weapons.py`）。判斷方式與武器相同，不看單一取樣：雙手都達 `force_on` 時開始計算握持，任一手低於 `force_off`（放開）或取樣中斷就重來；每隻手取最近 `GameConfig.grip_start_time`（1 秒）的平均力量，較弱的那隻手平均達到最高力量等級（`GameConfig.grip_start_strength`，即最高一級的門檻 70%）就開始。EMG 在全力握緊時本來就會上下跳動（校正的用力值取 95 百分位），偶爾低於 70% 不會中斷握持。按鈕會依「握持時間 × 力量」填滿，力量不夠時會停在未滿的位置。暫停或重新開始後，必須先有一隻手放開（低於 `force_off`）才會開始計算，所以一直握著不會自動繼續。用握拳開始時雙手尚未備妥，放鬆一次後武器才會蓄力，開場的握拳不會出招。

遊戲中的輔助畫面（不超過整個畫面的 40%，目前約 28%）：

- **上方顯示條**：左上角一條細長的條，只有遊戲名稱與路線進度（礦車圓點、出口旗子與百分比）。
- **追逐者指示**：追逐者不在畫面上（或被上方顯示條擋住）時，畫面邊緣朝它的方向出現紫色的眼睛圓標與箭頭，旁邊是追逐距離；距離小於 4 時閃爍。
- **下方左欄**：上面是較細的**腦波狀態條**，下面是**左手卡**。狀態條的字和左手卡的標題一樣大，只列 Relax／Focus（目前狀態亮起）；EEG 不會判斷出 Stroop，用 `3` 強制時才多一個紫色的 Stroop 標籤，被附身時多一個「附身 1.4s」標籤顯示剩餘秒數（兩個標籤同時出現而放不下時，先省略「腦波狀態」標題）。不顯示車速與輸入來源；訊號中斷由暫停畫面提示。
- **下方右欄**：右手武器卡，高度等於整個左欄，左右兩欄同寬。
- 兩張手部卡片只用圖形表示狀態：
  - **左手卡**：標題只顯示目前可用的「護盾」或「加速」（技能生效期間旁邊有鎖頭）。一條橫條表示整個循環：蓄力時填滿（刻度是最低蓄力）、效果期間以主色遞減、冷卻時以灰色遞減。
  - **右手武器卡**：
    - 上方時間軸分成 [0,T1]、[T1,T2]、[T2,T3] 三段，下方的點／扇形／圓形圖示在到達該階段時亮起；目前段落未填滿的部分就是距離下一階段的時間。
    - 下方力量條以色帶標出各力量等級：實心填色是平均力量，白色指針是即時力量，閃爍的刻度是下一級的門檻，也就是還需要再用力多少。
    - 右側小雷達畫出每一級的範圍圈，並以目前形狀與半徑填色。

若按著武器鍵切到別的視窗，並在視窗外放開，遊戲可能沒有收到這次放開。回到遊戲後可以直接按 Space 繼續，但對應的 F／J 要再按一下並放開，那隻手才會重新備妥。這樣可避免恢復遊戲時把舊的用力狀態當成新操作。

## 程式分工

| 模組 | 責任 |
| --- | --- |
| `rail_escape/model.py` | 設定、狀態與輸入／輸出資料 |
| `rail_escape/geometry.py` | 鐵軌、範圍與接觸幾何 |
| `rail_escape/weapons.py` | 右手分段武器（時間 → 形狀、平均力量 → 等級）、左手護盾／加速的蓄力與冷卻，以及雙手握拳開始（`StartGrip`） |
| `rail_escape/simulation.py` | 唯一修改遊戲世界的核心 |
| `rail_escape/inputs/base.py` | 輸入來源介面（`ForceSource`、`BrainSource`）與 `InputStatus`；不匯入 Pygame |
| `rail_escape/inputs/combined.py` | 組合指令鍵、腦波來源與力量來源，產生核心使用的 `InputFrame` |
| `rail_escape/inputs/keyboard.py` | 鍵盤指令鍵、腦波／力量的鍵盤模擬來源，以及 EEG 模式下的 Stroop 按鍵覆寫 |
| `rail_escape/inputs/emg_serial.py` | 序列埠 EMG 力量來源（`--emg COM5`）；不匯入 Pygame |
| `rail_escape/inputs/eeg_udp.py` | UDP 腦波來源（`--eeg udp`），接收 `realtime_focus.py` 的結果；不匯入 Pygame |
| `rail_escape/inputs/factory.py` | 依 `--emg`／`--eeg` 參數建立力量／腦波來源 |
| `rail_escape/signal_input/` | EMG（Arduino）與 EEG（BrainLink 專注／放鬆分類）訊號處理；說明見該資料夾的 `README.md`、`README_eeg.md` |
| `rail_escape/calibration.py` | 遊戲視窗內的 EMG／EEG 校正流程，含與腦波程式的同步（不匯入 Pygame） |
| `rail_escape/dot_task.py` | 專注校正的紅點消失作業：消失時機、按 Space 讓紅點回來、命中判定與命中率（不匯入 Pygame） |
| `rail_escape/sound.py` | 校正提示音（閉眼放鬆結束的「嗶」聲）；沒有音效裝置時靜音 |
| `rail_escape/view.py` | 等角森林畫面、鏡頭、HUD、校正畫面與視覺回饋 |
| `rail_escape/app.py` | 視窗事件與固定步進遊戲迴圈 |

遊戲核心不匯入 Pygame。EEG／EMG 來源在輸入邊界產生相同格式的標準化資料，沿用目前玩法規則。

## 輸入來源

指令鍵（Space、R、H、Esc，以及校正用的 S、C）固定由鍵盤處理；腦波狀態與左右手力量來自可替換的來源：

```text
KeyboardCommands ─┐
BrainSource ──────┼─> CombinedInput ─> InputFrame ─> GameSimulation（門檻、蓄力、冷卻）
ForceSource ──────┘        └─> InputStatus ─> GameView（HUD、連線狀態）
```

- 來源只回報標準化數值：腦波狀態，以及左右手 0～1 的力量。用力／放開門檻、蓄力與冷卻只在核心的 `GameConfig` 設定，不要在來源中再做一次門檻判斷。
- `sample(timestamp)` 回傳 `None` 表示目前沒有有效輸入。硬體來源停止收到資料時，`status()` 應回報 `connected=False`；遊戲會以「訊號中斷」暫停，訊號恢復後按 Space 或雙手握緊即可繼續。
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

開視窗後、開始遊戲前，會先在遊戲視窗內做 4 段校準（左手放鬆／用力、右手放鬆／用力）：每段按 Space 後有 2 秒準備倒數，再錄 3 秒。每段錄完會顯示這一段的 RMS（用力段同時顯示該手放鬆的 RMS 方便對照），按 Space 繼續、`R` 重錄這一段；用力與放鬆差距太小時會在同一個畫面提示重錄。最後一步會顯示雙手的即時力量條、武器的力量等級刻度與四段的 RMS，確認每一級都能達到後按 Space 完成。校正完成後，雙手同時全力握緊並保持約 1 秒即可開始遊戲（也可按 Space）。之後可在等待或暫停畫面按 `C` 重新校正。來源只回報 0～1 的力量；用力／放開門檻仍由 `GameConfig.force_on`／`force_off` 決定。超過 0.25 秒沒收到資料（例如 USB 被拔掉）就視為訊號中斷，遊戲暫停；接回後會自動重開序列埠。

### EEG（`--eeg udp`）

腦波分類在另一個終端機執行，結果用本機 UDP 傳給遊戲。接真實 BrainLink 時，官方 SDK 只能在 **Python 3.11** 載入，所以要另開 `.venv-eeg`（詳見 `rail_escape/signal_input/README_eeg.md`）：

```powershell
# 終端機 A（只需設定一次）
py -3.11 -m venv .venv-eeg
.\.venv-eeg\Scripts\python.exe -m pip install -r requirements-eeg.txt
# 終端機 A：個人校正（放鬆／專注各 20 秒）由遊戲視窗指揮，完成後開始送出結果
# 預設為快速模式（每 0.5 秒一筆、不平滑）；狀態太常跳動時加 --slow（每 1 秒一筆、平滑）
.\.venv-eeg\Scripts\python.exe rail_escape\signal_input\realtime_focus.py --model focus_relax_model_3s.joblib --source brainlink --port <BrainLink COM 埠> --game-calibrate --udp 127.0.0.1:9000

# 終端機 B
.\.venv\Scripts\python.exe run_game.py --eeg udp
```

- `--game-calibrate`（每段預設 20 秒，可寫 `--game-calibrate 30` 改長度）時，校正步驟顯示在遊戲視窗，依序錄 **放鬆 → 專注 → 放鬆 → 專注** 四段，每類共 40 秒：
  - **放鬆**：按 Space 後閉上眼睛 20 秒，錄完會「嗶」一聲提示睜眼。
  - **專注**：注視畫面中央的紅點 20 秒。紅點會在隨機時間瞬間消失（每段最多 6 次），消失後會一直不見，直到按 Space 才回來（同樣的紅色，深淺不變）；消失後 1 秒內按算命中，超過 1 秒才按算未命中，紅點還在時按算誤按。命中率 = 命中 ÷（消失次數 + 誤按次數），每段專注都要達 80%，否則只重測這一段專注；兩段專注都達標後才建立個人模型。
  - Stroop 不校正。`S` 略過個人校正（用群體模型），`R` 從第 1 段重錄。
  - 遊戲每次開啟都會先請腦波程式從第 1 段重新開始（畫面顯示「與腦波程式同步中…」），所以上一個遊戲視窗留下的半套校正不會沿用。在遊戲中按 `C` 也會請腦波程式重新校正。仍用舊的 `--calibrate`（終端機）也可以，遊戲偵測到後會直接開始。
- 分類器只分得出 Relax／Focus（判斷方式：P(Focus) 下降且 ≤ hi 轉 Relax、上升且 ≥ lo 轉 Focus，見 `README_eeg.md`）。EEG 模式下按 `3` 強制切到 **Stroop**，按 `1` 或 `2` 交回腦波控制；腦波狀態條只列 Relax／Focus，強制 Stroop 時多一個 Stroop 標籤（按鍵提示只在 `--keyboard-assist` 顯示）。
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
| 附身時左手蓄力歸零時間 | `possession_drain_time` |
| 右手武器 T1／T2／T3 | `StagedWeaponDefinition.cone_time`、`circle_time`、`full_time` |
| 右手武器冷卻／後退減速／扇形角度 | `StagedWeaponDefinition.cooldown`、`recoil`、`cone_angle_deg` |
| 力量等級與半徑 | `StagedWeaponDefinition.levels`（`StrengthLevel(min_strength, radius)` 的序列） |
| 左手護盾／加速 | `UTILITY_WEAPONS` 的 `charge_time`、`cooldown`、`min_charge`、`max_duration` 等 |

**擴充力量等級**：在 `model.py` 的 `DEFAULT_LEVELS` 加一筆 `StrengthLevel(下限, 半徑)`。下限要遞增且介於 0～1，最後一級一直到 100%。HUD 的色帶、雷達圈與校正畫面的刻度都會自動跟著增加。

T1／T2／T3、半徑與冷卻目前都是暫定值，需要實際遊玩後調整。另有一項自訂設定限制：`press_confirm` 不可長於 `cone_time`（T1）。

## 驗證

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -B -m pytest -q
```

沒裝 `requirements-hardware.txt`／`requirements-eeg.txt` 時，需要 pyserial 或 scipy 的測試會顯示 skipped；兩者都裝才會跑完全部測試。

無視窗的畫面檢查：

```powershell
.\.venv\Scripts\python.exe run_game.py --headless --demo --frames 400 --screenshot artifacts\preview.png
```

## 此階段範圍

此版用簡單幾何圖形繪製森林、礦車、怪物與幽靈，供接入硬體前測試玩法。Tiled 關卡載入、TCP 訊號服務、完整輸入記錄重播及正式美術依新版計畫留待後續階段。現有 `doc/` 提案資料保留。

已進行核心與真實 Pygame 事件的自動測試、無視窗畫面檢查，以及原生視窗顯示檢查。桌面自動化工具未能可靠注入按鍵，所以未把實體鍵盤／Windows 輸入法相容性列為已驗證；遊戲啟動時會停用自身的 SDL 文字輸入模式，不更改系統輸入法設定。

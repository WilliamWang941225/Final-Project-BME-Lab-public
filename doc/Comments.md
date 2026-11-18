**第三組：Neuro Tetris**

**摘要**

第三組提出「Neuro Tetris」，以雙手肌電訊號控制俄羅斯方塊的旋轉與移動，並利用 BrainLink 判別專注與放鬆狀態，調整方塊下落速度。系統整合肌電量測電路、Arduino、藍牙與 Python 遊戲，期望提供替代操作方式，並探索娛樂、復健與認知訓練的應用。

**評論與建議**

我認為這項提案將肌肉控制與認知狀態分工，讓生理訊號與遊戲功能有清楚的對應，也選擇規則熟悉的遊戲，方便測試操作效果。若要讓實作更完整，建議進一步補充以下內容。

1. 建議明確界定適用對象。目前系統需要左右手分別收縮，因此可先定位為仍有雙側可控制肌肉、但不便使用鍵盤的使用者，並保留更換量測肌群的彈性。但滿足條件的對象似乎很有限，那是否能改為偵測身體的其他部位的來達成目的。

2. 架構圖目前只列出順時針旋轉與向右移動，尚未說明向左移動、暫停及雙手同時收縮的處理方式，建議先補齊控制對照表，確認玩家能完成基本操作。

3. 肌電控制可先從容易校正的方法開始，例如遊戲前量測個人的靜息與收縮訊號，以短時間窗的均方根值設定門檻。觸發後需等待肌肉放鬆才接受下一次指令，並加入短暫冷卻時間，避免一次收縮造成連續旋轉。

4. 腦波部分，重點會在專注與放鬆的標籤如何建立。本組在做實驗三時，發現個體間同狀態的腦波成分差異極大且並非能夠明顯判讀狀態。基於遊戲特性，由於皆須睜眼進行，且仍必須專注於下個下落的方塊，我認為是很難達到放鬆的狀態，因此加速下落的功能可能較難在遊戲中體現。還須注意腦波儀是否偵測到覆蓋區域的肌電訊號。因此可加入眨眼、咬牙與肌電操作測試，確認操作時伴隨的臉部或頭部動作是否造成誤判；訊號品質不佳時先維持原速度，避免錯誤判讀直接影響遊戲。

5. 「放鬆時加速下落」的設計值得進一步說明。若放鬆是玩家主動發出的指令，應說明如何觸發與停止；若目的是自動調整難度，就需先確認系統如何區分放鬆、疲倦與投入程度降低。可參考 Ewing 等人先驗證腦波指標與遊戲需求的關係，再建立調整規則的流程；實際特徵仍需配合 BrainLink 的量測（[Ewing et al., 2016](https://pmc.ncbi.nlm.nih.gov/articles/PMC4870503/)）。Labonte-Lemoyne 等人的俄羅斯方塊實驗也發現，自適應版本未必提升遊戲體驗與表現（[Labonte-Lemoyne et al., 2018](https://pmc.ncbi.nlm.nih.gov/articles/PMC6056683/)）。因此建議比較相同肌電操作下的固定速度與腦波調速版本，平衡遊玩順序，並記錄消行數、誤操作、挫折感及疲勞程度，以確認加入腦波的實際效益。


**參考文獻**

1. Ewing, K. C., Fairclough, S. H., & Gilleade, K. (2016). [Evaluation of an Adaptive Game that Uses EEG Measures Validated during the Design Process as Inputs to a Biocybernetic Loop](https://pmc.ncbi.nlm.nih.gov/articles/PMC4870503/). *Frontiers in Human Neuroscience, 10*, 223.
2. Labonte-Lemoyne, E., et al. (2018). [Dynamic Threshold Selection for a Biocybernetic Loop in an Adaptive Video Game Context](https://pmc.ncbi.nlm.nih.gov/articles/PMC6056683/). *Frontiers in Human Neuroscience, 12*, 282.


**第六組：NeuroCheat**

**摘要**

第六組提出「NeuroCheat」考場生存遊戲，結合腦波、心電與肌電訊號：以握拳開啟小抄、專注程度控制文字清晰度，並將心率變化轉換為老師的懷疑程度與巡邏頻率。玩家須在限時內透過鍵盤、滑鼠完成作答，搭配蜂鳴器提示，在取得答案與避免被發現之間做出選擇。

**評論與建議**

我認為這項提案的特色是將三種生理訊號融入同一個遊戲情境，讓握拳、專注與心率變化都有明確的遊戲功能。玩家需要同時考慮取得答案與被發現的風險，有助於呈現生理回饋的互動效果。不過，訊號彼此可能影響，因此我認為應優先釐清以下問題。

心率不宜直接判斷狀態是緊張或心虛。Gálvez 等人的持續握力實驗發現，心率反應會受到肌肉收縮強度與參與肌群影響（[Gálvez et al., 2000](https://pubmed.ncbi.nlm.nih.gov/10658015/)）。據此推測，本遊戲若要求持續握拳，心率也可能因用力而上升，實際影響仍需測試。建議先比較安靜休息、單純握拳，以及遊玩時的心率，再以個人基準設定遊戲門檻。

建議說明小抄是「持續握拳才開啟」，還是「收縮一次切換開關」。前者能增加風險感，但可能造成疲勞，也可能妨礙鍵盤與滑鼠操作；後者較省力，卻需要避免重複觸發。可先選定操作手與量測肌群，設定個人化收縮門檻，並加入維持時間、放鬆後重新觸發等條件，再測試玩家能否同時完成作答。

腦波部分，建議補充專注指標的計算方式、校正程序，以及指標與文字清晰度的對應規則。可參考 Ewing 等人先驗證腦波指標與遊戲需求關係[Ewing et al., 2016]。實作上可先安排專注任務與休息條件，檢查指標在不同條件下的表現，再逐步改變透明度，避免讀值稍微波動就讓文字忽明忽暗。也應讓玩家看見訊號品質或校正狀態，方便理解操作沒有生效的原因。

心電處理則需要區分真正的心率變化與量測雜訊。PhysioNet 的 MIT-BIH Noise Stress Test Database 收錄肌電、電極移動及基線漂移等雜訊，可作為測試參考[Moody & Mark, 1999]。建議檢查握拳、打字與移動滑鼠時，心搏偵測是否仍可靠；品質不佳時先凍結懷疑值。心率可由最近數次有效心搏平滑估計，肌電則維持較即時的操作反應，避免所有訊號都使用相同的更新節奏。


本組的遊戲似乎需要多個訊號間的判斷與整合，建議可以提早完成一種訊號到遊戲畫面的完整串接，再逐步加入其他訊號。驗證時可比較完整生理回饋版與一般按鍵控制版，並統一題目難度與基本巡邏規則，記錄操作延遲、誤觸發率、作答表現及主觀負擔。如此較能確認三種訊號是否增加互動樂趣，也能及早找出整合上的問題。

**參考文獻**

1. Gálvez, J. M., Alonso, J. P., Sangrador, L. A., & Navarro, G. (2000). [Effect of muscle mass and intensity of isometric contraction on heart rate](https://pubmed.ncbi.nlm.nih.gov/10658015/). *Journal of Applied Physiology, 88*(2), 487–492.
2. Ewing, K. C., Fairclough, S. H., & Gilleade, K. (2016). [Evaluation of an Adaptive Game that Uses EEG Measures Validated during the Design Process as Inputs to a Biocybernetic Loop](https://pmc.ncbi.nlm.nih.gov/articles/PMC4870503/). *Frontiers in Human Neuroscience, 10*, 223.
3. Moody, G. B., & Mark, R. G. (1999). [MIT-BIH Noise Stress Test Database (version 1.0.0)](https://physionet.org/content/nstdb/1.0.0/). *PhysioNet*.
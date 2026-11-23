// emg_to_pc_dual.ino
// 雙通道 EMG（左手 / 右手）-> Arduino -> 去 DC -> 移動 RMS -> USB Serial -> PC
//
// 接線：
//   右手電路 level shifter 輸出 -> A0
//   左手電路 level shifter 輸出 -> A1
//   兩套電路的 GND 與 Arduino GND 共地
//
// 輸出格式：每 20 ms (50 Hz) 一行 "左手RMS,右手RMS\n"，單位 ADC counts，例如 "12.35,8.10"
// 如果左右手接反了，只要對調下面 LEFT_PIN / RIGHT_PIN 即可。

const uint8_t  LEFT_PIN   = A1;
const uint8_t  RIGHT_PIN  = A0;
const uint8_t  PINS[2]    = {LEFT_PIN, RIGHT_PIN};   // 通道 0 = 左, 通道 1 = 右

const uint16_t FS         = 1000;                    // 每個通道取樣率 1 kHz
const uint32_t TS_US      = 1000000UL / FS;
const uint8_t  WIN        = 100;                     // RMS 視窗 = 100 ms
const uint8_t  SEND_EVERY = 20;                      // 每 20 筆送一次 -> 50 Hz
const long     BAUD       = 115200;
const float    DC_ALPHA   = 0.0005f;                 // 慢速追蹤直流偏移

uint32_t sqBuf[2][WIN];
uint32_t sumSq[2] = {0, 0};
float    dc[2]    = {512.0f, 512.0f};
uint8_t  idx = 0;
uint8_t  cnt = 0;
uint32_t nextT;

// 切換通道後第一次轉換容易受前一通道殘留電荷影響，所以先丟掉一次再讀
int readChannel(uint8_t pin) {
  analogRead(pin);
  return analogRead(pin);
}

void setup() {
  Serial.begin(BAUD);

  // 開機先量約 1 秒，估計兩路直流偏移（此時請讓雙手放鬆）
  float s[2] = {0, 0};
  for (int i = 0; i < 500; i++) {
    for (uint8_t c = 0; c < 2; c++) s[c] += readChannel(PINS[c]);
    delay(2);
  }
  for (uint8_t c = 0; c < 2; c++) {
    dc[c] = s[c] / 500.0f;
    for (uint8_t i = 0; i < WIN; i++) sqBuf[c][i] = 0;
  }
  nextT = micros();
}

void loop() {
  uint32_t now = micros();
  if ((int32_t)(now - nextT) < 0) return;            // 還沒到下一個取樣點
  nextT += TS_US;

  for (uint8_t c = 0; c < 2; c++) {
    int raw = readChannel(PINS[c]);
    dc[c] += (raw - dc[c]) * DC_ALPHA;
    float d = raw - dc[c];
    uint32_t sq = (uint32_t)(d * d);

    sumSq[c] -= sqBuf[c][idx];                       // 移動視窗：減舊、加新
    sqBuf[c][idx] = sq;
    sumSq[c] += sq;
  }
  idx = (idx + 1) % WIN;

  if (++cnt >= SEND_EVERY) {
    cnt = 0;
    float rmsL = sqrt((float)sumSq[0] / WIN);
    float rmsR = sqrt((float)sumSq[1] / WIN);
    Serial.print(rmsL, 2);
    Serial.print(',');
    Serial.println(rmsR, 2);
  }
}

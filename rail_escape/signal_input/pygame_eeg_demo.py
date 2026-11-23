"""
pygame_eeg_demo.py -- 最小的 pygame 範例：球的高度跟著專注程度 (P(Focus)) 移動

執行順序 (都在 repo 根目錄)
  1. 終端機 A：先啟動即時判斷並完成校正 (看到「即時判斷開始」之後才算好)
       python rail_escape/signal_input/realtime_focus.py --model focus_relax_model_3s.joblib --source brainlink --port <COM埠> --calibrate 40 --udp 127.0.0.1:9000
  2. 終端機 B：python rail_escape/signal_input/pygame_eeg_demo.py

沒戴頭戴裝置時也能開發：按住空白鍵 = 假裝專注，放開 = 假裝放鬆 (只在沒收到真實資料時有效)。
"""
import pygame

if __package__:
    from .brain_receiver import BrainReceiver
else:                                             # python rail_escape/signal_input/pygame_eeg_demo.py
    from brain_receiver import BrainReceiver

W, H = 640, 400


def main():
    pygame.init()
    screen = pygame.display.set_mode((W, H))
    pygame.display.set_caption("Focus demo")
    font = pygame.font.SysFont("microsoftjhenghei,arial", 24)
    clock = pygame.time.Clock()
    brain = BrainReceiver(port=9000)
    fake = 0.2                      # 沒有真實資料時用鍵盤模擬的值

    running = True
    while running:
        dt = clock.tick(60) / 1000
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                running = False

        brain.update(dt)
        keys = pygame.key.get_pressed()
        if brain.connected:
            level, label = brain.display, f"{brain.state}  P(Focus)={brain.p_focus:.2f}"
            if not brain.valid:
                label += "  (訊號無效)"
        else:
            fake += ((0.9 if keys[pygame.K_SPACE] else 0.1) - fake) * (1 - 2.718 ** (-dt / 0.4))
            level = fake
            label = "等待腦波資料 / 已中斷 (空白鍵 = 模擬專注)" if brain.t_last is None else "腦波資料中斷 (空白鍵 = 模擬專注)"

        screen.fill((20, 22, 30))
        # 專注能量條
        pygame.draw.rect(screen, (60, 64, 80), (40, 40, 40, H - 80), border_radius=6)
        bar_h = int((H - 80) * level)
        color = (90, 200, 120) if level >= 0.5 else (90, 140, 220)
        pygame.draw.rect(screen, color, (40, 40 + (H - 80) - bar_h, 40, bar_h), border_radius=6)
        # 球：越專注越高
        y = int(H - 60 - level * (H - 120))
        pygame.draw.circle(screen, color, (W // 2, y), 28)
        screen.blit(font.render(label, True, (230, 230, 235)), (110, 20))
        pygame.display.flip()

    brain.close()
    pygame.quit()


if __name__ == "__main__":
    main()

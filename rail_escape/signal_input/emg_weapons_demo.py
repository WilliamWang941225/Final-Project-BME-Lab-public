"""
emg_weapons_demo.py —— 雙手 EMG 蓄力武器測試畫面（pygame）
藍色幽靈 = 左手鈴鐺 [F]，琥珀色幽靈 = 右手提燈 [J]

安裝：   pip install pyserial==3.5   (pygame-ce、numpy 已在 requirements.txt；不要另裝 pygame)
真實 EMG： python rail_escape/signal_input/emg_weapons_demo.py --port COM5
鍵盤模擬： python rail_escape/signal_input/emg_weapons_demo.py --sim
          按住 F = 左手用力，按住 J = 右手用力；數字鍵 1~5 設定模擬力量 20%~100%
"""
import argparse

import pygame

if __package__:
    from .emg_bridge import EMGWeaponInput
    from .emg_weapons import IDLE, CHARGING, READY
else:                                             # python rail_escape/signal_input/emg_weapons_demo.py
    from emg_bridge import EMGWeaponInput
    from emg_weapons import IDLE, CHARGING, READY

BLUE, AMBER = (90, 150, 255), (255, 180, 40)
STATE_TEXT = {IDLE: "待機", CHARGING: "蓄力中", READY: "蓄滿！放開出招"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default=None)
    ap.add_argument("--sim", action="store_true", help="用鍵盤 F / J 模擬，不接 Arduino")
    args = ap.parse_args()

    emg = EMGWeaponInput(port=args.port, sim=args.sim)
    emg.start()                                   # 真實模式：在終端機完成 4 段校準後才開視窗

    pygame.init()
    screen = pygame.display.set_mode((900, 520))
    pygame.display.set_caption("EMG Ghost Weapons")
    clock = pygame.time.Clock()
    names = "microsoftjhenghei,microsoftyahei,pingfangtc,heititc,notosanscjktc,notosanscjk,arial"
    font = pygame.font.SysFont(names, 22)
    big = pygame.font.SysFont(names, 30, bold=True)

    # (武器名稱, x, 顏色, 標題, 按鍵標示, 即時力度的 key)
    ghosts = [
        ("bell", 250, BLUE, "藍色幽靈・左手鈴鐺", "[F]", "left"),
        ("lantern", 650, AMBER, "琥珀色幽靈・右手提燈", "[J]", "right"),
    ]
    pos = {g[0]: g[1] for g in ghosts}
    color = {g[0]: g[2] for g in ghosts}
    rings, last_force = [], {"bell": None, "lantern": None}

    running = True
    while running:
        dt = clock.tick(60) / 1000.0
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                running = False
            elif e.type == pygame.KEYDOWN and pygame.K_1 <= e.key <= pygame.K_5:
                emg.sim_force = 0.2 * (e.key - pygame.K_0)
        if emg.sim:
            emg.feed_keyboard(pygame.key.get_pressed())

        for a in emg.poll_attacks():
            rings.append({"x": pos[a["weapon"]], "r": a["range"], "color": color[a["weapon"]], "age": 0.0})
            last_force[a["weapon"]] = a["force"]
        s = emg.state()

        screen.fill((18, 18, 30))
        if not s["connected"]:
            warn = big.render("EMG 訊號中斷：檢查 USB 線與 Arduino", True, (255, 110, 110))
            screen.blit(warn, (450 - warn.get_width() // 2, 40))
        for name, x, col, title, key, live_key in ghosts:
            w = s[name]
            ready = w["state"] == READY
            body = tuple(min(255, c + 60) for c in col) if ready else col
            pygame.draw.circle(screen, body, (x, 230), 44)
            pygame.draw.circle(screen, (20, 20, 30), (x - 15, 220), 6)
            pygame.draw.circle(screen, (20, 20, 30), (x + 15, 220), 6)
            t = font.render(title, True, col)
            screen.blit(t, (x - t.get_width() // 2, 130))
            kt = font.render(key, True, (200, 200, 200))
            screen.blit(kt, (x - kt.get_width() // 2, 160))

            bx, by, bw, bh = x - 120, 330, 240, 22
            pygame.draw.rect(screen, (50, 50, 70), (bx, by, bw, bh), border_radius=6)
            pygame.draw.rect(screen, (255, 255, 255) if ready else col,
                             (bx, by, int(bw * w["progress"]), bh), border_radius=6)
            st = font.render(STATE_TEXT[w["state"]], True, (230, 230, 230))
            screen.blit(st, (x - st.get_width() // 2, by + 30))

            if w["state"] != IDLE:
                label = ("鎖定力量 " if ready else "平均力量 ") + f"{w['force'] * 100:.0f}%"
                ft = big.render(label, True, col)
                screen.blit(ft, (x - ft.get_width() // 2, 395))
                rng = font.render(f"預期範圍 {w['range']:.0f}", True, (170, 170, 190))
                screen.blit(rng, (x - rng.get_width() // 2, 435))
            elif last_force[name] is not None:
                ft = font.render(f"上次力量 {last_force[name] * 100:.0f}%", True, (140, 140, 160))
                screen.blit(ft, (x - ft.get_width() // 2, 395))

            live = max(0.0, min(1.0, s["live"][live_key]))
            pygame.draw.rect(screen, (60, 60, 80), (bx, by + 78, bw, 6))
            pygame.draw.rect(screen, (140, 140, 160), (bx, by + 78, int(bw * live), 6))

        for r in rings[:]:
            r["age"] += dt
            if r["age"] > 0.5:
                rings.remove(r)
                continue
            a = 1 - r["age"] / 0.5
            pygame.draw.circle(screen, tuple(int(c * a) for c in r["color"]),
                               (r["x"], 230), int(r["r"]), 4)

        pygame.display.flip()

    pygame.quit()
    emg.stop()


if __name__ == "__main__":
    main()

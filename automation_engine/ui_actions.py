"""UI actions."""
import time

import pyautogui
from PIL.Image import Image
from typing import override


class UIAction:
    """Perform UI actions."""
    @override
    def __init__(self, logger, kr_corr: list = None) -> None:
        self.logger = logger
        if kr_corr:
            self.kr_x, self.kr_y, self.kr_w, self.kr_h = kr_corr

        self.screen_size = pyautogui.size()

    def update_coors(self, kr_corr):
        self.kr_x, self.kr_y, self.kr_w, self.kr_h = kr_corr

    def screenshot(self) -> Image:

        x, y, w, h = int(self.kr_x), int(self.kr_y), int(self.kr_w), int(self.kr_h)
        screenshot = pyautogui.screenshot(region=(x, y, w, h))
        coors = [(x, y), (w, h)]

        self.logger.info(f"Capturing Kroll window screenshot @ {coors}")

        return screenshot

    def write_text(self, x=None, y=None, text="", action=None) -> None:
        if x and y:
            x, y = int(x), int(y)
            self.double_click_at(x, y)
            coors = (x, y)
            self.logger.info(f"Writing Text: {text} @ {coors}")
            pyautogui.press("backspace")
        else:
            self.logger.info(f"Writing Text: {text}")

        pyautogui.write(text)
        if action:
            pyautogui.press(action)

    def double_click_at(self, x, y) -> None:
        x, y = int(x), int(y)
        coors = (x, y)
        self.logger.info(f"Double click @ {coors}")

        pyautogui.doubleClick(x, y)

    def move_cursor_at(self, x, y):
        x, y = int(x), int(y)
        coors = (x, y)
        self.logger.info(f"Move Cursor @ {coors}")

        pyautogui.moveTo(x, y, duration=1)

    def click_at(self, x, y) -> None:
        x, y = int(x), int(y)
        coors = (x, y)
        self.logger.info(f"Single click @ {coors}")

        pyautogui.click(x, y)

    def action(self, action=None) -> None:
        self.logger.info(f"Pressing button @ {action}")

        pyautogui.press(action)

    def alt_hotkey(self, key) -> None:
        self.logger.info(f"Pressing, Alt+{key}")
        pyautogui.hotkey("alt", key)

    def ctrl_hotkey(self, key) -> None:
        self.logger.info(f"Pressing, Ctrl+{key}")
        pyautogui.hotkey("ctrl", key)

    def shift_hotkey(self, key) -> None:
        self.logger.info(f"Pressing, Shift+{key}")
        pyautogui.hotkey("shift", key)

    def sleep(self, sec) -> None:
        self.logger.info(f"Waiting for {sec} sec")
        time.sleep(sec)

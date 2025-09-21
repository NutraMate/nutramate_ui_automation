import time
import ctypes
import win32gui
import win32con
import win32api
from ctypes import wintypes


class WinSoftwareManager:
    def __init__(self, keyword, logger):
        """
        Initializes the manager with a keyword to search within window titles.

        Args:
            keyword (str): The substring to search for in window titles.
        """
        self.keyword = keyword
        self.windows = []
        self.logger = logger

    def _refresh_windows(self):
        self.windows = self._enumerate_windows()

    @staticmethod
    def _enumerate_windows():
        """
        Enumerates all visible top-level windows and collects their handles and titles.

        Returns:
            List of tuples (hwnd, title) for each window.
        """
        windows = []

        def callback(hwnd, extra):
            if win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd)
                if title:
                    windows.append((hwnd, title))
            return True

        win32gui.EnumWindows(callback, None)
        return windows

    def get_all_titles(self):
        """
        Returns:
            A list of all window titles.
        """
        self._refresh_windows()
        all_titles = [title for hwnd, title in self.windows]
        self.logger.info(f"All available window titles: {all_titles}")

        return all_titles

    def open_software(self, full_screen=False):
        """
        Finds and opens (brings to the foreground) the first window whose title contains the keyword.

        Args:
            full_screen (bool): If True, the window is resized to full screen.

        Returns:
            The handle (hwnd) of the opened window.

        Raises:
            Exception: If no window is found with the specified keyword.
        """
        self._refresh_windows()
        kw = self.keyword
        candidates = [(hwnd, title) for hwnd, title in self.windows if kw in title]
        if not candidates:
            raise Exception(f"No window found with '{self.keyword}' in its title.")

        for hwnd, title in candidates:
            self.logger.info(f"[WinManager] Step 1 - Found window: '{title}' (hwnd: {hwnd}).")
            # Restore & foreground
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(hwnd)

            # Verify we can get a sane rect (auto-retry inside)
            starting_corr, window_size = self.get_window_geometry(hwnd)
            if all(window_size):
                if full_screen:
                    win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
                    self.logger.info("[WinManager] Full screen mode enabled. Maximizing the window.")
                return hwnd  # success, first valid
            else:
                self.logger.info(f"[WinManager] '{title}' has invalid rect, trying next candidate...")

        raise Exception("All matching windows had invalid geometry after retries.")

    def center_window(self, hwnd):
        """
        Centers the specified window on the screen.

        Args:
            hwnd: The handle of the window to be centered.

        Returns:
            A tuple containing:
                - (new_left, new_top): The new top-left coordinates after centering.
                - width: The width of the window.
                - height: The height of the window.
        """
        # Get current window dimensions
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        width = right - left
        height = bottom - top

        # Get screen resolution
        screen_width = win32api.GetSystemMetrics(win32con.SM_CXSCREEN)
        screen_height = win32api.GetSystemMetrics(win32con.SM_CYSCREEN)

        # Calculate new coordinates to center the window
        new_left = (screen_width - width) // 2
        new_top = (screen_height - height) // 2

        # Move the window to the new centered position without changing its size
        win32gui.MoveWindow(hwnd, new_left, new_top, width, height, True)
        self.logger.info(f"[WinManager] Step 2 - Window moved to center at: ({new_left}, {new_top})")

        return (new_left, new_top), width, height

    def get_window_geometry(self, hwnd):
        """
        Retrieves the starting coordinates and size of the given window.

        Args:
            hwnd: The handle of the window.

        Returns:
            A tuple containing:
                - (left, top): The top-left coordinates.
                - width: The width of the window.
                - height: The height of the window.
        """
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        width = right - left
        height = bottom - top
        self.logger.info(f"[WinManager] Step 3 - Collect Coordinates: ({left}, {top}), {(width, height)}")

        return (left, top), (width, height)

    def check_screen_settings(self, required_res=(1920, 1080), required_scaling=125):
        """
        Checks primary display settings on Windows and prints a message if they
        are not 1920x1080 at 125% scaling.

        Returns:
            (ok: bool, info: dict) -> ok is True if settings match, else False.
                                      info = {"width": int, "height": int, "scaling_percent": int}
        """
        # Ensure we're on Windows / have user32
        try:
            user32 = ctypes.windll.user32
        except AttributeError:
            self.logger.info("This check currently supports Windows only.")
            return False, None

        # Try to be DPI aware so we get physical pixels
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-monitor DPI aware
        except Exception:
            try:
                user32.SetProcessDPIAware()  # System DPI aware
            except Exception:
                pass  # Best effort on older systems

        # Get primary screen resolution in pixels
        width = user32.GetSystemMetrics(0)      # SM_CXSCREEN
        height = user32.GetSystemMetrics(1)     # SM_CYSCREEN

        # Get system DPI -> scaling% (96 DPI = 100%)
        LOGPIXELSX = 88
        try:
            get_dpi_for_system = user32.GetDpiForSystem
            get_dpi_for_system.restype = ctypes.c_uint
            dpi = get_dpi_for_system()
        except AttributeError:
            hdc = user32.GetDC(0)
            dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, LOGPIXELSX)
            user32.ReleaseDC(0, hdc)

        scaling_percent = int(round(dpi / 96 * 100))

        ok = (width, height) == required_res and scaling_percent == required_scaling
        if not ok:
            req_w, req_h = required_res
            message = f"Current Screen - {width}x{height} at {scaling_percent}% scaling."
            message += f" Please update screen resolution to {req_w}x{req_h} and scaling to {required_scaling}%."
        else:
            message = f"Screen resolution and scaling are correctly set: {width}x{height} at {scaling_percent}%."

        self.logger.info(message)

        return ok, message

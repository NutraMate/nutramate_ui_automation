import win32gui
import win32con
import win32api


class WinSoftwareManager:
    def __init__(self, keyword, logger):
        """
        Initializes the manager with a keyword to search within window titles.

        Args:
            keyword (str): The substring to search for in window titles.
        """
        self.keyword = keyword
        self.windows = self._enumerate_windows()
        self.logger = logger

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
        matching_windows = [(hwnd, title) for hwnd, title in self.windows if self.keyword in title]
        if not matching_windows:
            raise Exception(f"No window found with '{self.keyword}' in its title.")

        hwnd, title = matching_windows[0]
        self.logger.info(f"[WinManager] Step 1 - Found window: '{title}' (hwnd: {hwnd}).")

        # Restore the window if it is minimized and bring it to the foreground
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.SetForegroundWindow(hwnd)

        if full_screen:
            win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
            self.logger.info("[WinManager] Full screen mode enabled. Maximizing the window.")

        return hwnd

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

        return (left, top), width, height

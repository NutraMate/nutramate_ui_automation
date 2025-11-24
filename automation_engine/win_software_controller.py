import re
import ctypes
import win32gui
import win32con
import win32api

try:
    import win32process
except ImportError:
    win32process = None


class WinSoftwareManager:
    _dpi_aware_set = False

    def __init__(self, keyword, logger):
        """
        Initializes the manager with a keyword to search within window titles.

        Args:
            keyword (str): The substring to search for in window titles.
            logger: Logger instance for output.
        """
        self.keyword = keyword
        self.logger = logger
        self._windows_cache = []

    def _refresh_windows(self):
        """Enumerates all visible top-level windows and caches their handles and titles."""
        self._windows_cache = []

        def callback(hwnd, _):
            if win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd)
                if title:
                    self._windows_cache.append((hwnd, title))
            return True

        win32gui.EnumWindows(callback, None)

    def get_all_titles(self):
        """
        Returns:
            A list of all window titles.
        """
        self._refresh_windows()
        titles = [title for _, title in self._windows_cache]
        self.logger.info(f"All available window titles: {titles}")
        return titles

    def get_active_window_info(self, visible_only=True):
        """
        Retrieves comprehensive information about the currently active (foreground) window.

        Args:
            visible_only (bool): If True, return only visible child controls. Default True.

        Returns:
            Dict containing:
                - 'hwnd': Window handle
                - 'title': Window title
                - 'coords': (left, top) coordinates
                - 'size': (width, height)
                - 'geometry': [x, y, width, height]
                - 'class_name': Window class name
                - 'process_id': Process ID (if win32process available)
                - 'window_content': List of all child controls with their properties
            Returns None if no active window found.
        """
        try:
            hwnd = win32gui.GetForegroundWindow()
            if not hwnd:
                self.logger.warning("No active window found.")
                return None

            title = win32gui.GetWindowText(hwnd)
            coords, size = self._get_window_rect(hwnd)
            class_name = win32gui.GetClassName(hwnd)

            info = {
                'hwnd': hwnd,
                'title': title,
                'coords': coords,
                'size': size,
                'geometry': [coords[0], coords[1], size[0], size[1]],
                'class_name': class_name
            }

            # Get process ID if module available
            if win32process:
                _, process_id = win32process.GetWindowThreadProcessId(hwnd)
                info['process_id'] = process_id

            # Extract advanced window content
            info['window_content'] = self._extract_window_content(hwnd, visible_only)

            self.logger.info(f"Active window: '{title}' at {coords}, size {size}")
            self.logger.info(f"Extracted {len(info['window_content'])} child controls "
                             f"({'visible only' if visible_only else 'all'})")
            return info

        except Exception as e:
            self.logger.error(f"Error getting active window info: {e}")
            return None

    def _extract_window_content(self, hwnd, visible_only=True):
        """
        Extracts all child controls and their properties from a window.

        Args:
            hwnd: Parent window handle
            visible_only (bool): If True, return only visible controls

        Returns:
            List of dicts, each containing control information:
                - 'hwnd': Control handle
                - 'text': Control text/content
                - 'class_name': Control class (Button, Static, Edit, etc.)
                - 'control_id': Control ID
                - 'coords': (x, y) relative to screen
                - 'size': (width, height)
                - 'is_visible': Visibility state
                - 'is_enabled': Enabled state
                - 'window_styles': Window style flags
        """
        controls = []

        def enum_callback(child_hwnd, _):
            try:
                # Check visibility first if filtering
                is_visible = win32gui.IsWindowVisible(child_hwnd)
                if visible_only and not is_visible:
                    return True  # Skip this control, continue enumeration

                # Get basic properties
                text = win32gui.GetWindowText(child_hwnd)
                class_name = win32gui.GetClassName(child_hwnd)
                control_id = win32gui.GetDlgCtrlID(child_hwnd)

                # Get geometry
                coords, size = self._get_window_rect(child_hwnd)

                # Get state information
                is_enabled = win32gui.IsWindowEnabled(child_hwnd)

                # Get window styles
                window_styles = win32gui.GetWindowLong(child_hwnd, win32con.GWL_STYLE)

                control_info = {
                    'hwnd': child_hwnd,
                    'text': text,
                    'class_name': class_name,
                    'control_id': control_id,
                    'coords': coords,
                    'size': size,
                    'is_visible': is_visible,
                    'is_enabled': is_enabled,
                    'window_styles': window_styles
                }

                controls.append(control_info)

            except Exception as e:
                # Some controls may fail, continue enumeration
                self.logger.debug(f"Could not extract info from control {child_hwnd}: {e}")

            return True  # Continue enumeration

        try:
            # Enumerate all child windows/controls
            win32gui.EnumChildWindows(hwnd, enum_callback, None)

            # Sort by position (top to bottom, left to right) for readability
            controls.sort(key=lambda c: (c['coords'][1], c['coords'][0]))

        except Exception as e:
            self.logger.error(f"Error enumerating child windows: {e}")

        return controls

    def get_kroll_window(self, pattern=r'^\d+-.*', bring_to_top=True, center=True):
        """
        Finds and manages Kroll window (title matching pattern like '123-...').

        Args:
            pattern (str): Regex pattern to match Kroll window titles.
            bring_to_top (bool): If True, brings window to foreground.
            center (bool): If True, centers the window after bringing to top.

        Returns:
            Dict containing:
                - 'hwnd': Window handle
                - 'title': Window title
                - 'coords': (x, y) top-left coordinates
                - 'size': (width, height)
                - 'geometry': [x, y, width, height] for compatibility
            Returns None if no matching window found.
        """
        try:
            # Get all window titles
            all_titles = self.get_all_titles()

            # Filter for Kroll pattern
            regex = re.compile(pattern)
            filtered_titles = [title for title in all_titles if regex.match(title)]

            if not filtered_titles:
                self.logger.warning(f"No Kroll window found matching pattern: {pattern}")
                return None

            self.logger.info(f"Filtered Kroll applications: {filtered_titles}")

            # Use first match
            kroll_title = filtered_titles[0]

            # Find the window handle
            kroll_hwnd = None
            for hwnd, title in self._windows_cache:
                if title == kroll_title:
                    kroll_hwnd = hwnd
                    break

            if not kroll_hwnd:
                self.logger.error(f"Could not find handle for Kroll window: {kroll_title}")
                return None

            # Bring to top if requested
            if bring_to_top:
                win32gui.ShowWindow(kroll_hwnd, win32con.SW_RESTORE)
                win32gui.SetForegroundWindow(kroll_hwnd)
                self.logger.info(f"Brought Kroll window to foreground: '{kroll_title}'")

            # Center if requested
            if center:
                self.center_window(kroll_hwnd)

            # Get geometry
            coords, size = self._get_window_rect(kroll_hwnd)

            result = {
                'hwnd': kroll_hwnd,
                'title': kroll_title,
                'coords': coords,
                'size': size,
                'geometry': [coords[0], coords[1], size[0], size[1]]  # [x, y, w, h]
            }

            self.logger.info(f"Kroll window geometry: {result['geometry']}")
            return result

        except Exception as e:
            self.logger.error(f"Error managing Kroll window: {e}")
            return None

    def open_software(self, full_screen=False):
        """
        Finds and opens (brings to the foreground) the first window whose title contains the keyword.

        Args:
            full_screen (bool): If True, the window is maximized.

        Returns:
            The handle (hwnd) of the opened window.

        Raises:
            Exception: If no window is found with the specified keyword.
        """
        self._refresh_windows()
        candidates = [(hwnd, title) for hwnd, title in self._windows_cache
                      if self.keyword in title]

        if not candidates:
            raise Exception(f"No window found with '{self.keyword}' in its title.")

        for hwnd, title in candidates:
            self.logger.info(f"[WinManager] Step 1 - Found window: '{title}' (hwnd: {hwnd}).")

            # Restore and bring to foreground
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(hwnd)

            # Verify valid window geometry
            _, window_size = self._get_window_rect(hwnd)
            if all(window_size):
                if full_screen:
                    win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
                    self.logger.info("[WinManager] Full screen mode enabled. Maximizing the window.")
                return hwnd

            self.logger.info(f"[WinManager] '{title}' has invalid rect, trying next candidate...")

        raise Exception("All matching windows had invalid geometry.")

    def center_window(self, hwnd):
        """
        Centers the specified window on the screen.

        Args:
            hwnd: The handle of the window to be centered.

        Returns:
            Tuple of ((new_left, new_top), width, height).
        """
        coords, (width, height) = self._get_window_rect(hwnd)

        # Get screen resolution
        screen_width = win32api.GetSystemMetrics(win32con.SM_CXSCREEN)
        screen_height = win32api.GetSystemMetrics(win32con.SM_CYSCREEN)

        # Calculate centered position
        new_left = (screen_width - width) // 2
        new_top = (screen_height - height) // 2

        # Move window to center
        win32gui.MoveWindow(hwnd, new_left, new_top, width, height, True)
        self.logger.info(f"[WinManager] Step 2 - Window moved to center at: ({new_left}, {new_top})")

        return (new_left, new_top), width, height

    def get_window_geometry(self, hwnd):
        """
        Retrieves the starting coordinates and size of the given window.

        Args:
            hwnd: The handle of the window.

        Returns:
            Tuple of ((left, top), (width, height)).
        """
        coords, size = self._get_window_rect(hwnd)
        self.logger.info(f"[WinManager] Step 3 - Collect Coordinates: {coords}, {size}")
        return coords, size

    def _get_window_rect(self, hwnd):
        """
        Internal method to extract window rectangle.

        Returns:
            Tuple of ((left, top), (width, height)).
        """
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        return (left, top), (right - left, bottom - top)

    def check_screen_settings(self, required_res=(1920, 1080), required_scaling=125):
        """
        Checks primary display settings on Windows.

        Args:
            required_res: Tuple of (width, height) for required resolution.
            required_scaling: Required scaling percentage.

        Returns:
            Tuple of (ok: bool, message: str).
        """
        # Set DPI awareness once per process
        if not WinSoftwareManager._dpi_aware_set:
            self._set_dpi_awareness()
            WinSoftwareManager._dpi_aware_set = True

        user32 = ctypes.windll.user32

        # Get primary screen resolution
        width = user32.GetSystemMetrics(0)  # SM_CXSCREEN
        height = user32.GetSystemMetrics(1)  # SM_CYSCREEN

        # Get system DPI for scaling calculation
        dpi = self._get_system_dpi(user32)
        scaling_percent = int(round(dpi / 96 * 100))

        ok = (width, height) == required_res and scaling_percent == required_scaling

        if ok:
            message = f"Screen resolution and scaling are correctly set: {width}x{height} at {scaling_percent}%."
        else:
            req_w, req_h = required_res
            message = (f"Current Screen - {width}x{height} at {scaling_percent}% scaling. "
                       f"Please update screen resolution to {req_w}x{req_h} and scaling to {required_scaling}%.")

        self.logger.info(message)
        return ok, message

    @staticmethod
    def _set_dpi_awareness():
        """Set process DPI awareness for accurate screen measurements."""
        try:
            # Try per-monitor DPI awareness first (Windows 8.1+)
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            try:
                # Fall back to system DPI awareness (Windows Vista+)
                ctypes.windll.user32.SetProcessDPIAware()
            except (AttributeError, OSError):
                pass  # Best effort on older systems

    @staticmethod
    def _get_system_dpi(user32):
        """Get system DPI value."""
        try:
            # Windows 10 1607+ method
            get_dpi_for_system = user32.GetDpiForSystem
            get_dpi_for_system.restype = ctypes.c_uint
            return get_dpi_for_system()
        except AttributeError:
            # Fallback for older Windows versions
            LOGPIXELSX = 88
            hdc = user32.GetDC(0)
            dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, LOGPIXELSX)
            user32.ReleaseDC(0, hdc)
            return dpi
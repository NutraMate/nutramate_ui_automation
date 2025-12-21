import re
import ctypes
import time
import win32gui
import win32con
import win32api

try:
    import win32process
except ImportError:
    win32process = None

# Timing constants for Windows UI operations
WAIT_WINDOW_RESTORE = 0.15
WAIT_FOREGROUND_SET = 0.2
WAIT_WINDOW_MAXIMIZE = 0.15
WAIT_WINDOW_MOVE = 0.1
WAIT_ACTIVE_WINDOW = 0.15
WAIT_WINDOW_REFRESH = 0.05

# Window load detection constants
LOAD_CHECK_INTERVAL = 0.15  # Time between stability checks
LOAD_STABILITY_CHECKS = 3  # Number of consistent checks required
LOAD_MAX_WAIT_TIME = 10.0  # Maximum time to wait for window load
LOAD_RESPONSIVENESS_TIMEOUT = 1000  # Milliseconds for SendMessageTimeout


class WinSoftwareManager:
    _dpi_aware_set = False

    def __init__(self, logger):
        """
        Initializes the manager for Windows software control.

        Args:
            logger: Logger instance for output.
        """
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
        time.sleep(WAIT_WINDOW_REFRESH)

    def _get_window_rect(self, hwnd):
        """
        Internal method to extract window rectangle.

        Returns:
            Tuple of ((left, top), (width, height)).
        """
        try:
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            return (left, top), (right - left, bottom - top)
        except Exception as e:
            self.logger.warning(f"Could not get rect for window {hwnd}: {e}")
            return (0, 0), (0, 0)

    def _get_parent_hwnd(self, hwnd):
        """Safely get parent window handle."""
        try:
            return win32gui.GetParent(hwnd)
        except:
            return 0

    def _get_owner_hwnd(self, hwnd):
        """Safely get owner window handle."""
        try:
            return win32gui.GetWindow(hwnd, win32con.GW_OWNER)
        except:
            return 0

    def _get_process_id(self, hwnd):
        """Safely get process ID for window."""
        if win32process:
            try:
                _, process_id = win32process.GetWindowThreadProcessId(hwnd)
                return process_id
            except:
                pass
        return None

    def _build_window_info(self, hwnd, title=None, include_class=False, include_content=False, visible_only=True):
        """
        Builds standardized window info dictionary.

        Args:
            hwnd: Window handle.
            title: Window title (fetched if None).
            include_class: Include class_name, parent_hwnd, owner_hwnd, process_id.
            include_content: Include child window content.
            visible_only: For content extraction, only visible controls.

        Returns:
            Dict with window information.
        """
        if title is None:
            title = win32gui.GetWindowText(hwnd)

        coords, size = self._get_window_rect(hwnd)

        info = {
            'hwnd': hwnd,
            'title': title,
            'coords': coords,
            'size': size,
            'geometry': [coords[0], coords[1], size[0], size[1]]
        }

        if include_class:
            info['class_name'] = win32gui.GetClassName(hwnd)
            info['parent_hwnd'] = self._get_parent_hwnd(hwnd)
            info['owner_hwnd'] = self._get_owner_hwnd(hwnd)
            process_id = self._get_process_id(hwnd)
            if process_id is not None:
                info['process_id'] = process_id

        if include_content:
            info['window_content'] = self._extract_window_content(hwnd, visible_only)

        return info

    def _bring_to_foreground(self, hwnd, title=None):
        """
        Consolidated foreground logic - restores and brings window to foreground.

        Args:
            hwnd: Window handle.
            title: Window title for logging (fetched if None).

        Returns:
            bool: True if successful.
        """
        if title is None:
            title = win32gui.GetWindowText(hwnd)

        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        time.sleep(WAIT_WINDOW_RESTORE)

        try:
            win32gui.SetForegroundWindow(hwnd)
            self.logger.info(f"Successfully brought window to foreground: '{title}'")
            return True
        except Exception as e:
            self.logger.warning(f"SetForegroundWindow failed: {e}. Trying alternative method...")
            self._force_foreground_window(hwnd)
            return True

    def _force_foreground_window(self, hwnd):
        """
        Alternative method to force a window to foreground when SetForegroundWindow fails.

        Args:
            hwnd: Window handle to bring to foreground
        """
        if not win32process:
            return

        try:
            current_fg = win32gui.GetForegroundWindow()
            if current_fg == hwnd:
                return

            current_thread = win32api.GetWindowThreadProcessId(current_fg)[0] if current_fg else 0
            target_thread = win32api.GetWindowThreadProcessId(hwnd)[0]
            threads_differ = current_thread != target_thread

            if threads_differ:
                win32process.AttachThreadInput(current_thread, target_thread, True)

            win32gui.SetForegroundWindow(hwnd)
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetActiveWindow(hwnd)

            if threads_differ:
                win32process.AttachThreadInput(current_thread, target_thread, False)

            self.logger.info("Successfully forced window to foreground using alternative method")

        except Exception as e:
            self.logger.warning(f"Alternative foreground method failed: {e}")
            try:
                win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
                win32gui.SetActiveWindow(hwnd)
            except:
                pass

    def _verify_foreground(self, hwnd):
        """Verify window is foreground, retry once if not."""
        current_fg = win32gui.GetForegroundWindow()
        if current_fg != hwnd:
            self.logger.warning(f"Window {hwnd} not foreground after SetForegroundWindow. Current: {current_fg}")
            try:
                win32gui.SetForegroundWindow(hwnd)
                time.sleep(WAIT_FOREGROUND_SET)
            except:
                pass

    def _is_window_responsive(self, hwnd):
        """Check if window is responsive using SendMessageTimeout."""
        try:
            result = ctypes.c_ulong()
            ret = ctypes.windll.user32.SendMessageTimeoutW(
                hwnd, win32con.WM_NULL, 0, 0,
                win32con.SMTO_ABORTIFHUNG,
                LOAD_RESPONSIVENESS_TIMEOUT,
                ctypes.byref(result)
            )
            return ret != 0
        except Exception as e:
            self.logger.debug(f"Responsiveness check failed: {e}")
            return False

    def _get_child_count(self, hwnd):
        """Get count of child windows."""
        count = [0]

        def counter(child_hwnd, _):
            count[0] += 1
            return True

        try:
            win32gui.EnumChildWindows(hwnd, counter, None)
        except:
            pass
        return count[0]

    def _get_content_texts(self, hwnd):
        """
        Extract all non-empty text values from child windows.

        Args:
            hwnd: Window handle.

        Returns:
            frozenset of non-empty text strings from children.
        """
        texts = set()

        def collect_callback(child_hwnd, _):
            try:
                text = win32gui.GetWindowText(child_hwnd)
                if text:
                    texts.add(text)
            except:
                pass
            return True

        try:
            win32gui.EnumChildWindows(hwnd, collect_callback, None)
        except:
            pass

        return frozenset(texts)

    def _wait_for_window_load(self, hwnd, max_wait=None):
        """
        Wait for window to fully load using combined detection approach.

        Combines:
        1. Child count stability - count stops changing
        2. Window responsiveness - responds to WM_NULL
        3. Text content stability - text values from children stop changing

        Args:
            hwnd: Window handle.
            max_wait: Maximum wait time in seconds.

        Returns:
            bool: True if window loaded successfully.
        """
        if max_wait is None:
            max_wait = LOAD_MAX_WAIT_TIME

        start_time = time.time()
        prev_child_count = -1
        prev_texts = None
        stable_count = 0

        self.logger.info(f"Waiting for window {hwnd} to fully load...")

        while (time.time() - start_time) < max_wait:
            # Check 1: Window responsiveness
            if not self._is_window_responsive(hwnd):
                self.logger.debug("Window not responsive, waiting...")
                time.sleep(LOAD_CHECK_INTERVAL)
                stable_count = 0
                prev_texts = None
                continue

            # Check 2: Child count stability
            current_child_count = self._get_child_count(hwnd)

            # Check 3: Text content stability
            current_texts = self._get_content_texts(hwnd)

            is_stable = (
                    current_child_count == prev_child_count and
                    current_child_count > 0 and
                    current_texts == prev_texts and
                    len(current_texts) > 0
            )

            if is_stable:
                stable_count += 1
            else:
                stable_count = 0

            prev_child_count = current_child_count
            prev_texts = current_texts

            self.logger.debug(
                f"Load check - children: {current_child_count}, texts: {len(current_texts)}, "
                f"stable: {stable_count}, responsive: True"
            )

            # Window considered loaded when all metrics stable
            if stable_count >= LOAD_STABILITY_CHECKS:
                elapsed = time.time() - start_time
                self.logger.info(
                    f"Window fully loaded in {elapsed:.2f}s "
                    f"(children: {current_child_count}, texts: {len(current_texts)})"
                )
                return True

            time.sleep(LOAD_CHECK_INTERVAL)

        elapsed = time.time() - start_time
        self.logger.warning(f"Window load timeout after {elapsed:.2f}s")
        return False

    def get_all_windows(self):
        """
        Gets all visible top-level windows with their handles and titles.

        Returns:
            List of dicts, each containing:
                - 'hwnd': Window handle (unique ID)
                - 'title': Window title
                - 'coords': (left, top) position
                - 'size': (width, height)
                - 'geometry': [left, top, width, height]
        """
        self._refresh_windows()
        windows = []
        for hwnd, title in self._windows_cache:
            coords, size = self._get_window_rect(hwnd)
            windows.append({
                'hwnd': hwnd,
                'title': title,
                'coords': coords,
                'size': size,
                'geometry': [coords[0], coords[1], size[0], size[1]]
            })
        self.logger.info(f"Found {len(windows)} visible windows")
        return windows

    def find_kroll_windows(self, pattern=r'^\d+-.*'):
        """
        Identifies all possible Kroll application windows matching the pattern.

        Args:
            pattern (str): Regex pattern to match Kroll window titles.

        Returns:
            List of dicts with window info, or empty list if none found.
        """
        self._refresh_windows()
        regex = re.compile(pattern)
        kroll_windows = []

        for hwnd, title in self._windows_cache:
            if regex.match(title):
                try:
                    is_visible = win32gui.IsWindowVisible(hwnd)
                    is_enabled = win32gui.IsWindowEnabled(hwnd)

                    window_info = self._build_window_info(hwnd, title, include_class=True)
                    window_info['is_visible'] = is_visible
                    window_info['is_enabled'] = is_enabled

                    kroll_windows.append(window_info)
                    self.logger.info(f"Found Kroll window: '{title}' (hwnd: {hwnd}, size: {window_info['size']})")

                except Exception as e:
                    self.logger.warning(f"Could not get info for window {hwnd}: {e}")

        self.logger.info(f"Total Kroll windows found: {len(kroll_windows)}")
        return kroll_windows

    def bring_window_to_top(self, hwnd, center=False, wait_load=True):
        """
        Brings a specific window to the foreground by its handle.

        Args:
            hwnd (int): Window handle to bring to top.
            center (bool): If True, centers the window after bringing to top.
            wait_load (bool): If True, waits for window to fully load.

        Returns:
            Dict containing window info if successful, None otherwise.
        """
        try:
            if not win32gui.IsWindow(hwnd):
                self.logger.error(f"Invalid window handle: {hwnd}")
                return None

            title = win32gui.GetWindowText(hwnd)
            self.logger.info(f"Attempting to bring window to top: '{title}' (hwnd: {hwnd})")

            self._bring_to_foreground(hwnd, title)
            time.sleep(WAIT_FOREGROUND_SET)

            if center:
                self.center_window(hwnd)
                time.sleep(WAIT_WINDOW_MOVE)

            if wait_load:
                self._wait_for_window_load(hwnd)

            result = self._build_window_info(hwnd, title)
            self.logger.info(f"Window brought to top successfully: {result['geometry']}")
            return result

        except Exception as e:
            self.logger.error(f"Error bringing window to top: {e}")
            return None

    def is_window_available(self, hwnd):
        """
        Checks if a window handle is valid and available.

        Args:
            hwnd (int): Window handle to check.

        Returns:
            Dict with availability info, or None if hwnd is invalid type.
        """
        try:
            if not isinstance(hwnd, int):
                self.logger.error(f"Invalid hwnd type: {type(hwnd)}, expected int")
                return None

            exists = win32gui.IsWindow(hwnd)

            if not exists:
                self.logger.info(f"Window handle {hwnd} does not exist (window closed)")
                return {
                    'available': False,
                    'exists': False,
                    'visible': False,
                    'enabled': False,
                    'title': None,
                    'message': 'Window does not exist or has been closed'
                }

            try:
                title = win32gui.GetWindowText(hwnd)
                visible = win32gui.IsWindowVisible(hwnd)
                enabled = win32gui.IsWindowEnabled(hwnd)
                available = exists and visible

                if available:
                    message = f"Window '{title}' is available and visible"
                elif not visible:
                    message = f"Window '{title}' exists but is hidden"
                elif not enabled:
                    message = f"Window '{title}' exists but is disabled"
                else:
                    message = f"Window '{title}' exists"

                result = {
                    'available': available,
                    'exists': exists,
                    'visible': visible,
                    'enabled': enabled,
                    'title': title,
                    'message': message
                }

                self.logger.info(f"Window check for {hwnd}: {message}")
                return result

            except Exception as e:
                self.logger.warning(f"Window {hwnd} exists but couldn't get details: {e}")
                return {
                    'available': False,
                    'exists': True,
                    'visible': False,
                    'enabled': False,
                    'title': None,
                    'message': f'Window exists but details unavailable: {e}'
                }

        except Exception as e:
            self.logger.error(f"Error checking window availability: {e}")
            return {
                'available': False,
                'exists': False,
                'visible': False,
                'enabled': False,
                'title': None,
                'message': f'Error checking window: {e}'
            }

    def get_active_window_info(self, visible_only=True, wait_load=True):
        """
        Retrieves comprehensive information about the currently active (foreground) window.

        Args:
            visible_only (bool): If True, return only visible child controls. Default True.
            wait_load (bool): If True, waits for window to fully load before extracting content.

        Returns:
            Dict containing window info, or None if no active window found.
        """
        try:
            time.sleep(WAIT_ACTIVE_WINDOW)

            hwnd = win32gui.GetForegroundWindow()
            if not hwnd:
                self.logger.warning("No active window found.")
                return None

            if wait_load:
                self._wait_for_window_load(hwnd)

            info = self._build_window_info(hwnd, include_class=True, include_content=True, visible_only=visible_only)

            self.logger.info(
                f"Active window: '{info['title']}' (hwnd: {hwnd}) at {info['coords']}, size {info['size']}")
            self.logger.info(f"Extracted {len(info['window_content'])} child controls")
            return info

        except Exception as e:
            self.logger.error(f"Error getting active window info: {e}")
            return None

    def _extract_window_content(self, hwnd, visible_only=True):
        """Extracts all child controls and their properties."""
        controls = []

        def enum_callback(child_hwnd, _):
            try:
                is_visible = win32gui.IsWindowVisible(child_hwnd)
                if visible_only and not is_visible:
                    return True

                coords, size = self._get_window_rect(child_hwnd)

                controls.append({
                    'hwnd': child_hwnd,
                    'text': win32gui.GetWindowText(child_hwnd),
                    'class_name': win32gui.GetClassName(child_hwnd),
                    'control_id': win32gui.GetDlgCtrlID(child_hwnd),
                    'coords': coords,
                    'size': size,
                    'is_visible': is_visible,
                    'is_enabled': win32gui.IsWindowEnabled(child_hwnd),
                    'window_styles': win32gui.GetWindowLong(child_hwnd, win32con.GWL_STYLE)
                })

            except Exception as e:
                self.logger.debug(f"Could not extract info from control {child_hwnd}: {e}")

            return True

        try:
            win32gui.EnumChildWindows(hwnd, enum_callback, None)
            controls.sort(key=lambda c: (c['coords'][1], c['coords'][0]))
        except Exception as e:
            self.logger.error(f"Error enumerating child windows: {e}")

        return controls

    def get_kroll_window(self, pattern=r'^\d+-.*', bring_to_top=True, center=True, wait_load=True):
        """
        Finds and manages Kroll window (title matching pattern like '123-...').

        Args:
            pattern (str): Regex pattern to match Kroll window titles.
            bring_to_top (bool): If True, brings window to foreground.
            center (bool): If True, centers the window after bringing to top.
            wait_load (bool): If True, waits for window to fully load.

        Returns:
            Dict containing window info if successful, None otherwise.
        """
        try:
            kroll_windows = self.find_kroll_windows(pattern)

            if not kroll_windows:
                self.logger.warning(f"No Kroll window found matching pattern: {pattern}")
                return None

            valid_windows = [w for w in kroll_windows if w['size'][0] > 0 and w['size'][1] > 0]

            if not valid_windows:
                self.logger.error("Found Kroll windows but all have invalid size (0, 0)")
                return None

            for window in valid_windows:
                kroll_hwnd = window['hwnd']
                kroll_title = window['title']

                try:
                    if bring_to_top:
                        self._bring_to_foreground(kroll_hwnd, kroll_title)
                        time.sleep(WAIT_FOREGROUND_SET)

                    if wait_load:
                        self._wait_for_window_load(kroll_hwnd)

                    if center:
                        self.center_window(kroll_hwnd)
                        time.sleep(WAIT_WINDOW_MOVE)

                    result = self._build_window_info(kroll_hwnd, kroll_title)
                    self.logger.info(f"Kroll window geometry: {result['geometry']}")
                    return result

                except Exception as e:
                    self.logger.warning(f"Failed to process Kroll window {kroll_hwnd}: {e}")
                    continue

            self.logger.error("All valid Kroll window candidates failed to activate")
            return None

        except Exception as e:
            self.logger.error(f"Error managing Kroll window: {e}")
            return None

    def bring_window_up(self, hwnd, full_screen=False, center=False, wait_load=True):
        """
        Brings a window to the foreground by its handle.

        Args:
            hwnd (int): Window handle to bring up.
            full_screen (bool): If True, the window is maximized.
            center (bool): If True, centers the window.
            wait_load (bool): If True, waits for window to fully load.

        Returns:
            The handle (hwnd) of the window if successful, None otherwise.
        """
        try:
            if not win32gui.IsWindow(hwnd):
                self.logger.error(f"Invalid window handle: {hwnd}")
                return None

            title = win32gui.GetWindowText(hwnd)
            self.logger.info(f"Bringing up window: '{title}' (hwnd: {hwnd})")

            self._bring_to_foreground(hwnd, title)
            time.sleep(WAIT_FOREGROUND_SET)

            self._verify_foreground(hwnd)

            _, window_size = self._get_window_rect(hwnd)
            if not all(window_size):
                self.logger.error(f"Window has invalid geometry: {window_size}")
                return None

            if full_screen:
                win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
                self.logger.info("Full screen mode enabled. Maximizing the window.")
                time.sleep(WAIT_WINDOW_MAXIMIZE)

            if center:
                self.center_window(hwnd)
                time.sleep(WAIT_WINDOW_MOVE)

            if wait_load:
                self._wait_for_window_load(hwnd)

            return hwnd

        except Exception as e:
            self.logger.error(f"Error bringing window up: {e}")
            return None

    def center_window(self, hwnd):
        """
        Centers the specified window on the screen.

        Args:
            hwnd: The handle of the window to be centered.

        Returns:
            Tuple of ((new_left, new_top), width, height).
        """
        coords, (width, height) = self._get_window_rect(hwnd)

        screen_width = win32api.GetSystemMetrics(win32con.SM_CXSCREEN)
        screen_height = win32api.GetSystemMetrics(win32con.SM_CYSCREEN)

        new_left = (screen_width - width) // 2
        new_top = (screen_height - height) // 2

        win32gui.MoveWindow(hwnd, new_left, new_top, width, height, True)
        self.logger.info(f"Window moved to center at: ({new_left}, {new_top})")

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
        self.logger.info(f"Collect Coordinates: {coords}, {size}")
        return coords, size

    def check_screen_settings(self, required_res=(1920, 1080), required_scaling=125):
        """
        Checks primary display settings on Windows.

        Args:
            required_res: Tuple of (width, height) for required resolution.
            required_scaling: Required scaling percentage.

        Returns:
            Tuple of (ok: bool, message: str).
        """
        if not WinSoftwareManager._dpi_aware_set:
            self._set_dpi_awareness()
            WinSoftwareManager._dpi_aware_set = True

        user32 = ctypes.windll.user32
        width = user32.GetSystemMetrics(0)
        height = user32.GetSystemMetrics(1)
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
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except (AttributeError, OSError):
                pass

    @staticmethod
    def _get_system_dpi(user32):
        """Get system DPI value."""
        try:
            get_dpi_for_system = user32.GetDpiForSystem
            get_dpi_for_system.restype = ctypes.c_uint
            return get_dpi_for_system()
        except AttributeError:
            LOGPIXELSX = 88
            hdc = user32.GetDC(0)
            dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, LOGPIXELSX)
            user32.ReleaseDC(0, hdc)
            return dpi
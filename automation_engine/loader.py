# overlay_loader.py
import multiprocessing as mp


def _loader_proc(stop_event, cmd_q, init_text, anchor, margin, alpha):
    import tkinter as tk
    from tkinter import ttk
    import ctypes, sys, queue

    # --- Windows helpers (click-through, non-activating) ---
    def _apply_win_clickthrough(root):
        if not sys.platform.startswith("win"):
            return
        try:
            hwnd = root.winfo_id()
            user32 = ctypes.windll.user32
            GWL_EXSTYLE       = -20
            WS_EX_TOOLWINDOW  = 0x00000080
            WS_EX_NOACTIVATE  = 0x08000000
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_LAYERED     = 0x00080000
            LWA_ALPHA         = 0x00000002
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ex |= (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_LAYERED)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)
            user32.SetLayeredWindowAttributes(hwnd, 0, alpha, LWA_ALPHA)
        except Exception:
            pass

    def _get_work_area():
        if not sys.platform.startswith("win"):
            return None
        SPI_GETWORKAREA = 0x0030
        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
        rect = RECT()
        res = ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0)
        if res:
            return rect.left, rect.top, rect.right, rect.bottom
        return None

    def _place(root, w, h, anchor="bottom-center", margin=24):
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        work = _get_work_area()
        bottom = work[3] if work else sh
        top    = work[1] if work else 0
        left   = work[0] if work else 0
        right  = work[2] if work else sw

        if anchor == "bottom-center":
            x = (sw - w) // 2
            y = bottom - h - margin
        elif anchor == "bottom-right":
            x = right - w - margin
            y = bottom - h - margin
        elif anchor == "bottom-left":
            x = left + margin
            y = bottom - h - margin
        elif anchor == "top-center":
            x = (sw - w) // 2
            y = top + margin
        elif anchor == "top-right":
            x = right - w - margin
            y = top + margin
        else:  # top-left
            x = left + margin
            y = top + margin

        x = max(left, min(x, right - w))
        y = max(top,  min(y, bottom - h))
        root.geometry(f"{w}x{h}+{x}+{y}")

    # --- UI setup ---
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)

    w, h = 450, 110
    _place(root, w, h, anchor=anchor, margin=margin)

    frame = tk.Frame(root, bd=1, relief="solid")
    frame.pack(fill="both", expand=True)
    label = tk.Label(frame, text=init_text)
    label.pack(pady=(14, 6))
    bar = ttk.Progressbar(frame, mode="indeterminate")
    bar.pack(fill="x", padx=16, pady=(0, 14))
    bar.start(10)

    root.update_idletasks()
    _apply_win_clickthrough(root)

    destroyed = False
    def safe_destroy():
        nonlocal destroyed
        if not destroyed:
            destroyed = True
            try:
                root.destroy()
            except tk.TclError:
                pass

    def pump():
        # handle commands
        try:
            while True:
                cmd = cmd_q.get_nowait()
                op = cmd.get("op")
                if op == "set_text":
                    label.config(text=cmd.get("text", ""))
                    root.update_idletasks()
                elif op == "finalize":
                    try: bar.stop()
                    except Exception: pass
                    t = cmd.get("text")
                    if t is not None:
                        label.config(text=t)
                        root.update_idletasks()
                    delay = int(cmd.get("delay", 1000))
                    root.after(delay, safe_destroy)
                elif op == "stop":
                    safe_destroy()
                    return
        except queue.Empty:
            pass

        if stop_event.is_set():
            safe_destroy()
            return

        root.after(60, pump)

    root.after(60, pump)
    root.mainloop()


class OverlayLoader:
    """
    Process-based on-screen loader.
    Methods:
      - set_text("…")    : live update message
      - complete("…", delay_ms=1000) : show final text, wait, close
      - close()          : close immediately
    """
    def __init__(self, text="Working…", anchor="bottom-center", margin=24, alpha=230):
        self._stop = mp.Event()
        self._q = mp.Queue()
        self._p = mp.Process(target=_loader_proc,
                             args=(self._stop, self._q, text, anchor, margin, alpha),
                             daemon=True)
        self._closed = False

    def __enter__(self):
        self._p.start()
        return self

    def set_text(self, text: str):
        if not self._closed:
            self._q.put({"op": "set_text", "text": text})

    def complete(self, text="Process completed", delay_ms=1000, join=True):
        """Update text, keep it visible for delay_ms, then close."""
        if self._closed:
            return
        self._q.put({"op": "finalize", "text": text, "delay": delay_ms})
        if join:
            timeout = max(2.0, delay_ms / 1000.0 + 1.0)
            self._p.join(timeout=timeout)
            self._closed = True
            if self._p.is_alive():
                self._p.terminate()

    def close(self):
        if self._closed:
            return
        self._q.put({"op": "stop"})
        self._stop.set()
        self._p.join(timeout=2)
        self._closed = True
        if self._p.is_alive():
            self._p.terminate()

    def __exit__(self, exc_type, exc, tb):
        if not self._closed:
            # if user didn't call complete(), just close immediately
            self.close()


# ---------------- EXAMPLE ----------------
if __name__ == "__main__":
    import time
    # Use like this:
    with OverlayLoader(text="Automating…", anchor="bottom-center") as ui:
        # ... your pyautogui steps ...
        time.sleep(3)
        # when finished, show completion message for 2s, then close:
        ui.complete("Process completed", delay_ms=2000)

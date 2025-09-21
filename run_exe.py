#!/usr/bin/env python3
"""
Run prescription_uploader.exe as a child process, echo its live output,
and wait until it completes.

Adjust the three VARIABLES in the __main__ section as needed:
    EXE_PATH     – full path or name of the uploader executable
    FOLDER_PATH  – folder/file argument you want to upload
    WORKING_DIR  – where the child process should be started (optional)
"""
import os
import subprocess
from pathlib import Path
from typing import List, Tuple

# Set environment variable for local run
os.environ["LOCAL_RUN"] = "1"

PHARMACY_D_ID = "95ONYM7"
PHARMACY_T_ID = "31JWTY0"

def run_uploader(exe_path: str | Path,
                 folder_path: str | Path,
                 working_dir: str | Path | None = None,
                 *,
                 encoding: str = "utf-8",
                 timeout: float | None = None
                 ) -> Tuple[int, List[str]]:
    """
    Launch `exe_path upload --folder folder_path`, stream its combined
    stdout+stderr to the parent’s console, and return (exit_code, output_lines).

    Parameters
    ----------
    exe_path : str | Path
        Executable to run (e.g. 'prescription_uploader.exe').
    folder_path : str | Path
        Path supplied to the --folder option.
    working_dir : str | Path | None
        Directory to use as the child’s CWD, or None to inherit.
    encoding : str
        Text encoding used to decode the process output.
    timeout : float | None
        Seconds to wait before raising `subprocess.TimeoutExpired`.
    """
    cmd = [
        str(exe_path), "upload"
        , "--folder", str(folder_path)
        , "--pharmacy_id", PHARMACY_T_ID
        , "--no-start-over"
    ]
    cmd = [
        str(exe_path), "collect"
        # , "--work-id", "WorkItem_2025-08-14_22-56"
        , "--pharmacy_id", PHARMACY_T_ID
        # , "--inbound-count", "2"
        # , "--inbound", str(r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\inbound")
        # , "--work", str(r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\storage")
    ]

    print(f"\n▶ Running: {' '.join(cmd)}\n")

    proc = subprocess.Popen(
        cmd,
        cwd=working_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,   # merge stderr into stdout
        text=True,
        encoding=encoding,
        bufsize=1                  # line-buffered
    )

    output: List[str] = []
    try:
        # Stream each line live
        for line in proc.stdout:
            print(line, end="")     # echo to console
            output.append(line.rstrip("\n"))
        proc.wait(timeout=timeout)
    finally:
        # Make absolutely sure the pipe is closed
        if proc.stdout:
            proc.stdout.close()

    return proc.returncode, output


if __name__ == "__main__":
    # ──── USER-SUPPLIED SETTINGS ───────────────────────────────────────────
    EXE_PATH = r"agent.exe"
    FOLDER_PATH = (r"C:\Users\kroll.KFP\AppData\Roaming\NedAI\NutramateUIAgent\storage\Scanned_20250515170053"
                   r"\scanned_d4f49.jpg")
    WORKING_DIR = None  # e.g. r"C:\Program Files\NedAI" or leave as None
    # ────────────────────────────────────────────────────────────────────────

    exit_code, log_lines = run_uploader(EXE_PATH, FOLDER_PATH, WORKING_DIR)
    print(f"\n▶ Process finished with exit code {exit_code}")
    print("Last Log Line:", log_lines[-1])
    # You now have every line in `log_lines` if you want to parse or save it:
    # Path("uploader.log").write_text("\n".join(log_lines), encoding="utf-8")

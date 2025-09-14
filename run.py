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
import sys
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
        sys.executable, str(exe_path), "upload"
        , "--folder", str(folder_path)
        , "--pharmacy_id", PHARMACY_T_ID
        # , "--no-start-over"
    ]
    # cmd = [
    #     sys.executable, str(exe_path), "collect"
    #     # , "--work-id", "WorkItem_2025-08-14_22-56"
    #     , "--pharmacy_id", PHARMACY_T_ID
    #     # , "--inbound-count", "2"
    #     # , "--inbound", str(r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\inbound")
    #     # , "--work", str(r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\storage")
    # ]

    print(f"\n▶ Running: {' '.join(cmd)}\n")

    # cp = subprocess.run(
    #     cmd,
    #     cwd=working_dir,
    #     capture_output=True,  # sets stdout/stderr = PIPE for us
    #     text=True,  # decode bytes -> str using *encoding*
    #     encoding=encoding,
    #     timeout=timeout,
    # )
    cp = subprocess.Popen(
        cmd,
        cwd=working_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        shell=False,
    )

    out_bytes, _ = cp.communicate()  # bytes
    # Try UTF-8 first, then fall back to Windows-1252, then finally latin-1
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            out_text = out_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        out_text = out_bytes.decode("utf-8", errors="replace")

    print(out_text)
    lines: List[str] = out_text.splitlines()

    return cp.returncode, lines


if __name__ == "__main__":
    # ──── USER-SUPPLIED SETTINGS ───────────────────────────────────────────
    EXE_PATH = r"local_run.py"

    FOLDER_PATH = r"C:\Users\kroll\AppData\Roaming\NutraMate\storage\WorkItem_2025-08-14_22-56\Ygwwp.pdf.enc"
    FOLDER_PATH = r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\storage\Sept 09\c1.pdf"

    # FOLDER_PATH = r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\Chuts.pdf.enc"
    WORKING_DIR = None  # e.g. r"C:\Program Files\NedAI" or leave as None
    # ────────────────────────────────────────────────────────────────────────

    for loop in range(1):
        exit_code, log_lines = run_uploader(EXE_PATH, FOLDER_PATH, WORKING_DIR)
        last_message = log_lines[-1]
        print(f"\n▶ Process finished with exit code {exit_code}")
        print("Last Log Line:", log_lines[-1])
        print("Loop:", loop+1)

        if exit_code == 1:
            e = str(last_message).split(":")[-1].strip()
            print(f"raise KrollError({e})")
            exit()

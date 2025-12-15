#!/usr/bin/env python3
"""
Run the NutraMate prescription CLI (exe or .py) as a child process,
echo its live output, and return the exit code + captured lines.

- Supports actions: upload | batch | collect (or any future action)
- Handles .exe and .py seamlessly
- Streams output live, collects it for post-run checks
- Requires a TOML config for all actions (via --config)
"""

from __future__ import annotations

import os
import sys
import subprocess
from pathlib import Path
from typing import Iterable, List, Mapping, Optional, Sequence, Tuple, Union

# --------------------------------------------------------------------------- #
# Environment defaults
# --------------------------------------------------------------------------- #

# Helpful for your app’s internal branching, if you need it downstream.
os.environ.setdefault("LOCAL_RUN", "1")

# --------------------------------------------------------------------------- #
# Command building
# --------------------------------------------------------------------------- #

Pathish = Union[str, Path]


def _as_cmd(exe_path: Pathish) -> List[str]:
    """
    Build the base command for launching:
    - If exe_path ends with .py -> use current Python interpreter
    - Else -> call the binary directly
    """
    exe = str(exe_path)
    if exe.lower().endswith(".py"):
        return [sys.executable, exe]
    return [exe]


def _kv(flag: str, value: Optional[str | int | bool]) -> List[str]:
    """
    Normalize flag/value into CLI tokens.
    - Booleans: True -> include flag (for switches), False/None -> skip
    - Strings/ints: add ["--flag", str(value)]
    """
    if value is None:
        return []
    if isinstance(value, bool):
        return [flag] if value else []
    return [flag, str(value)]


def build_cli(
    exe_path: Pathish,
    action: str,
    *,
    config: Pathish,
    start_over: Optional[bool] = None,   # for upload/batch; None means use CLI default
    extra_args: Optional[Sequence[str]] = None,

    # upload
    upload_folder: Optional[Pathish] = None,

    # batch
    batch_folders: Optional[Sequence[Pathish]] = None,

    # collect
    inbound: Optional[Pathish] = None,
    work: Optional[Pathish] = None,
    work_id: Optional[str] = None,
    delete_inbound: Optional[bool] = None,
    inbound_count: Optional[int] = None,
) -> List[str]:
    """
    Build a command targeting the cleaned `local_run.py` (or compiled exe),
    aligned with the new interface (config everywhere, no pharmacy_id, no unsecured).
    """
    if not config:
        raise ValueError("--config TOML path is required")

    cmd: List[str] = _as_cmd(exe_path)
    cmd.append(action)

    if action == "upload":
        if not upload_folder:
            raise ValueError("upload requires upload_folder")
        cmd += ["--folder", str(upload_folder)]
        if start_over is False:
            cmd.append("--no-start-over")
        cmd += ["--config", str(config)]

    elif action == "batch":
        if not batch_folders or len(batch_folders) == 0:
            raise ValueError("batch requires one or more batch_folders")
        cmd += ["--folders", *[str(p) for p in batch_folders]]
        if start_over is False:
            cmd.append("--no-start-over")
        cmd += ["--config", str(config)]

    elif action == "collect":
        cmd += _kv("--inbound", str(inbound) if inbound else None)
        cmd += _kv("--work", str(work) if work else None)
        cmd += _kv("--work-id", work_id)
        cmd += _kv("--inbound-count", inbound_count)
        if delete_inbound:
            cmd.append("--delete-inbound")
        cmd += ["--config", str(config)]

    else:
        # Future actions: pass through any provided extra_args, but still require config.
        cmd += ["--config", str(config)]

    if extra_args:
        cmd += list(extra_args)

    return cmd

# --------------------------------------------------------------------------- #
# Runner (streams + collects)
# --------------------------------------------------------------------------- #


def run_cli(
    cmd: Sequence[str],
    *,
    cwd: Optional[Pathish] = None,
    encoding: str = "utf-8",
    timeout: Optional[float] = None,
    echo: bool = True,
) -> Tuple[int, List[str]]:
    """
    Run the given command, stream combined stdout+stderr, collect lines, return (exit_code, lines).
    """
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding=encoding,
        errors="replace",
        shell=False,
    )

    lines: List[str] = []
    try:
        assert proc.stdout is not None  # for type checkers
        for line in iter(proc.stdout.readline, ""):
            if line == "" and proc.poll() is not None:
                break
            if line:
                if echo:
                    print(line, end="")  # already has newline
                lines.append(line.rstrip("\n"))
        proc.wait(timeout=timeout)
    finally:
        if proc.stdout:
            proc.stdout.close()

    return proc.returncode, lines

# --------------------------------------------------------------------------- #
# Example usage (edit-and-run)
# --------------------------------------------------------------------------- #


if __name__ == "__main__":
    # Target to run: either your compiled exe or your Python CLI.
    # Example 1: compiled binary
    # EXE = r"C:\path\to\nutramate_cli.exe"
    # Example 2: python script (dev mode)
    EXE = r"local_run.py"

    # Choose an action: "upload" | "batch" | "collect"
    ACTION = "upload"

    # Required TOML config for all actions
    CONFIG_PATH = r"automation_engine\configs\pharmacy_config.toml"

    # Working dir (None = inherit current)
    WORKING_DIR = None

    # ---- Action-specific knobs -------------------------------------------- #
    # Upload
    UPLOAD_PATH = r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\storage\Dec 03\DR1.pdf"
    UPLOAD_PATH = r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\storage\dec 12 new\DT24.pdf"
    # UPLOAD_PATH = r"C:\Users\parag\AppData\Roaming\NutraMate\storage\NBLY\Ewktl.pdf"

    # Batch (space-separated folders after --folders)
    BATCH_FOLDERS = [
        # r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\storage\dec 12 mini\DT1.pdf",
        # r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\storage\dec 12 mini\DT2.pdf",
        # r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\storage\dec 12 mini\DT3.pdf",
        # r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\storage\dec 12 mini\DT4.pdf",
        # r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\storage\dec 12 mini\DT5.pdf",
        # r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\storage\dec 12 mini\DT6.pdf",
        # r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\storage\dec 12 mini\DT7.pdf",
        # r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\storage\dec 12 mini\DT8.pdf",
        r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\storage\dec 12 new\DT9.pdf",
        r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\storage\dec 12 new\DT10.pdf",
    ]
    START_OVER = True  # False -> adds --no-start-over

    # Collect
    INBOUND = None  # e.g. r"C:\Users\...\NutraMate\inbound_storage"
    WORK = None     # e.g. r"C:\Users\...\NutraMate\storage"
    WORK_ID = None  # e.g. "WorkItem_2025-08-14_22-56"
    DELETE_INBOUND = False
    INBOUND_COUNT = None  # e.g. 2

    # Build the command based on ACTION
    if ACTION == "upload":
        cmd = build_cli(
            EXE, "upload",
            config=CONFIG_PATH,
            start_over=START_OVER,
            upload_folder=UPLOAD_PATH,
        )
    elif ACTION == "batch":
        cmd = build_cli(
            EXE, "batch",
            config=CONFIG_PATH,
            start_over=START_OVER,
            batch_folders=BATCH_FOLDERS,
        )
    elif ACTION == "collect":
        cmd = build_cli(
            EXE, "collect",
            config=CONFIG_PATH,
            inbound=INBOUND,
            work=WORK,
            work_id=WORK_ID,
            delete_inbound=DELETE_INBOUND,
            inbound_count=INBOUND_COUNT,
        )
    else:
        # Pass-through for future actions (still requires --config)
        cmd = build_cli(EXE, ACTION, config=CONFIG_PATH)

    print("\n▶ Running:", " ".join(cmd), "\n")
    exit_code, log_lines = run_cli(cmd, cwd=WORKING_DIR)

    print(f"\n▶ Process finished with exit code {exit_code}")
    if log_lines:
        print("Last Log Line:", log_lines[-1])

    # Example failure hook
    if exit_code != 0 and log_lines:
        last = log_lines[-1]
        err_msg = last.split(":", 1)[-1].strip() if ":" in last else last
        print(f"(hint) last error-ish line: {err_msg}")
        # raise SystemExit(exit_code)

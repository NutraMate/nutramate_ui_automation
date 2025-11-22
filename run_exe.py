#!/usr/bin/env python3
"""
Run the NutraMate prescription EXE as a child process, echo live output,
and collect all lines. Works with actions: upload | batch | collect.

- EXE-only (no Python script detection)
- Requires --config TOML for every action
- upload:  --folder <path>
- batch:   --folders <path1> <path2> ...
- collect: (--inbound|--work|--work-id|--inbound-count|--delete-inbound) as needed
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import List, Optional, Sequence, Tuple, Union

# Environment knobs
os.environ.setdefault("LOCAL_RUN", "1")

Pathish = Union[str, Path]

def _kv(flag: str, value: Optional[str | int | bool]) -> list[str]:
    """Normalize flag/value into CLI tokens."""
    if value is None:
        return []
    if isinstance(value, bool):
        return [flag] if value else []
    return [flag, str(value)]

def build_exe_cmd(
    exe_path: Pathish,
    action: str,
    *,
    config: Pathish,
    # upload
    upload_folder: Optional[Pathish] = None,
    start_over: Optional[bool] = None,  # False -> add --no-start-over
    # batch
    batch_folders: Optional[Sequence[Pathish]] = None,
    # collect
    inbound: Optional[Pathish] = None,
    work: Optional[Pathish] = None,
    work_id: Optional[str] = None,
    delete_inbound: Optional[bool] = None,
    inbound_count: Optional[int] = None,
    # passthrough
    extra_args: Optional[Sequence[str]] = None,
) -> list[str]:
    exe = str(exe_path)

    if not config:
        raise ValueError("--config TOML path is required")

    cmd: list[str] = [exe, action]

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
        # Future actions: still enforce config passthrough.
        cmd += ["--config", str(config)]
        if extra_args:
            cmd += list(extra_args)

    if extra_args and action in {"upload", "batch", "collect"}:
        cmd += list(extra_args)

    return cmd

def run_uploader(
    cmd: Sequence[str],
    *,
    working_dir: Optional[Pathish] = None,
    encoding: str = "utf-8",
    timeout: Optional[float] = None,
) -> Tuple[int, List[str]]:
    """
    Run the EXE command, stream stdout+stderr live, and return (exit_code, lines).
    """
    print(f"\n▶ Running: {' '.join(cmd)}\n")

    proc = subprocess.Popen(
        cmd,
        cwd=str(working_dir) if working_dir else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding=encoding,
        errors="replace",
        bufsize=1,           # line-buffered
        shell=False,
    )

    output: List[str] = []
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            print(line, end="")      # echo live
            output.append(line.rstrip("\n"))
        proc.wait(timeout=timeout)
    finally:
        if proc.stdout:
            proc.stdout.close()

    return proc.returncode, output


# ───────── Example usage ─────────
if __name__ == "__main__":
    EXE_PATH = r"agent.exe"         # your compiled EXE
    WORKING_DIR = None              # or a folder path
    CONFIG_TOML = r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\agent.toml"

    # ---- Choose one action block ----

    # 1) Upload a single prescription folder
    ACTION = "upload"
    UPLOAD_FOLDER = r"C:\Users\kroll.KFP\AppData\Roaming\NutraMate\storage\oct 12\db1.pdf"
    cmd = build_exe_cmd(
        EXE_PATH, ACTION,
        config=CONFIG_TOML,
        upload_folder=UPLOAD_FOLDER,
        start_over=True,   # False -> adds --no-start-over
    )

    # 2) Batch over multiple folders
    # ACTION = "batch"
    # FOLDERS = [
    #     r"C:\data\prescriptions\p1",
    #     r"C:\data\prescriptions\p2",
    #     r"D:\more\prescriptions\p3",
    # ]
    # cmd = build_exe_cmd(EXE_PATH, ACTION, config=CONFIG_TOML, batch_folders=FOLDERS, start_over=True)

    # 3) Collect inbound
    # ACTION = "collect"
    # cmd = build_exe_cmd(
    #     EXE_PATH, ACTION,
    #     config=CONFIG_TOML,
    #     inbound=None, work=None, work_id=None,
    #     delete_inbound=False, inbound_count=None,
    # )

    exit_code, lines = run_uploader(cmd, working_dir=WORKING_DIR)
    print(f"\n▶ Process finished with exit code {exit_code}")
    if lines:
        print("Last Log Line:", lines[-1])

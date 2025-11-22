#!/usr/bin/env python3
"""
Prescription automation CLI

Usage examples:

  # Upload a single prescription
  python local_run.py upload --folder /path/to/prescription --config C:/nutramate/config.toml

  # Process multiple prescription folders (space-separated)
  python local_run.py batch --folders C:/data/p1 C:/data/p2 D:/more/p3 --config C:/nutramate/config.toml

  # Collect inbound data (defaults to %APPDATA%/NutraMate)
  python local_run.py collect --work-id "Batch 7 - May" --delete-inbound --inbound-count 10 --config C:/nutramate/config.toml
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple, Any, List


# ── Imports (supports both "package" and "flat" layouts) ───────────────────────
try:
    # Package-style imports
    from .automation_engine.kroll_upload_prescription import KrollUploadPrescription
    from .automation_engine.load_inbound_data import CollectInboundData
except (ImportError, ModuleNotFoundError):
    try:
        # Flat or script-relative imports
        from automation_engine.kroll_upload_prescription import KrollUploadPrescription
        from automation_engine.load_inbound_data import CollectInboundData
    except (ImportError, ModuleNotFoundError) as e:
        print(f"[FATAL] Could not import required modules: {e}", file=sys.stderr)
        sys.exit(1)

# ── Configuration & defaults ───────────────────────────────────────────────────

APP_NAME = "NutraMate"


def default_app_dirs() -> Tuple[Path, Path]:
    """
    Returns (inbound_storage, work_storage) defaults under %APPDATA%/NutraMate.
    """
    base_dir = Path(os.environ.get("APPDATA", "")) / APP_NAME
    return base_dir / "inbound_storage", base_dir / "storage"


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)

# ── Data classes for parsed/validated options ─────────────────────────────────


@dataclass(frozen=True)
class UploadOpts:
    folder: Path
    start_over: bool
    config: Path


@dataclass(frozen=True)
class BatchOpts:
    folders: List[Path]
    start_over: bool
    config: Path


@dataclass(frozen=True)
class CollectOpts:
    inbound: Path
    work: Path
    work_id: Optional[str]
    delete_inbound: bool
    inbound_count: Optional[int]
    config: Path

# ── Core actions (business logic wrappers) ─────────────────────────────────────


def action_upload(opts: UploadOpts) -> Any:
    """
    Upload a single prescription folder.
    """
    if not opts.folder.exists():
        raise FileNotFoundError(f"Prescription folder not found: {opts.folder}")
    if not opts.config.exists():
        raise FileNotFoundError(f"Config TOML not found: {opts.config}")

    # Updated: pass config path instead of pharmacy_id
    proc = KrollUploadPrescription(
        prescription_folder=str(opts.folder),
        config_path=str(opts.config),
        start_over=opts.start_over,
    )
    return proc.execute()


def action_batch(opts: BatchOpts) -> dict:
    """
    Process multiple prescription folders (explicit paths).
    """
    if not opts.config.exists():
        raise FileNotFoundError(f"Config TOML not found: {opts.config}")

    processed = 0
    errors = 0
    results: list[tuple[Path, Any]] = []

    for pres_folder in opts.folders:
        if not pres_folder.exists() or not pres_folder.is_dir():
            print(f"[SKIP] Not a directory: {pres_folder}", file=sys.stderr)
            continue

        # Optional gating: proceed if folder looks like a prescription folder.
        # Adjust as needed for your environment.
        gate_ok = True
        sample_pdf = pres_folder / "sample.pdf"
        if sample_pdf.exists():
            gate_ok = True  # keep legacy gating behavior if present
        # else: keep True to accept arbitrary folders now

        if gate_ok:
            try:
                res = action_upload(
                    UploadOpts(folder=pres_folder, start_over=opts.start_over, config=opts.config)
                )
                results.append((pres_folder, res))
                processed += 1
                print(f"[OK] {pres_folder}")
            except Exception as e:
                print(f"[ERR] {pres_folder} -> {e}", file=sys.stderr)
                errors += 1

    summary = {"processed": processed, "errors": errors, "results": results}
    print(f"[SUMMARY] processed={processed} errors={errors}")
    return summary


def action_collect(opts: CollectOpts) -> Any:
    """
    Collect inbound data from inbound -> work directories.
    Ensures directories exist and passes parameters to CollectInboundData.
    """
    # Default directories if user did not supply
    inbound = opts.inbound
    work = opts.work
    ensure_dir(inbound)
    ensure_dir(work)

    if not opts.config.exists():
        raise FileNotFoundError(f"Config TOML not found: {opts.config}")

    # NOTE: As requested, no 'unsecured' flag is accepted from CLI.
    # We do not pass any unsecured option here (defaults to secured).
    collector = CollectInboundData(
        inbound_storage_folder=str(inbound),
        work_storage_folder=str(work),
        work_id=opts.work_id,
        delete_inbound=opts.delete_inbound,
        inbound_count=opts.inbound_count,
        config_path=str(opts.config),
    )
    return collector.execute()

# ── CLI wiring (argparse) ──────────────────────────────────────────────────────


ActionFunc = Callable[[Any], Any]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Prescription automation CLI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )

    sub = parser.add_subparsers(dest="action", metavar="ACTION")

    # upload
    p_upload = sub.add_parser("upload", help="Upload a single prescription folder")
    p_upload.add_argument("-f", "--folder", required=True, type=Path, help="Path to prescription folder")
    p_upload.add_argument("--no-start-over", action="store_true", help="Do not start the workflow over")
    p_upload.add_argument("-c", "--config", required=True, type=Path, help="Path to TOML config")

    # batch
    p_batch = sub.add_parser("batch", help="Process multiple prescription folders")
    p_batch.add_argument(
        "--folders",
        required=True,
        nargs="+",
        type=Path,
        help="One or more prescription folder paths (space-separated)",
    )
    p_batch.add_argument("--no-start-over", action="store_true", help="Do not start workflows over")
    p_batch.add_argument("-c", "--config", required=True, type=Path, help="Path to TOML config")

    # collect
    p_collect = sub.add_parser("collect", help="Collect inbound data into work storage")
    p_collect.add_argument("--inbound", type=Path, help="Inbound storage directory (default: %APPDATA%/NutraMate/inbound_storage)")
    p_collect.add_argument("--work", type=Path, help="Work storage directory (default: %APPDATA%/NutraMate/storage)")
    p_collect.add_argument("--work-id", type=str, default=None, help='Identifier for this run (e.g. "Batch 7 - May")')
    p_collect.add_argument("--delete-inbound", action="store_true", default=False, help="Delete inbound files after processing")
    p_collect.add_argument("--inbound-count", type=int, default=None, metavar="N", help="Number of inbound files to process")
    p_collect.add_argument("-c", "--config", required=True, type=Path, help="Path to TOML config")

    return parser


def parse_opts(args: argparse.Namespace) -> tuple[str, Any]:
    """
    Convert argparse namespace into (action_name, dataclass options).
    """
    if args.action == "upload":
        opts = UploadOpts(
            folder=args.folder,
            start_over=not args.no_start_over,
            config=args.config,
        )
        return "upload", opts

    if args.action == "batch":
        opts = BatchOpts(
            folders=args.folders,
            start_over=not args.no_start_over,
            config=args.config,
        )
        return "batch", opts

    if args.action == "collect":
        # Fall back to defaults if not provided
        default_inbound, default_work = default_app_dirs()
        inbound = args.inbound or default_inbound
        work = args.work or default_work

        opts = CollectOpts(
            inbound=inbound,
            work=work,
            work_id=args.work_id,
            delete_inbound=bool(args.delete_inbound),
            inbound_count=args.inbound_count,
            config=args.config,
        )
        return "collect", opts

    raise ValueError("No action provided")


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.action:
        parser.print_help()
        return 2

    action_name, opts = parse_opts(args)

    # Registry makes adding new actions simple
    registry: Dict[str, ActionFunc] = {
        "upload": action_upload,
        "batch": action_batch,
        "collect": action_collect,
    }

    try:
        result = registry[action_name](opts)
        # Normalize output printing
        if isinstance(result, dict) and "info" in result:
            print(result["info"])
        else:
            print(result)
        return 0
    except KeyboardInterrupt:
        print("\n[ABORTED] Interrupted by user.", file=sys.stderr)
        return 130
    except Exception as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

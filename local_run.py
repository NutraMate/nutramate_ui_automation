#!/usr/bin/env python3
"""
Prescription upload automation script with command-line interface.
"""

import os
import argparse
import sys
from pathlib import Path


# Handle imports with fallback for different import structures
try:
    from .automation_engine.kroll_upload_prescription import KrollUploadPrescription
    from .automation_engine.load_inbound_data import CollectInboundData
except (ImportError, ModuleNotFoundError):
    try:
        from automation_engine.kroll_upload_prescription import KrollUploadPrescription
        from automation_engine.load_inbound_data import CollectInboundData
    except (ImportError, ModuleNotFoundError) as e:
        print(f"Error importing required modules: {e}")
        sys.exit(1)


def upload_prescription(prescription_folder, start_over=True):
    """
    Upload prescription from the specified folder.

    Args:
        prescription_folder (str): Path to the prescription folder
        start_over (bool): Whether to start over the process

    Returns:
        Result from the upload process
    """
    if not os.path.exists(prescription_folder):
        raise FileNotFoundError(f"Prescription folder not found: {prescription_folder}")

    process_instance = KrollUploadPrescription(prescription_folder, start_over)
    return process_instance.execute()


def collect_inbound_data(inbound_storage=None, work_storage=None, unsecured=False):
    """
    Collect inbound data from storage locations.

    Args:
        inbound_storage (str): Path to inbound storage directory
        work_storage (str): Path to work storage directory
        unsecured (bool):

    Returns:
        Result from the data collection process
    """
    if not inbound_storage or not work_storage:
        base_dir = Path(__file__).parent.parent.absolute()
        inbound_storage = inbound_storage or base_dir / "inbound_storage"
        work_storage = work_storage or base_dir / "storage"

    inbound_storage = Path(inbound_storage)
    work_storage = Path(work_storage)

    if not inbound_storage.exists():
        inbound_storage.mkdir(parents=True, exist_ok=True)
        print(f"Created inbound storage directory: {inbound_storage}")
        # raise FileNotFoundError(f"Inbound storage directory not found: {inbound_storage}")

    if not work_storage.exists():
        work_storage.mkdir(parents=True, exist_ok=True)
        print(f"Created work storage directory: {work_storage}")

    inbound = CollectInboundData(str(inbound_storage), str(work_storage), unsecured)
    return inbound.execute()


def process_prescription_batch(base_folder, start_over=True):
    """
    Process multiple prescriptions in a batch from a base folder.

    Args:
        base_folder (str): Base folder containing prescription subfolders
        start_over (bool): Whether to start over the process
    """
    base_path = Path(base_folder)
    if not base_path.exists():
        raise FileNotFoundError(f"Base folder not found: {base_folder}")

    processed = 0
    errors = 0

    for pres_folder in base_path.iterdir():
        if pres_folder.is_dir():
            sample_pdf = pres_folder / "sample.pdf"
            if sample_pdf.exists():
                try:
                    print(f"Processing: {pres_folder}")
                    result = upload_prescription(str(pres_folder), start_over)
                    print(f"Result: {result}")
                    processed += 1
                except Exception as e:
                    print(f"Error processing {pres_folder}: {e}")
                    errors += 1

    print(f"Batch processing complete. Processed: {processed}, Errors: {errors}")


def main():
    """Main function with argument parsing."""
    parser = argparse.ArgumentParser(
        description="Prescription upload automation script",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Upload single prescription
  python local_run.py upload --folder /path/to/prescription/folder

  # Process batch of prescriptions
  python local_run.py batch --folder /path/to/base/folder

  # Collect inbound data
  python local_run.py collect

  # Collect inbound data with custom paths
  python local_run.py collect --inbound /path/to/inbound --work /path/to/work
        """
    )

    subparsers = parser.add_subparsers(dest='action', help='Available actions')

    # Upload prescription command
    upload_parser = subparsers.add_parser('upload', help='Upload a single prescription')
    upload_parser.add_argument(
        '--folder', '-f',
        required=True,
        help='Path to prescription folder'
    )
    upload_parser.add_argument(
        '--no-start-over',
        action='store_true',
        help='Do not start over the process'
    )

    # Batch processing command
    batch_parser = subparsers.add_parser('batch', help='Process multiple prescriptions')
    batch_parser.add_argument(
        '--folder', '-f',
        required=True,
        help='Base folder containing prescription subfolders'
    )
    batch_parser.add_argument(
        '--no-start-over',
        action='store_true',
        help='Do not start over the process'
    )

    # Collect inbound data command
    collect_parser = subparsers.add_parser('collect', help='Collect inbound data')
    collect_parser.add_argument(
        '--inbound',
        help='Path to inbound storage directory'
    )
    collect_parser.add_argument(
        '--work',
        help='Path to work storage directory'
    )
    collect_parser.add_argument(
        '--no-secure',
        action='store_true',
        dest='unsecured',
        help='Use unsecured processing (default is secured)'
    )

    args = parser.parse_args()

    if not args.action:
        parser.print_help()
        return

    try:
        if args.action == 'upload':
            start_over = not args.no_start_over
            result = upload_prescription(args.folder, start_over)
            print(f"Upload result: {result}")

        elif args.action == 'batch':
            start_over = not args.no_start_over
            process_prescription_batch(args.folder, start_over)

        elif args.action == 'collect':
            unsecured = args.unsecured
            result = collect_inbound_data(args.inbound, args.work, unsecured)
            print(f"Collection result: {result}")

    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    """
    nuitka --standalone --onefile --output-filename=prescription_uploader --assume-yes-for-downloads 
    --show-progress --show-memory --include-data-dir=automation_engine=automation_engine 
    --nofollow-import-to=fitz --nofollow-import-to=pymupdf --follow-imports 
    --windows-console-mode=force local_run.py
    """
    print("Running Local Run")
    main()

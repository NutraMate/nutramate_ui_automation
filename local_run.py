#!/usr/bin/env python3
"""
Prescription upload automation script with command-line interface.
"""

import os
import tabulate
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


def upload_prescription(prescription_folder, pharmacy_id, start_over=True):
    """
    Upload prescription from the specified folder.

    Args:
        prescription_folder (str): Path to the prescription folder
        pharmacy_id (str): Pharmacy ID
        start_over (bool): Whether to start over the process

    Returns:
        Result from the upload process
    """
    if not os.path.exists(prescription_folder):
        raise FileNotFoundError(f"Prescription folder not found: {prescription_folder}")

    process_instance = KrollUploadPrescription(prescription_folder, pharmacy_id, start_over)
    return process_instance.execute()


def collect_inbound_data(
    inbound_storage=None,
    work_storage=None,
    work_id=None,
    unsecured=False,
    delete_inbound=False,
    inbound_count=None,
    pharmacy_id="23JNKH2"
):
    """
    Collect inbound data from storage locations.

    Args:
        inbound_storage (str, optional): Path to inbound storage directory.
            Defaults to APPDATA/NutraMate/inbound_storage if not provided.
        work_storage (str, optional): Path to work storage directory.
            Defaults to APPDATA/NutraMate/storage if not provided.
        work_id (str, optional): Work Item Name
        unsecured (bool, optional): If True, use unsecured processing.
            Default is False (secured).
        delete_inbound (bool, optional): If True, delete inbound files after processing.
            Default is False.
        inbound_count (int, optional): Number of inbound files to process (positive integer).
            Default is None (process all).
        pharmacy_id (str): Pharmacy ID

    Returns:
        Any: Result from the data collection process.
    """
    # Set default paths if not provided
    if not inbound_storage or not work_storage:
        base_dir = os.path.join(os.environ.get('APPDATA'), "NutraMate")
        inbound_storage = inbound_storage or os.path.join(base_dir, "inbound_storage")
        work_storage = work_storage or os.path.join(base_dir, "storage")

    inbound_storage = Path(inbound_storage)
    work_storage = Path(work_storage)

    # Ensure directories exist
    if not inbound_storage.exists():
        inbound_storage.mkdir(parents=True, exist_ok=True)
        print(f"Created inbound storage directory: {inbound_storage}")

    if not work_storage.exists():
        work_storage.mkdir(parents=True, exist_ok=True)
        print(f"Created work storage directory: {work_storage}")

    # Pass new params to your collection logic
    inbound = CollectInboundData(
        str(inbound_storage),
        str(work_storage),
        work_id,
        unsecured=unsecured,
        delete_inbound=delete_inbound,
        inbound_count=inbound_count,
        pharmacy_id=pharmacy_id
    )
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
    python local_run.py upload --folder /path/to/prescription/folder --pharmacy_id <PHARMACY_ID>

    # Process batch of prescriptions
    python local_run.py batch --folder /path/to/base/folder

    # Collect inbound data
    python local_run.py collect
    
    # Collect inbound data with custom paths
    python local_run.py collect --inbound /path/to/inbound --work /path/to/work
    
    # Collect inbound data and delete inbound files after processing
    python local_run.py collect --delete-inbound
    
    # Collect inbound data with limit on number of files
    python local_run.py collect --inbound-count 5
    
    # Provide a work/run identifier (with spaces)
    python local_run.py collect --work-id "WorkItemID"
    
    # Example with all options
    python local_run.py collect --inbound /path/to/inbound --work /path/to/work --delete-inbound --inbound-count 10 --no-secure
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
    upload_parser.add_argument(
        '--pharmacy_id', '-p',
        required=False,
        help='Pharmacy ID for associating the prescription'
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
        '--work-id',
        dest='work_id',
        type=str,
        default=None,
        help='Identifier for this run (quote to include spaces, e.g. "Batch 7 - May")'
    )
    collect_parser.add_argument(
        '--no-secure',
        action='store_true',
        dest='unsecured',
        help='Use unsecured processing (default is secured)'
    )
    collect_parser.add_argument(
        '--delete-inbound',
        action='store_true',
        default=False,
        help='Delete inbound files after processing (default: False)'
    )
    collect_parser.add_argument(
        '--inbound-count',
        type=int,
        default=None,
        choices=range(1, 10 ** 9),
        metavar='N',
        help='Number of inbound files to process (positive integer, default: all)'
    )
    collect_parser.add_argument(
        '--pharmacy_id', '-p',
        required=False,
        help='Pharmacy ID for associating the prescription'
    )

    args = parser.parse_args()

    if not args.action:
        parser.print_help()
        return

    try:
        if args.action == 'upload':
            start_over = not args.no_start_over
            result = upload_prescription(args.folder, args.pharmacy_id, start_over)
            print(f"Upload result: {result}")

        elif args.action == 'batch':
            start_over = not args.no_start_over
            process_prescription_batch(args.folder, start_over)

        elif args.action == 'collect':
            work_id = args.work_id
            unsecured = args.unsecured
            delete_inbound = args.delete_inbound
            inbound_count = args.inbound_count
            print(f"Work ID: {work_id}")
            print(f"Unsecured: {unsecured}")
            print(f"Delete inbound: {delete_inbound}")
            print(f"Inbound count: {inbound_count}")
            print(f"Pharmacy ID: {args.pharmacy_id}")
            result = collect_inbound_data(
                args.inbound, args.work, work_id, unsecured, delete_inbound, inbound_count, args.pharmacy_id
            )
            print(f"{result['info']}")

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

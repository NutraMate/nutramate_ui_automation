#!/usr/bin/env python3
"""
Create work items from collected prescription PDFs, run extraction,
and encrypt generated artifacts using the batch encryption API.
"""

from __future__ import annotations

import os
import io
import time
import json
import shutil
import base64
import logging
import traceback
import tempfile
from contextlib import ExitStack
from typing import Dict, List, Tuple

import requests
import fitz  # PyMuPDF
from PIL import Image
from furl import furl

# Local encryption helper (built from encrypt_files.py semantics)
from code_work_crypto import (
    ENCRYPT_URL,
    batch_encrypt_to_map,
    save_base64_blob,
)

# ─── Logging ───────────────────────────────────────────────────────────────────

def setup_logger(debug: bool = False, log_file: str = "logs/create_work_items.log"):
    os.makedirs(os.path.dirname(log_file), exist_ok=True)

    log_format = "%(asctime)s [%(levelname)s] %(filename)s:%(lineno)d - %(message)s"
    date_format = "%Y-%m-%d %H:%M:%S"

    logger = logging.getLogger()
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    logger.handlers = []

    ch = logging.StreamHandler()
    ch.setFormatter(logging.Formatter(log_format, date_format))
    ch.setLevel(logging.DEBUG if debug else logging.INFO)
    logger.addHandler(ch)

    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setFormatter(logging.Formatter(log_format, date_format))
    fh.setLevel(logging.DEBUG)
    logger.addHandler(fh)


setup_logger(debug=True)
logger = logging.getLogger(__name__)

# ─── External Services ─────────────────────────────────────────────────────────

# Rx extractor is hosted on a GPU node
AWS_GPU = furl("http://44.211.30.114")
RXS_EXTRACTOR_URL = AWS_GPU.copy().add(path="rxs_extractor/upload-prescription").url
PHARMACY_D_ID = "95ONYM7"
PHARMACY_T_ID = "31JWTY0"

# Encryption service URL is imported from code_work_crypto (uses AWS host from encrypt_files.py)
logger.info(f"Encryption API: {ENCRYPT_URL}")


# ─── Core ──────────────────────────────────────────────────────────────────────

class CreateWorkItems:
    """Pipeline:
    - Iterate PDFs in the inbound folder
    - For each page: extract first embedded image (if any) and save PNG
    - Call Rx extractor
    - If medicines detected: create a work item folder and encrypt artifacts:
        * page image → <page>.png.enc
        * extracted 'PDF' (if included as base64) → sample.pdf.enc
        * extraction.json → extraction.json.enc (+ duplicate as prescription.json.enc)
    """

    def __init__(self, pres_collection_folder: str, work_storage_folder: str):
        self.pres_collection_folder = pres_collection_folder
        self.work_storage_folder = work_storage_folder
        os.makedirs(self.work_storage_folder, exist_ok=True)

        logger.info("Inbound Storage: %s", self.pres_collection_folder)
        logger.info("Work Storage: %s", self.work_storage_folder)

    # ── Public ────────────────────────────────────────────────────────────────

    def execute(self) -> bool:
        try:
            t0 = time.time()
            logger.info("***** Starting CreateWorkItems *****")

            pdf_files = [
                f
                for f in os.listdir(self.pres_collection_folder)
                if f.lower().endswith(".pdf")
            ]
            if not pdf_files:
                logger.warning("No PDF files found in %s", self.pres_collection_folder)

            images_dir = os.path.join(self.pres_collection_folder, "images")
            os.makedirs(images_dir, exist_ok=True)

            total_items_created = 0

            for pdf_name in pdf_files:
                pdf_path = os.path.join(self.pres_collection_folder, pdf_name)
                collection_name = os.path.splitext(pdf_name)[0]

                work_id = f"WorkItem_{collection_name}"
                work_id_path = os.path.join(self.work_storage_folder, work_id)
                os.makedirs(work_id_path, exist_ok=True)

                with fitz.open(pdf_path) as doc:
                    for page_ix, page in enumerate(doc, start=1):
                        # Find first image block on the page
                        image_bytes = self._first_image_bytes(page)
                        if not image_bytes:
                            logger.debug("[%s] Page #%d has no image block.", pdf_name, page_ix)
                            continue

                        # Save page image to a temporary PNG under inbound/images
                        page_png_name = f"page_{page_ix}.png"
                        page_png_path = os.path.join(images_dir, page_png_name)
                        Image.open(io.BytesIO(image_bytes)).save(page_png_path, format="PNG")

                        # Extraction call
                        extracted_data = self._extract_document_data(page_png_path)
                        medicines = extracted_data.get("Medicine-Details", [])

                        if medicines:
                            item_folder = os.path.join(work_id_path, f"{page_png_name}.enc")
                            os.makedirs(item_folder, exist_ok=True)

                            # Prepare temp artifacts and then batch encrypt them
                            with ExitStack() as stack:
                                # Map logical names to file paths
                                logical_to_path: Dict[str, str] = {}

                                # 1) The page PNG itself → <page>.png.enc
                                logical_to_path[page_png_name] = page_png_path

                                # 2) If extractor returns an embedded PDF B64 under 'PDF'
                                pdf_b64 = (extracted_data.pop("PDF", "") or "").strip()
                                if pdf_b64:
                                    tmp_pdf_fd, tmp_pdf_path = tempfile.mkstemp(suffix=".pdf")
                                    stack.callback(os.unlink, tmp_pdf_path)
                                    with os.fdopen(tmp_pdf_fd, "wb") as tmp_pdf_f:
                                        tmp_pdf_f.write(base64.b64decode(pdf_b64))
                                    logical_to_path["sample.pdf"] = tmp_pdf_path

                                # 3) The extraction JSON (without the embedded 'PDF' key)
                                tmp_json_fd, tmp_json_path = tempfile.mkstemp(suffix=".json")
                                stack.callback(os.unlink, tmp_json_path)
                                with os.fdopen(tmp_json_fd, "w", encoding="utf-8") as jf:
                                    json.dump(extracted_data, jf, ensure_ascii=False, indent=2)
                                logical_to_path["extraction.json"] = tmp_json_path

                                # Batch encrypt using the AWS API
                                encrypted_map = batch_encrypt_to_map(logical_to_path)

                                # Write encrypted blobs to expected filenames
                                # a) page image → "<page>.png.enc"
                                page_enc_out = os.path.join(item_folder, f"{page_png_name}.enc")
                                save_base64_blob(encrypted_map.get(page_png_name) or encrypted_map.get(os.path.basename(page_png_path)), page_enc_out)

                                print(logical_to_path)
                                print(encrypted_map.keys())
                                # b) embedded PDF → "sample.pdf.enc" (if present)
                                if "sample.pdf" in logical_to_path:
                                    pdf_enc_out = os.path.join(item_folder, "sample.pdf.enc")
                                    save_base64_blob(encrypted_map["sample.pdf"], pdf_enc_out)

                                # c) extraction.json → "extraction.json.enc" and "prescription.json.enc"
                                extraction_enc_out = os.path.join(item_folder, "extraction.json.enc")
                                save_base64_blob(encrypted_map["extraction.json"], extraction_enc_out)

                                prescription_enc_out = os.path.join(item_folder, "prescription.json.enc")
                                shutil.copyfile(extraction_enc_out, prescription_enc_out)

                            total_items_created += 1
                            logger.info("[%s] Page #%d => work item created.", pdf_name, page_ix)
                        else:
                            logger.info("[%s] Page #%d is not a valid prescription.", pdf_name, page_ix)

                        # Clean saved PNG (source remains in encrypted form)
                        try:
                            os.remove(page_png_path)
                        except OSError:
                            pass

                # Summary per collection
                try:
                    count_in_collection = len(os.listdir(work_id_path))
                except FileNotFoundError:
                    count_in_collection = 0
                logger.info("Total items in %s: %d", work_id, count_in_collection)

            logger.info("Process completed in %.3fs. Items created: %d", time.time() - t0, total_items_created)
            return True

        except Exception as e:
            tb = traceback.format_exc()
            logger.error(
                "Unhandled error in CreateWorkItems.execute: %s\n%s",
                str(e),
                tb,
            )
            return False

    # ── Helpers ────────────────────────────────────────────────────────────────

    @staticmethod
    def _first_image_bytes(page) -> bytes | None:
        page_dict = page.get_text("dict")
        for block in page_dict.get("blocks", []):
            if block.get("type") == 1 and block.get("image"):
                return block["image"]
        return None

    @staticmethod
    def _extract_document_data(file_path: str) -> dict:
        with open(file_path, 'rb') as file:
            response = requests.post(
                RXS_EXTRACTOR_URL,
                files={"prescription_file": file},
                data={"pharmacy_id": PHARMACY_T_ID}
            )

        return response.json() if response.status_code == 201 else {}

    @staticmethod
    def check_extractor() -> bool:
        try:
            resp = requests.get(RXS_EXTRACTOR_URL, timeout=10)
            return resp.status_code == 200
        except requests.RequestException:
            return False


if __name__ == "__main__":
    pr_folder = os.path.join(os.getcwd(), "stress-test")
    if not os.path.exists(pr_folder):
        print(f"Folder not found: {pr_folder}")

    base_dir = os.path.join(os.environ.get('APPDATA'), "NutraMate")
    work_storage = os.path.join(base_dir, "storage")

    result = CreateWorkItems(pr_folder, work_storage).execute()
    print("Result:", result)

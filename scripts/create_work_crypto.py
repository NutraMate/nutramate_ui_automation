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
from typing import Dict, Optional

import fitz  # PyMuPDF
from PIL import Image

# Local encryption helper (built from encrypt_files.py semantics)
from code_work_crypto import (
    ENCRYPT_URL,
    batch_encrypt_to_map,
    save_base64_blob,
)

try:
    from .microservices import prescription_extraction
except (ImportError, ModuleNotFoundError):
    from microservices import prescription_extraction


# ─── Logging ───────────────────────────────────────────────────────────────────
def setup_logger(debug: bool = False, log_file: str = "logs/create_work_items.log") -> None:
    os.makedirs(os.path.dirname(log_file), exist_ok=True)
    log_format = "%(asctime)s [%(levelname)s] %(filename)s:%(lineno)d - %(message)s"
    date_format = "%Y-%m-%d %H:%M:%S"

    root = logging.getLogger()
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    root.handlers.clear()

    ch = logging.StreamHandler()
    ch.setFormatter(logging.Formatter(log_format, date_format))
    ch.setLevel(logging.DEBUG if debug else logging.INFO)
    root.addHandler(ch)

    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setFormatter(logging.Formatter(log_format, date_format))
    fh.setLevel(logging.DEBUG)
    root.addHandler(fh)


setup_logger(debug=True)
logger = logging.getLogger(__name__)

# ─── External Config ───────────────────────────────────────────────────────────
PHARMACY_D_ID = "95ONYM7"
logger.info("Encryption API: %s", ENCRYPT_URL)


# ─── Core ──────────────────────────────────────────────────────────────────────
class CreateWorkItems:
    """
    Pipeline:
    - Iterate PDFs in the inbound folder
    - For each page: extract first embedded image (if any) and save PNG
    - Call Rx extractor
    - If medicines detected: create a work item folder and encrypt artifacts:
        * page image → <page>.png.enc
        * extracted 'PDF' (if included as base64) → sample.pdf.enc
        * extraction.json → extraction.json.enc (+ duplicate as prescription.json.enc)
    """

    def __init__(self, pres_collection_folder: str, work_storage_folder: str) -> None:
        self.pres_collection_folder = pres_collection_folder
        self.work_storage_folder = work_storage_folder
        os.makedirs(self.work_storage_folder, exist_ok=True)

        logger.info("Inbound Storage: %s", self.pres_collection_folder)
        logger.info("Work Storage: %s", self.work_storage_folder)

    def execute(self) -> bool:
        try:
            t0 = time.time()
            session = prescription_extraction.build_session()
            logger.info("***** Starting CreateWorkItems *****")

            pdf_files = [
                f for f in os.listdir(self.pres_collection_folder)
                if f.lower().endswith(".pdf")
            ]
            if not pdf_files:
                logger.warning("No PDF files found in %s", self.pres_collection_folder)

            images_dir = os.path.join(self.pres_collection_folder, "images")
            os.makedirs(images_dir, exist_ok=True)

            total_items_created = 0

            for pdf_name in pdf_files:
                pdf_path = os.path.join(self.pres_collection_folder, pdf_name)
                collection_name, _ = os.path.splitext(pdf_name)

                work_id = f"WorkItem_{collection_name}"
                work_id_path = os.path.join(self.work_storage_folder, work_id)
                os.makedirs(work_id_path, exist_ok=True)

                with fitz.open(pdf_path) as doc:
                    for page_ix, page in enumerate(doc, start=1):
                        image_bytes = self._first_image_bytes(page)
                        if not image_bytes:
                            logger.debug("[%s] Page #%d has no image block.", pdf_name, page_ix)
                            continue

                        page_png_name = f"page_{page_ix}.png"
                        page_png_path = os.path.join(images_dir, page_png_name)
                        # Ensure PIL handle is closed
                        with Image.open(io.BytesIO(image_bytes)) as im:
                            im.save(page_png_path, format="PNG")

                        # Extraction
                        response = prescription_extraction.extract_prescription(
                            session, PHARMACY_D_ID, page_png_path
                        )
                        extracted_data = response.get("extracted", {}) or {}
                        medicines = extracted_data.get("Medicine-Details", []) or []

                        if medicines:
                            item_folder = os.path.join(work_id_path, f"{page_png_name}.enc")
                            os.makedirs(item_folder, exist_ok=True)

                            with ExitStack() as stack:
                                logical_to_path: Dict[str, str] = {}

                                # 1) Page PNG
                                logical_to_path[page_png_name] = page_png_path

                                # 2) Optional embedded PDF
                                pdf_b64 = (extracted_data.pop("PDF", "") or "").strip()
                                if pdf_b64:
                                    tmp_pdf_fd, tmp_pdf_path = tempfile.mkstemp(suffix=".pdf")
                                    stack.callback(os.unlink, tmp_pdf_path)
                                    with os.fdopen(tmp_pdf_fd, "wb") as tmp_pdf_f:
                                        tmp_pdf_f.write(base64.b64decode(pdf_b64))
                                    logical_to_path["sample.pdf"] = tmp_pdf_path

                                # 3) Extraction JSON (without 'PDF')
                                tmp_json_fd, tmp_json_path = tempfile.mkstemp(suffix=".json")
                                stack.callback(os.unlink, tmp_json_path)
                                with os.fdopen(tmp_json_fd, "w", encoding="utf-8") as jf:
                                    json.dump(extracted_data, jf, ensure_ascii=False, indent=2)
                                logical_to_path["extraction.json"] = tmp_json_path

                                # Encrypt
                                encrypted_map = batch_encrypt_to_map(logical_to_path)

                                # a) page image → "<page>.png.enc"
                                page_enc_out = os.path.join(item_folder, f"{page_png_name}.enc")
                                save_base64_blob(
                                    encrypted_map.get(page_png_name)
                                    or encrypted_map.get(os.path.basename(page_png_path)),
                                    page_enc_out,
                                )

                                # b) embedded PDF → "sample.pdf.enc" (if present)
                                if "sample.pdf" in logical_to_path and "sample.pdf" in encrypted_map:
                                    pdf_enc_out = os.path.join(item_folder, "sample.pdf.enc")
                                    save_base64_blob(encrypted_map["sample.pdf"], pdf_enc_out)

                                # c) extraction.json → "extraction.json.enc" and duplicate
                                extraction_enc_out = os.path.join(item_folder, "extraction.json.enc")
                                save_base64_blob(encrypted_map["extraction.json"], extraction_enc_out)

                                prescription_enc_out = os.path.join(item_folder, "prescription.json.enc")
                                shutil.copyfile(extraction_enc_out, prescription_enc_out)

                            total_items_created += 1
                            logger.info("[%s] Page #%d => work item created.", pdf_name, page_ix)
                        else:
                            logger.info("[%s] Page #%d is not a valid prescription.", pdf_name, page_ix)

                        # Remove the plaintext PNG after use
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

            logger.info(
                "Process completed in %.3fs. Items created: %d",
                time.time() - t0,
                total_items_created,
            )
            return True

        except Exception as e:
            logger.error("Unhandled error in CreateWorkItems.execute: %s\n%s", e, traceback.format_exc())
            return False

    # ── Helpers ────────────────────────────────────────────────────────────────
    @staticmethod
    def _first_image_bytes(page) -> Optional[bytes]:
        """Return the first inline image bytes on a page, if any."""
        page_dict = page.get_text("dict")
        for block in page_dict.get("blocks", []):
            if block.get("type") == 1 and block.get("image"):
                return block["image"]
        return None


if __name__ == "__main__":
    pr_folder = os.path.join(os.getcwd(), "stress-test")
    if not os.path.exists(pr_folder):
        print(f"Folder not found: {pr_folder}")

    base_dir = os.environ.get("APPDATA") or os.getcwd()
    work_storage = os.path.join(base_dir, "NutraMate", "storage")
    os.makedirs(work_storage, exist_ok=True)

    result = CreateWorkItems(pr_folder, work_storage).execute()
    print("Result:", result)

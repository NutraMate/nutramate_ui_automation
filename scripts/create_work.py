"""Create work items."""

# ruff: noqa: PGH004
# ruff: noqa

import os
import io
import time
import json
import shutil
import base64
import string
import random
import logging
import pymupdf
import requests
import traceback


from furl import furl
from PIL import Image


def setup_logger(debug: bool = False, log_file: str = "logs/create_work_items.log"):
    os.makedirs(os.path.dirname(log_file), exist_ok=True)

    # Define log format
    log_format = "%(asctime)s [%(levelname)s] %(filename)s:%(lineno)d - %(message)s"
    date_format = "%Y-%m-%d %H:%M:%S"

    # Create root logger
    logger = logging.getLogger()
    logger.setLevel(logging.DEBUG if debug else logging.INFO)

    # Clear existing handlers (avoid duplicate logs if re-run)
    logger.handlers = []

    # Console handler
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(logging.Formatter(log_format, date_format))
    console_handler.setLevel(logging.DEBUG if debug else logging.INFO)
    logger.addHandler(console_handler)

    # File handler
    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(logging.Formatter(log_format, date_format))
    file_handler.setLevel(logging.DEBUG)
    logger.addHandler(file_handler)


setup_logger(debug=True)
logger = logging.getLogger(__name__)
AWS_GPU = furl("http://34.239.174.192")

RXS_EXTRACTOR_URL = f"{AWS_GPU}/rxs_extractor/upload-prescription"
ENCRYPT_ENDPOINT = f"{AWS_GPU}/crypto/encrypt/"


def _encrypt_temp_and_save(
    tmp_path: str, final_path: str, filename: str, mime: str
) -> None:
    """Stream-encrypt *tmp_path* → *final_path* via the REST endpoint."""
    with (
        open(tmp_path, "rb") as plain_file,
        requests.post(
            ENCRYPT_ENDPOINT,
            files={"file": (filename, plain_file, mime)},
            stream=True,
            timeout=60,
        ) as resp,
    ):
        resp.raise_for_status()
        with open(final_path, "wb") as cipher_out:
            for chunk in resp.iter_content(chunk_size=8192):
                cipher_out.write(chunk)


class CreateWorkItems:
    def __init__(self, pres_collection_folder: str, work_storage_folder: str):
        os.makedirs(work_storage_folder, exist_ok=True)

        logger.info(f"Inbound Storage: {pres_collection_folder}")
        logger.info(f"Work Storage: {work_storage_folder}")

        self.pres_collection_folder = pres_collection_folder
        self.work_storage_folder = work_storage_folder

    def execute(self):
        try:
            process_start_time = time.time()
            logger.info("***** Starting Extracting Data *****")
            # open kroll software - should be accessible as alt+tab

            pres_collection_files = os.listdir(self.pres_collection_folder)
            for pres_collection in pres_collection_files:
                if ".pdf" not in pres_collection:
                    continue

                pres_collection_path = os.path.join(
                    self.pres_collection_folder, pres_collection
                )
                pres_images = os.path.join(self.pres_collection_folder, "images")
                os.makedirs(pres_images, exist_ok=True)

                collection_name = pres_collection.split(".")[0]
                work_id = f"WorkItem_{collection_name}"
                work_id_path = os.path.join(self.work_storage_folder, work_id)
                os.makedirs(work_id_path, exist_ok=True)

                doc = pymupdf.open(pres_collection_path)
                image_bytes = None
                for p_ix, page in enumerate(doc):
                    page_dict = page.get_text("dict")

                    if "blocks" not in page_dict.keys():
                        continue

                    for block in page_dict["blocks"]:
                        if block["type"] == 1:
                            image_bytes = block["image"]
                            break

                    if image_bytes:
                        image = Image.open(io.BytesIO(image_bytes))
                        document_path = os.path.join(
                            pres_images, f"page_{p_ix + 1}.png"
                        )
                        image.save(document_path, format="PNG")

                        extracted_data = self._extract_document_data(document_path)
                        medicines = extracted_data.get("Medicine-Details", [])

                        if len(medicines):
                            document_full_name = os.path.split(document_path)[-1]
                            document_folder = os.path.join(
                                work_id_path, document_full_name
                            )
                            os.makedirs(document_folder, exist_ok=True)

                            sample_path = os.path.join(
                                document_folder, document_full_name
                            )
                            extracted_path = os.path.join(
                                document_folder, "extraction.json"
                            )
                            prescription_path = os.path.join(
                                document_folder, "prescription.json"
                            )
                            pdf_path = os.path.join(document_folder, "sample.pdf")

                            # move original sample
                            shutil.copy(document_path, sample_path)

                            # save pdf version of sample from extraction
                            if "PDF" in extracted_data.keys():
                                pdf_base64 = extracted_data.get("PDF", "").strip()
                                if len(pdf_base64):
                                    pdf_data = base64.b64decode(pdf_base64)

                                    with open(pdf_path, "wb") as pdf_file:
                                        pdf_file.write(pdf_data)

                                extracted_data.pop("PDF", None)

                            # save extracted data in json format
                            with open(extracted_path, "w") as fd:
                                json.dump(extracted_data, fd, indent=4)

                            # save extracted data in json format as prescription data
                            with open(prescription_path, "w") as fd:
                                json.dump(extracted_data, fd, indent=4)

                            logger.info(
                                f"[{pres_collection}] Page #{p_ix + 1} moved to work item."
                            )
                        else:
                            logger.info(
                                f"[{pres_collection}] Page #{p_ix + 1} is not a valid prescription."
                            )

                        os.remove(document_path)

                logger.info(
                    f"Total Prescription in {work_id}: {len(os.listdir(work_id_path))}"
                )
            process_end_time = time.time() - process_start_time
            logger.info(f"Process completed in {process_end_time} seconds.")

            return True
        except Exception as e:
            tb = traceback.format_exc()
            class_name = self.__class__.__name__
            func_name = traceback.extract_tb(e.__traceback__)[-1][2]
            error_details = {
                "error": str(e),
                "class": class_name,
                "function": func_name,
                "traceback": tb,
            }

            logger.error(error_details)
            return False

    @staticmethod
    def _generate_random_name(length=5):
        # Generate a random name with a capital first letter
        letters = string.ascii_lowercase
        name = random.choice(string.ascii_uppercase)  # First letter uppercase
        name += "".join(random.choice(letters) for _ in range(length - 1))
        return name

    @staticmethod
    def _check_server_status():
        response = requests.get(RXS_EXTRACTOR_URL)
        if response.status_code == 200:
            return True
        else:
            return False

    @staticmethod
    def _extract_document_data(file_path):
        with open(file_path, "rb") as file:
            response = requests.post(
                RXS_EXTRACTOR_URL,
                files={"prescription_file": file},
            )

        return response.json() if response.status_code == 201 else {}


if __name__ == "__main__":
    parent_dir = os.path.dirname(os.getcwd())
    pr_folder = os.path.join(parent_dir, "stress-test")
    if not os.path.exists(pr_folder):
        print(f"Folder: {pr_folder}, not available")

    stg = os.path.join(parent_dir, "storage")
    cit = CreateWorkItems(pr_folder, stg).execute()

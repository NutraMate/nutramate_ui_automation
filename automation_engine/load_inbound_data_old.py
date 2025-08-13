import os
import re
import sys
import time
import json
import shutil
import base64
import string
import random
import requests
import tempfile
import traceback

from datetime import datetime

from pathlib import Path
from contextlib import ExitStack

from .logger import Logger
from .ui_actions import UIAction
from .ui_analysis import UIAnalysis
from .win_software_controller import WinSoftwareManager

from . import RXS_EXTRACTOR_URL, ENCRYPT_ENDPOINT, COMPARE_PDF_URL, SCRIPT_TITLE


class CollectInboundData:

    def __init__(self, inbound_storage_folder: str, work_storage_folder: str, unsecured: bool):
        os.makedirs(inbound_storage_folder, exist_ok=True)
        os.makedirs(work_storage_folder, exist_ok=True)
        logs_file = os.path.join(inbound_storage_folder, "logs.log")

        self.logging = Logger(logs_file)
        self.logging.info(f"Inbound Storage: {inbound_storage_folder}")
        self.logging.info(f"Work Storage: {work_storage_folder}")
        self.logging.info(f"Logs File: {logs_file}")

        self.inbound_storage_folder = inbound_storage_folder
        self.work_storage_folder = work_storage_folder

        self.ui_action = UIAction(self.logging)

        self.kr_x, self.kr_y = 0, 0
        self.kr_w, self.kr_h = self.ui_action.screen_size

        self.default_retry = 10
        self.unsecured = unsecured

    def execute(self):
        try:
            process_start_time = time.time()
            self.logging.info("***** Starting Automation *****")
            # open kroll software - should be accessible as alt+tab

            # Step 1: Open Kroll software and collect window details
            self.logging.info("Step 1: Open Kroll software and collect window details.")

            step_status, step_message = self._step1__open_kroll_window()
            if not step_status:
                return self._return_response(step_message, return_type="error")
            self.logging.info(f"Step 1 Completed!")

            # Step 2: Open patient profile
            self.logging.info("Step 2: Load Inbound data.")
            step_status, step_message, inbound_documents = self._step2__load_inbound_docs()
            if not step_status:
                return self._return_response(step_message, return_type="error")
            self.logging.info(f"Step 2 Completed!")

            manager = WinSoftwareManager(keyword=SCRIPT_TITLE, logger=self.logging)
            manager.get_all_titles()
            full_screen = SCRIPT_TITLE == "NutraMate AI"
            manager.open_software(full_screen=full_screen)

            # Step 3: Send documents to AWS and move correct documents into work folder
            self.logging.info("Step 3: Creating work item.")
            step_status, step_message, pres_documents, work_item = self._step3__create_work_item(inbound_documents)
            if not step_status:
                return self._return_response(step_message, return_type="error", alt_key=False)
            self.logging.info(f"Step 3 Completed!")
            self.logging.info(f"Number of prescriptions found: {len(pres_documents)}")

            process_end_time = time.time() - process_start_time
            self.logging.info(f"Process completed in {process_end_time} seconds.")

            return self._return_response(work_item, return_type="info", alt_key=False)
        except Exception as e:
            return self._return_response(e, return_type="error")

    def _step1__open_kroll_window(self) -> tuple[bool, str]:

        def _open_kroll():
            manager = WinSoftwareManager(keyword="", logger=self.logging)

            sub_step_status, sub_step_message = manager.check_screen_settings()
            if not sub_step_status:
                return sub_step_status, sub_step_message

            apps = manager.get_all_titles()
            pattern = re.compile(r'^\d+-.*')
            filtered_apps = [app for app in apps if pattern.match(app)]
            self.logging.info(f"Filtered applications: {filtered_apps}")
            kroll_app = filtered_apps[0] if filtered_apps else None

            if not kroll_app:
                return sub_step_status, sub_step_message

            manager = WinSoftwareManager(keyword=kroll_app, logger=self.logging)

            try:
                hwnd = manager.open_software()
                manager.center_window(hwnd)
                (starting_coors, win_width, win_height) = manager.get_window_geometry(hwnd)

                self.kr_x, self.kr_y = starting_coors
                self.kr_w, self.kr_h = [win_width, win_height]

                self.ui_action.update_coors([self.kr_x, self.kr_y, self.kr_w, self.kr_h])
                self.logging.info(f"Kroll window coordinates: {((self.kr_x, self.kr_y), (self.kr_w, self.kr_h))}")

                sub_step_status = True
                sub_step_message = ""
                return sub_step_status, sub_step_message

            except Exception:
                return sub_step_status, sub_step_message

        kroll_status, kroll_message = _open_kroll()
        if not kroll_status:
            return kroll_status, kroll_message

        step_status = False
        step_message = "not able to find kroll window, please open and login into kroll."

        for _ in range(3):
            self.ui_action.alt_hotkey("x")
            current_screen = self._get_current_screen(looking_for=["kroll_screen"], retry=2)
            if current_screen == "kroll_screen":
                step_status = True
                return step_status, ""
            else:
                _open_kroll()

        return step_status, step_message

    def _step2__load_inbound_docs(self) -> tuple[bool, str, list]:
        step_status = False
        retry = self.default_retry
        inbound_documents = []

        # 1. select inbound
        search_for = ["inbound docs"]
        look_in_grids = [2]
        search_result = self._find_words_positions(search_for, look_in_grids)

        inbound_pos = []
        for word in search_result:
            if word["word"] in search_for and len(word["positions"]):
                inbound_pos = word["positions"][0]["pos_details"]["position"]
                break

        if not len(inbound_pos):
            return step_status, "Unable to find upload inbound documents button.", inbound_documents

        self.logging.info(f"Found inbound documents button @ {inbound_pos}")

        pos_x, pos_y = inbound_pos
        pos_x += self.kr_x
        pos_y += self.kr_y

        self.ui_action.click_at(pos_x, pos_y)
        self.ui_action.sleep(1)

        # select pending documents only
        self.ui_action.ctrl_hotkey("s")
        self.ui_action.ctrl_hotkey("a")
        self.ui_action.action("backspace")
        for char in "pending":
            self.ui_action.action(char)
        self.ui_action.action("enter")
        for _ in range(3):      # 4 for other than pending (3)
            self.ui_action.action("tab")

        number_of_docs = 0
        while True:
            random_doc_name = f"{self._generate_random_name()}.pdf"
            current_doc_path = os.path.join(self.inbound_storage_folder, random_doc_name)
            self.ui_action.sleep(2)

            self.ui_action.ctrl_hotkey("p")
            self.ui_action.sleep(1)
            for char in "micro":
                self.ui_action.action(char)

            print_to_pdf = False
            for _ in range(retry):
                search_for = ["microsoft print to pdf"]
                look_in_grids = [1]
                search_result = self._find_words_positions(search_for, look_in_grids)

                for word in search_result:
                    if word["word"] in search_for and len(word["positions"]):
                        print_to_pdf = True
                        break

                if print_to_pdf:
                    break

            if not print_to_pdf:
                return step_status, ("Unable to select `Microsoft Print to PDF`, "
                                     "ensure required package ins installed."), inbound_documents

            self.ui_action.action("enter")
            self.ui_action.sleep(1)
            self.ui_action.write_text(text=current_doc_path, action="enter")
            self.ui_action.sleep(1)

            search_for = ["confirm save as"]
            look_in_grids = [1]
            search_result = self._find_words_positions(search_for, look_in_grids)

            self.logging.info(f"Confirm Save as: {len(search_result) == 0}")
            if len(search_result):
                word = search_result[0]
                if word["word"] in search_for and len(word["positions"]):
                    self.ui_action.action("left")
                    self.ui_action.action("enter")

            self.ui_action.sleep(1)
            if len(inbound_documents):
                last_doc_path = inbound_documents[-1]
                self.logging.info(f"Document Size: {len(inbound_documents)}")
                self.logging.info(f"Last Document: {last_doc_path}")
                self.logging.info(f"Current Document: {current_doc_path}")

                sub_step_status, content_match = self._compare_pdf(last_doc_path, current_doc_path)
                if not sub_step_status:
                    return step_status, content_match, inbound_documents

                self.logging.info(f"Content Result: {content_match}")

                if content_match:
                    os.remove(current_doc_path)
                    self.logging.info(f"Last 2 PDF files are identical. Removed the current PDF: {current_doc_path}")
                    break

            self.logging.info(f"Saved document: {current_doc_path}")
            inbound_documents.append(current_doc_path)
            number_of_docs += 1

            search_for = ["inbound docs"]

            inbound_screen = False
            for _ in range(retry):
                look_in_grids = [2]
                search_result = self._find_words_positions(search_for, look_in_grids, right_node=1)

                if len(search_result):
                    word = search_result[0]
                    if word["word"] in search_for and len(word["positions"]):
                        inbound_screen = True
                        break

            if inbound_screen:
                self.ui_action.action("down")
                # if number_of_docs == 1:
                #     break
                continue

            return step_status, "Unable to find upload inbound documents button again.", inbound_documents

        step_status = True
        return step_status, "", inbound_documents

    def _step3__create_work_item(self, inbound_documents) -> tuple[bool, str, list, str]:
        step_status = False
        retry = self.default_retry
        pres_documents = []
        work_id = ""

        # Check server status with retry
        server_status = any(self._check_server_status() for _ in range(retry))
        if not server_status:
            return (step_status,
                    "Unable to connect to the server. If the issue persists, please contact support.",
                    pres_documents, work_id)

        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M")
        work_id = f"WorkItem_{timestamp}"
        work_id_path = os.path.join(self.work_storage_folder, work_id)
        os.makedirs(work_id_path, exist_ok=True)
        self.logging.info(f"Created work item: {work_id_path}")

        doc_ix = 1
        for document_path in inbound_documents:
            extracted_data = self._extract_document_data(document_path)
            medicines = extracted_data.get("Medicine-Details", [])

            if len(medicines):
                document_full_name = os.path.split(document_path)[-1]

                if self.unsecured:
                    # ── Unencrypted flow ────────────────────────────────────────────
                    document_folder = os.path.join(work_id_path, document_full_name)
                    os.makedirs(document_folder, exist_ok=True)

                    sample_path = os.path.join(document_folder, document_full_name)
                    extracted_path = os.path.join(document_folder, "extraction.json")
                    prescription_path = os.path.join(document_folder, "prescription.json")
                    pdf_path = os.path.join(document_folder, "sample.pdf")

                    shutil.copy(document_path, sample_path)

                    # Save embedded PDF (if present) and remove it from JSON payload
                    pdf_base64 = extracted_data.pop("PDF", "").strip()
                    if pdf_base64:
                        with open(pdf_path, "wb") as pdf_file:
                            pdf_file.write(base64.b64decode(pdf_base64))

                    with open(extracted_path, "w", encoding="utf-8") as fd:
                        json.dump(extracted_data, fd, indent=4, ensure_ascii=False)

                    # Prescription is identical content to extraction in this flow
                    shutil.copyfile(extracted_path, prescription_path)

                else:
                    # ── Encrypted flow (batch via files-encryption) ────────────────
                    # Folder is named with .enc (to match your existing layout)
                    enc_folder_name = document_full_name + ".enc"
                    document_folder = os.path.join(work_id_path, enc_folder_name)
                    os.makedirs(document_folder, exist_ok=True)

                    # Final ciphertext file paths
                    sample_path = os.path.join(document_folder, enc_folder_name)  # original sample → *.enc
                    extracted_path = os.path.join(document_folder, "extraction.json.enc")
                    prescription_path = os.path.join(document_folder, "prescription.json.enc")
                    pdf_enc_path = os.path.join(document_folder, "sample.pdf.enc")

                    # Build one payload for all encryptables for THIS document
                    files_payload = []
                    target_map = {}  # input filename -> final output path

                    with ExitStack() as stack:
                        # 1) Original inbound doc (use its original basename as "filename")
                        orig_name = os.path.basename(document_path)
                        tmp_fd, tmp_sample = tempfile.mkstemp(suffix=os.path.splitext(orig_name)[1] or ".bin")
                        stack.callback(os.unlink, tmp_sample)
                        with os.fdopen(tmp_fd, "wb") as tmp_out, open(document_path, "rb") as src:
                            shutil.copyfileobj(src, tmp_out)

                        fs = open(tmp_sample, "rb")
                        stack.callback(fs.close)
                        files_payload.append(("files", (orig_name, fs, "application/octet-stream")))
                        target_map[orig_name] = sample_path  # will write as orig_name.enc

                        # 2) Embedded PDF from extraction (if present)
                        pdf_b64 = extracted_data.pop("PDF", "").strip()
                        if pdf_b64:
                            tmp_fd, tmp_pdf = tempfile.mkstemp(suffix=".pdf")
                            stack.callback(os.unlink, tmp_pdf)
                            with os.fdopen(tmp_fd, "wb") as tmp_pdf_f:
                                tmp_pdf_f.write(base64.b64decode(pdf_b64))

                            fs_pdf = open(tmp_pdf, "rb");
                            stack.callback(fs_pdf.close)
                            files_payload.append(("files", ("sample.pdf", fs_pdf, "application/pdf")))
                            target_map["sample.pdf"] = pdf_enc_path

                        # 3) Extraction JSON (also used for prescription)
                        tmp_fd, tmp_json = tempfile.mkstemp(suffix=".json")
                        stack.callback(os.unlink, tmp_json)
                        with os.fdopen(tmp_fd, "w", encoding="utf-8") as tmp_json_f:
                            json.dump(extracted_data, tmp_json_f, indent=4, ensure_ascii=False)

                        fs_json = open(tmp_json, "rb")
                        stack.callback(fs_json.close)
                        files_payload.append(("files", ("extraction.json", fs_json, "application/json")))
                        target_map["extraction.json"] = extracted_path  # we'll duplicate to prescription later

                        # 4) Call batch encryption once
                        resp = requests.post(ENCRYPT_ENDPOINT, files=files_payload, timeout=60)
                        resp.raise_for_status()
                        items = resp.json() or []

                    # Decode and write ciphertexts
                    # API returns [{"filename": <name>, "encrypted": <base64>}, ...]
                    # Save each to its mapped *.enc path
                    name_to_blob = {it["filename"]: it["encrypted"] for it in items if
                                    "filename" in it and "encrypted" in it}

                    # Ensure output directory exists (already created above)
                    for in_name, out_path in target_map.items():
                        b64 = name_to_blob.get(in_name, "")
                        if not b64:
                            raise ValueError(f"Encryption API missing item for {in_name}")
                        with open(out_path, "wb") as f:
                            f.write(base64.b64decode(b64))

                    # Prescription JSON ciphertext is identical to extraction.json.enc
                    shutil.copyfile(extracted_path, prescription_path)

                pres_documents.append(sample_path)
                self.logging.info(f"Inbound Document #{doc_ix} moved to work item.")
            else:
                self.logging.info(f"Inbound Document #{doc_ix} is not valid prescription.")

            doc_ix += 1
            os.remove(document_path)

        if not len(pres_documents):
            shutil.rmtree(work_id_path)
            return step_status, "No prescription found in this inbound batch.", inbound_documents, work_id

        step_status = True
        return step_status, "", pres_documents, work_id

    def _step3__create_work_item_old(self, inbound_documents) -> tuple[bool, str, list, str]:
        step_status = False
        retry = self.default_retry
        pres_documents = []
        work_id = ""

        server_status = False
        for _ in range(retry):
            server_status = self._check_server_status()
            if server_status:
                break

        if not server_status:
            return (step_status, "Unable to connect to the server. If the issue persists, please contact support.",
                    pres_documents, work_id)

        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M")
        work_id = f"WorkItem_{timestamp}"
        work_id_path = os.path.join(self.work_storage_folder, work_id)
        os.makedirs(work_id_path, exist_ok=True)
        self.logging.info(f"Created work item: {work_id_path}")

        doc_ix = 1
        for document_path in inbound_documents:

            extracted_data = self._extract_document_data(document_path)
            medicines = extracted_data.get("Medicine-Details", [])

            if len(medicines):
                document_full_name = os.path.split(document_path)[-1]

                if self.unsecured:
                    document_folder = os.path.join(work_id_path, document_full_name)
                    os.makedirs(document_folder, exist_ok=True)

                    sample_path = os.path.join(document_folder, document_full_name)
                    extracted_path = os.path.join(document_folder, "extraction.json")
                    prescription_path = os.path.join(document_folder, "prescription.json")
                    pdf_path = os.path.join(document_folder, "sample.pdf")

                    # move original sample
                    shutil.copy(document_path, sample_path)

                    # save pdf version of sample from extraction
                    if "PDF" in extracted_data.keys():
                        pdf_base64 = extracted_data.get("PDF", "").strip()
                        if len(pdf_base64):
                            pdf_data = base64.b64decode(pdf_base64)

                            with open(pdf_path, 'wb') as pdf_file:
                                pdf_file.write(pdf_data)

                        extracted_data.pop("PDF", None)

                    # save extracted data in json format
                    with open(extracted_path, "w") as fd:
                        json.dump(extracted_data, fd, indent=4)

                    # save extracted data in json format as prescription data
                    with open(prescription_path, "w") as fd:
                        json.dump(extracted_data, fd, indent=4)

                else:
                    document_full_name += ".enc"
                    document_folder = os.path.join(work_id_path, document_full_name)
                    os.makedirs(document_folder, exist_ok=True)

                    sample_path = os.path.join(document_folder, document_full_name)
                    extracted_path = os.path.join(document_folder, "extraction.json.enc")
                    prescription_path = os.path.join(document_folder, "prescription.json.enc")
                    pdf_enc_path = os.path.join(document_folder, "sample.pdf.enc")

                    with ExitStack() as stack:
                        # 1️⃣ handle original sample PDF → encrypt → store as .enc
                        tmp_fd, tmp_sample = tempfile.mkstemp(suffix=".pdf")
                        stack.callback(os.unlink, tmp_sample)
                        with os.fdopen(tmp_fd, "wb") as tmp_out, open(document_path, "rb") as src:
                            shutil.copyfileobj(src, tmp_out)
                        self._encrypt_temp_and_save(tmp_sample, sample_path, document_full_name, "application/pdf")

                        # 2️⃣ pull PDF inside JSON extraction and encrypt (if present)
                        pdf_base64 = extracted_data.pop("PDF", "").strip()
                        if pdf_base64:
                            tmp_fd, tmp_pdf = tempfile.mkstemp(suffix=".pdf")
                            stack.callback(os.unlink, tmp_pdf)
                            with os.fdopen(tmp_fd, "wb") as tmp_pdf_f:
                                tmp_pdf_f.write(base64.b64decode(pdf_base64))
                            self._encrypt_temp_and_save(tmp_pdf, pdf_enc_path, "sample.pdf", "application/pdf")

                        # 3️⃣ save extracted_data & prescription JSONs → encrypt
                        tmp_fd, tmp_json = tempfile.mkstemp(suffix=".json")
                        stack.callback(os.unlink, tmp_json)
                        with os.fdopen(tmp_fd, "w", encoding="utf-8") as tmp_json_f:
                            json.dump(extracted_data, tmp_json_f, indent=4, ensure_ascii=False)

                        self._encrypt_temp_and_save(tmp_json, extracted_path, "extraction.json", "application/json")
                        shutil.copyfile(extracted_path, prescription_path)  # ciphertext identical

                pres_documents.append(sample_path)
                self.logging.info(f"Inbound Document #{doc_ix} moved to work item.")
            else:
                self.logging.info(f"Inbound Document #{doc_ix} is not valid prescription.")

            doc_ix += 1
            os.remove(document_path)

        if not len(pres_documents):
            shutil.rmtree(work_id_path)
            return step_status, "No prescription found in this inbound batch.", inbound_documents, work_id

        step_status = True
        return step_status, "", pres_documents, work_id

    @staticmethod
    def _encrypt_temp_and_save_old(tmp_path: str, final_path: str, filename: str, mime: str) -> None:
        """Stream-encrypt tmp_path via REST and store ciphertext to final_path."""
        with open(tmp_path, "rb") as plain_file, requests.post(
                ENCRYPT_ENDPOINT,
                files={"file": (filename, plain_file, mime)},
                stream=True,
                timeout=60,
        ) as resp:
            resp.raise_for_status()
            with open(final_path, "wb") as cipher_out:
                for chunk in resp.iter_content(chunk_size=8192):
                    cipher_out.write(chunk)

    def _find_words_positions(
            self, search_for: list, look_in_grids: list = None, screen_data=0, right_node=0
    ) -> list:
        rt_params = {"screen_data": screen_data, "right_node": right_node}

        screenshot = self.ui_action.screenshot()
        ui_web_agent = UIAnalysis(screenshot, logger=self.logging)
        res = ui_web_agent.find_words_positions(search_for, rt_params)

        search_result = []
        for s_word in search_for:
            for word in res["words_positions"]:
                if word["word"] == s_word:
                    search_result.append(word)

        if look_in_grids:
            for word_ix, word_data in enumerate(search_result):
                for pos_ix, pos_data in enumerate(word_data["positions"]):
                    pos_details = pos_data["pos_details"]
                    if pos_details["grid"] not in look_in_grids:
                        search_result[word_ix]["positions"].pop(pos_ix)

            self.logging.info(f"Filtered Word List: {search_result}")

        return search_result

    def _get_current_screen(
            self, looking_for: list = None, retry: int = 0, action_cmd: str = "", repeat_action: bool = False
    ):

        if not retry:
            retry = self.default_retry

        if len(action_cmd):
            self.ui_action.action(action_cmd)
        current_screen = self._on_which_screen()

        for _ in range(retry):
            if current_screen in looking_for:
                break

            if repeat_action and len(action_cmd):
                self.ui_action.action(action_cmd)

            current_screen = self._on_which_screen()

        return current_screen

    def _on_which_screen(self) -> bool:
        self.ui_action.sleep(1)
        rt_params = {}

        screenshot = self.ui_action.screenshot()
        ui_web_agent = UIAnalysis(screenshot, logger=self.logging)
        res = ui_web_agent.on_which_screen(rt_params)
        screen_name = res.get("screen_name", False)

        return screen_name

    def _return_response(self, message: str | Exception, return_type: str = "error", alt_key=True) -> dict:

        error_details = {}
        if return_type == "error" and not isinstance(message, str):
            tb = traceback.format_exc()
            class_name = self.__class__.__name__
            func_name = traceback.extract_tb(message.__traceback__)[-1][2]
            error_details = {
                "error": str(message),
                "class": class_name,
                "function": func_name,
                "traceback": tb
            }

            self.logging.error(error_details)

        log_function = getattr(self.logging, return_type, None)
        log_function(message)
        self.logging.save_log()

        if alt_key:
            manager = WinSoftwareManager(keyword=SCRIPT_TITLE, logger=self.logging)
            manager.get_all_titles()
            full_screen = SCRIPT_TITLE == "NutraMate AI"
            manager.open_software(full_screen=full_screen)

        self._delete_inbound_documents()

        response = {
            return_type: message,
            "error_details": error_details
        }

        if return_type == "error":
            print(f"error: Unable to collect inbound documents! Error - {message}")
            sys.exit(1)

        return response

    def _delete_inbound_documents(self):
        deleted_count = 0
        with os.scandir(self.inbound_storage_folder) as entries:
            for entry in entries:
                if entry.is_file() and entry.name.lower().endswith('.pdf'):
                    os.remove(entry.path)
                    deleted_count += 1

        self.logging.info(f"Total PDFs deleted: {deleted_count}")

    @staticmethod
    def _generate_random_name(length=5):
        # Generate a random name with a capital first letter
        letters = string.ascii_lowercase
        name = random.choice(string.ascii_uppercase)  # First letter uppercase
        name += ''.join(random.choice(letters) for _ in range(length - 1))
        return name

    @staticmethod
    def _compare_pdf(pdf_path1, pdf_path2, timeout: int = 30) -> [bool, bool | str]:
        step_status: bool = False  # did the step itself succeed?

        # ---------------------------------------------------------------
        # Upload & call the endpoint
        # ---------------------------------------------------------------
        try:
            with open(pdf_path1, "rb") as f1, open(pdf_path2, "rb") as f2:
                files = {
                    "pdf1": (Path(pdf_path1).name, f1, "application/pdf"),
                    "pdf2": (Path(pdf_path2).name, f2, "application/pdf"),
                }
                resp = requests.post(COMPARE_PDF_URL, files=files, timeout=timeout)

            # -----------------------------------------------------------
            # Handle non-200 responses
            # -----------------------------------------------------------
            if resp.status_code != 200:
                docs_matched = f"API error {resp.status_code}: {resp.text}"
                return step_status, docs_matched

            # -----------------------------------------------------------
            # Parse JSON payload
            # -----------------------------------------------------------
            data = resp.json()

            if data.get("status") == "success":
                step_status = True
                docs_matched = bool(data.get("identical"))
            else:
                docs_matched = data.get("message", "Unknown API response")

        except Exception as exc:  # noqa: BLE001
            docs_matched = f"Exception calling compare API: {exc}"

        return step_status, docs_matched

    @staticmethod
    def _check_server_status():
        response = requests.get(RXS_EXTRACTOR_URL)
        if response.status_code == 200:
            return True
        else:
            return False

    @staticmethod
    def _extract_document_data(file_path):
        with open(file_path, 'rb') as file:
            response = requests.post(
                RXS_EXTRACTOR_URL,
                files={"prescription_file": file}
            )

        return response.json() if response.status_code == 201 else {}

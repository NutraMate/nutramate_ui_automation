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
from PIL import ImageMath

from .loader import OverlayLoader
from .logger import Logger
from .ui_actions import UIAction
from .ui_analysis import UIAnalysis
from .win_software_controller import WinSoftwareManager

from . import RXS_EXTRACTOR_URL, ENCRYPT_ENDPOINT, COMPARE_PDF_URL, SCRIPT_TITLE


_KROLL_TITLE_RE = re.compile(r'^\d+-.*')


class CollectInboundData:
    def __init__(self, inbound_storage_folder: str, work_storage_folder: str, work_id: str, unsecured: bool,
                 delete_inbound: bool, inbound_count: int | None, pharmacy_id: str = "23JNKH2"):
        os.makedirs(inbound_storage_folder, exist_ok=True)
        os.makedirs(work_storage_folder, exist_ok=True)
        logs_file = os.path.join(inbound_storage_folder, "logs.log")

        self.logging = Logger(logs_file)
        self.logging.info(f"Inbound Storage: {inbound_storage_folder}")
        self.logging.info(f"Work Storage: {work_storage_folder}")
        self.logging.info(f"Logs File: {logs_file}")

        self.inbound_storage_folder = inbound_storage_folder

        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M")
        self.work_id = work_id if work_id else f"WorkItem_{timestamp}"
        self.work_id_path = os.path.join(work_storage_folder, self.work_id)

        self.ui_action = UIAction(self.logging)

        self.kr_x, self.kr_y = 0, 0
        self.kr_w, self.kr_h = self.ui_action.screen_size

        self.default_retry = 10
        self.unsecured = unsecured
        self.delete_inbound = delete_inbound
        self.inbound_count = inbound_count
        self.pharmacy_id = pharmacy_id

    # -------------------- Small helpers --------------------

    def _wait_for(self, fn, retries: int | None = None, delay_sec: float = 1.0) -> bool:
        """Poll a predicate function until True or retries exhausted."""
        r = retries or self.default_retry
        for _ in range(r):
            if fn():
                return True
            time.sleep(delay_sec)
        return False

    def _type_text(self, text: str):
        """Type text reliably via UIAction (used where per-char typing was done)."""
        self.ui_action.write_text(text=text)

    def _find_first_position(self, words: list[str], grids: list[int] | None = None, **kwargs):
        """Return first (x, y) 'position' for any target word, optionally filtered by grids."""
        results = self._find_words_positions(words, grids, **kwargs)
        for wd in results:
            if wd["positions"]:
                return wd["positions"][0]["pos_details"]["position"]
        return None

    # -------------------- Public flow --------------------

    def execute(self):
        try:
            process_start_time = time.time()
            self.logging.info("***** Starting Automation *****")

            # Step 1
            self.logging.info("Step 1: Open Kroll software and collect window details.")
            step_status, step_message = self._step1__open_kroll_window()
            if not step_status:
                return self._return_response(step_message, return_type="error")
            self.logging.info("Step 1 Completed!")

            # Step 2
            self.logging.info("Step 2: Load Inbound data.")
            step_status, step_message, pres_documents = self._step2__load_inbound_docs()
            if not step_status:
                return self._return_response(step_message, return_type="error")
            self.logging.info(f"Number of prescriptions found: {len(pres_documents)}")
            self.logging.info("Step 2 Completed!")

            process_end_time = time.time() - process_start_time
            self.logging.info(f"Process completed in {process_end_time} seconds.")
            return self._return_response(self.work_id, return_type="info")
        except Exception as e:
            return self._return_response(e, return_type="error")

    # -------------------- Step 1 --------------------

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
                return False, "Kroll not found. Please open the application."

            # Activate window, center, and cache geometry
            manager = WinSoftwareManager(keyword=kroll_app, logger=self.logging)
            try:
                hwnd = manager.open_software()
                manager.center_window(hwnd)
                (starting_coors, win_width, win_height) = manager.get_window_geometry(hwnd)

                self.kr_x, self.kr_y = starting_coors
                self.kr_w, self.kr_h = [win_width, win_height]

                self.ui_action.update_coors([self.kr_x, self.kr_y, self.kr_w, self.kr_h])
                self.logging.info(f"Kroll window coordinates: {((self.kr_x, self.kr_y), (self.kr_w, self.kr_h))}")
                return True, ""
            except Exception:
                return False, "Kroll found but failed to open. Please retry or contact support."

        ok, msg = _open_kroll()
        if not ok:
            return ok, msg

        for _ in range(self.default_retry):
            self.ui_action.alt_hotkey("x")
            self.ui_action.sleep(1)
            current_screen = self._get_current_screen(looking_for=["kroll_screen"], retry=1)
            if current_screen == "kroll_screen":
                return True, ""

            _open_kroll()

            search_for = ["retrieve all"]
            look_in_grids = [1]
            search_result = self._find_words_positions(search_for, look_in_grids)

            for word in search_result:
                if word["word"] in search_for and len(word["positions"]):
                    px, py = word["positions"][0]["pos_details"]["position"]
                    px += self.kr_x
                    py += self.kr_y

                    self.ui_action.click_at(px, py)
                    self.ui_action.action("n")

        error_message = ("Start screen (Alt+X) could not be opened. "
                         "Close any pop-ups, and if Kroll is stuck, end it from Task Manager and restart. "
                         "After that, run the automation again.")
        return False, error_message

    # -------------------- Step 2 --------------------

    def _step2__load_inbound_docs(self) -> tuple[bool, str, list]:
        step_status = False
        inbound_documents: list[str] = []

        # Check server status with retry
        if not self._wait_for(self._check_server_status, retries=self.default_retry):
            return step_status, "", inbound_documents

        # Select inbound on Alt+X page
        inbound_pos = self._find_first_position(["inbound docs"], [2])
        if not inbound_pos:
            return step_status, "Unable to find upload inbound documents button.", inbound_documents

        self.logging.info(f"Found inbound documents button @ {inbound_pos}")
        pos_x, pos_y = inbound_pos
        self.ui_action.click_at(pos_x + self.kr_x, pos_y + self.kr_y)
        self.ui_action.sleep(1)

        # Select pending documents only
        self.ui_action.ctrl_hotkey("s")
        self.ui_action.ctrl_hotkey("a")
        self.ui_action.action("backspace")
        self._type_text("pending")
        self.ui_action.action("enter")
        for _ in range(3):  # 4 for other than pending (3)
            self.ui_action.action("tab")

        # Ensure correct sorting of pending list
        search_result = self._find_words_positions(["inbound documents"], [1])
        for word in search_result:
            if word["positions"]:
                coordinate = word["positions"][0]["pos_details"]["coordinate"]
                self.logging.info(f"Inbound Documents Coordinates: {coordinate}")
                screenshot = self.ui_action.screenshot()
                red_or_green, expanded_box = self._detect_green_or_red(screenshot, coordinate)
                if red_or_green == "red":
                    min_x, min_y, max_x, max_y = map(int, expanded_box)
                    cx = min_x + ((max_x - min_x) >> 1)
                    cy = min_y + ((max_y - min_y) >> 1)
                    self.ui_action.click_at(cx + self.kr_x, cy + self.kr_y + 5)
                    self.ui_action.sleep(1)
                break

        # Work item folder
        os.makedirs(self.work_id_path, exist_ok=True)
        self.logging.info(f"Created work item: {self.work_id_path}")

        number_of_docs = 0
        doc_ix = 1
        while True:
            # Random name for the document
            current_doc_path = os.path.join(self.inbound_storage_folder, f"{self._generate_random_name()}.pdf")
            self.ui_action.sleep(2)

            # Print to Microsoft Print to PDF
            self.ui_action.ctrl_hotkey("p")
            self.ui_action.sleep(1)
            self._type_text("micro")

            def _printer_selected():
                response = self._find_words_positions(["microsoft print to pdf"], [1])
                return any(w["positions"] for w in response)

            if not self._wait_for(_printer_selected, retries=self.default_retry):
                return step_status, ("Unable to select `Microsoft Print to PDF`, "
                                     "ensure required package ins installed."), inbound_documents

            # Print document
            self.ui_action.action("enter")
            self.ui_action.sleep(1)
            self.ui_action.write_text(text=current_doc_path, action="enter")
            self.ui_action.sleep(1)

            # Confirm overwrite (if dialog appears)
            res = self._find_words_positions(["confirm save as"], [1])
            self.logging.info(f"Confirm Save as: {len(res) == 0}")
            if res and res[0]["positions"]:
                self.ui_action.action("left")
                self.ui_action.action("enter")
            self.ui_action.sleep(1)

            # Wait for file to be completely saved (size stable)
            p = Path(current_doc_path)
            doc_saved = False
            for i in range(self.default_retry):
                try:
                    s1 = p.stat().st_size
                    if s1 > 0:
                        time.sleep(0.2)
                        if s1 == p.stat().st_size:
                            doc_saved = True
                            self.logging.info(f"Saved document: {p} (size={s1} bytes, attempt={i + 1})")
                            break
                except FileNotFoundError:
                    pass
                time.sleep(1)

            if not doc_saved:
                return step_status, "Document maybe too large, taking longer time to save!", inbound_documents

            # If identical to previous inbound doc, delete and stop
            if inbound_documents:
                last_doc_path = inbound_documents[-1]
                self.logging.info(f"Document Size: {len(inbound_documents)}")
                self.logging.info(f"Last Document: {last_doc_path}")
                self.logging.info(f"Current Document: {current_doc_path}")

                sub_ok, content_match = self._compare_pdf(last_doc_path, current_doc_path)
                if not sub_ok:
                    return step_status, content_match, inbound_documents

                self.logging.info(f"Content Result: {content_match}")
                if content_match:
                    os.remove(current_doc_path)
                    self.logging.info(f"Last 2 PDF files are identical. Removed: {current_doc_path}")
                    break

            # New document → upload & create work item
            number_of_docs += 1
            inbound_documents.append(current_doc_path)

            with OverlayLoader("Processing Document on Server...", anchor="bottom-center", margin=28) as ui:
                created_work_item = self._step3__create_work_item(doc_ix, current_doc_path)
                message = ("Process completed! Document is a valid prescription"
                           if created_work_item else
                           "Process completed! Document is not a valid prescription")
                ui.complete(message, delay_ms=2000)

            # Optionally delete inbound (only if valid prescription)
            deleted_inbound_doc = False
            if created_work_item and self.delete_inbound:
                deleted_inbound_doc = True
                self.ui_action.action('delete')
                self.ui_action.action('y')

            # Verify we're still on Inbound page
            def _inbound_visible():
                res2 = self._find_words_positions(["inbound docs"], [2], right_node=1)
                return bool(res2 and res2[0]["positions"])

            if _inbound_visible():
                # Honor inbound_count if provided
                if self.inbound_count and number_of_docs == self.inbound_count:
                    break
                if not deleted_inbound_doc:
                    self.ui_action.action("down")
                continue

            return step_status, "Unable to find upload inbound documents button again.", inbound_documents

        return True, "", inbound_documents

    # -------------------- Step 3 --------------------

    def _step3__create_work_item(self, doc_ix, document_path) -> bool:
        extracted_data = self._extract_document_data(document_path)
        medicines = extracted_data.get("Medicine-Details", [])
        if not medicines:
            self.logging.info(f"Inbound Document #{doc_ix} is not valid prescription.")
            return False

        document_full_name = os.path.split(document_path)[-1]

        if self.unsecured:
            # Unencrypted flow
            document_folder = os.path.join(self.work_id_path, document_full_name)
            os.makedirs(document_folder, exist_ok=True)

            sample_path = os.path.join(document_folder, document_full_name)
            extracted_path = os.path.join(document_folder, "extraction.json")
            prescription_path = os.path.join(document_folder, "prescription.json")
            pdf_path = os.path.join(document_folder, "sample.pdf")

            shutil.copy(document_path, sample_path)

            pdf_base64 = extracted_data.pop("PDF", "").strip()
            if pdf_base64:
                with open(pdf_path, "wb") as pdf_file:
                    pdf_file.write(base64.b64decode(pdf_base64))

            with open(extracted_path, "w", encoding="utf-8") as fd:
                json.dump(extracted_data, fd, indent=4, ensure_ascii=False)

            shutil.copyfile(extracted_path, prescription_path)

        else:
            # Encrypted flow (batch via files-encryption)
            enc_folder_name = document_full_name + ".enc"
            document_folder = os.path.join(self.work_id_path, enc_folder_name)
            os.makedirs(document_folder, exist_ok=True)

            sample_path = os.path.join(document_folder, enc_folder_name)
            extracted_path = os.path.join(document_folder, "extraction.json.enc")
            prescription_path = os.path.join(document_folder, "prescription.json.enc")
            pdf_enc_path = os.path.join(document_folder, "sample.pdf.enc")

            files_payload, target_map = [], {}

            with ExitStack() as stack:
                # 1) Original inbound doc
                orig_name = os.path.basename(document_path)
                tmp_fd, tmp_sample = tempfile.mkstemp(suffix=os.path.splitext(orig_name)[1] or ".bin")
                stack.callback(os.unlink, tmp_sample)
                with os.fdopen(tmp_fd, "wb") as tmp_out, open(document_path, "rb") as src:
                    shutil.copyfileobj(src, tmp_out)
                fs = open(tmp_sample, "rb")
                stack.callback(fs.close)
                files_payload.append(("files", (orig_name, fs, "application/octet-stream")))
                target_map[orig_name] = sample_path

                # 2) Embedded PDF from extraction (if present)
                pdf_b64 = extracted_data.pop("PDF", "").strip()
                if pdf_b64:
                    tmp_fd, tmp_pdf = tempfile.mkstemp(suffix=".pdf")
                    stack.callback(os.unlink, tmp_pdf)
                    with os.fdopen(tmp_fd, "wb") as tmp_pdf_f:
                        tmp_pdf_f.write(base64.b64decode(pdf_b64))
                    fs_pdf = open(tmp_pdf, "rb")
                    stack.callback(fs_pdf.close)
                    files_payload.append(("files", ("sample.pdf", fs_pdf, "application/pdf")))
                    target_map["sample.pdf"] = pdf_enc_path

                # 3) Extraction JSON
                tmp_fd, tmp_json = tempfile.mkstemp(suffix=".json")
                stack.callback(os.unlink, tmp_json)
                with os.fdopen(tmp_fd, "w", encoding="utf-8") as tmp_json_f:
                    json.dump(extracted_data, tmp_json_f, indent=4, ensure_ascii=False)
                fs_json = open(tmp_json, "rb")
                stack.callback(fs_json.close)
                files_payload.append(("files", ("extraction.json", fs_json, "application/json")))
                target_map["extraction.json"] = extracted_path

                # 4) Batch encrypt
                resp = requests.post(ENCRYPT_ENDPOINT, files=files_payload, timeout=60)
                resp.raise_for_status()
                items = resp.json() or []

            name_to_blob = {it["filename"]: it["encrypted"] for it in items
                            if "filename" in it and "encrypted" in it}

            for in_name, out_path in target_map.items():
                b64 = name_to_blob.get(in_name, "")
                if not b64:
                    raise ValueError(f"Encryption API missing item for {in_name}")
                with open(out_path, "wb") as f:
                    f.write(base64.b64decode(b64))

            shutil.copyfile(extracted_path, prescription_path)

        self.logging.info(f"Inbound Document #{doc_ix} moved to work item.")
        return True

    # -------------------- Utilities --------------------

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

    def _find_words_positions(self, search_for: list, look_in_grids: list | None = None,
                              screen_data=0, right_node=0) -> list:
        rt_params = {"screen_data": screen_data, "right_node": right_node}
        screenshot = self.ui_action.screenshot()
        ui_web_agent = UIAnalysis(screenshot, logger=self.logging)
        res = ui_web_agent.find_words_positions(search_for, rt_params)

        # Keep the order of search_for
        by_word = {w["word"]: w for w in res["words_positions"]}
        search_result = [by_word[w] for w in search_for if w in by_word]

        if look_in_grids:
            for wd in search_result:
                wd["positions"] = [
                    pos for pos in wd["positions"]
                    if pos["pos_details"]["grid"] in look_in_grids
                ]
            self.logging.info(f"Filtered Word List: {search_result}")

        return search_result

    def _get_current_screen(self, looking_for: list | None = None, retry: int = 0,
                            action_cmd: str = "", repeat_action: bool = False):
        retry = retry or self.default_retry
        if action_cmd:
            self.ui_action.action(action_cmd)
        current_screen = self._on_which_screen()
        for _ in range(retry):
            if current_screen in (looking_for or []):
                break
            if repeat_action and action_cmd:
                self.ui_action.action(action_cmd)
            current_screen = self._on_which_screen()
        return current_screen

    def _on_which_screen(self):
        self.ui_action.sleep(1)
        screenshot = self.ui_action.screenshot()
        ui_web_agent = UIAnalysis(screenshot, logger=self.logging)
        res = ui_web_agent.on_which_screen({})
        return res.get("screen_name", False)

    def _detect_green_or_red(
            self, img, coordinate, smin=80, vmin=60, green_deg_tol=22, red_deg_tol=16, expand_times=0.5
    ):
        """
        Detect if the expanded region contains green or red pixels (never both).
        Returns: ("green" | "red" | "none"), expanded_box
        """
        def deg2h(deg): return int(round((deg % 360) * 255 / 360.0))
        def has_pixels(mask): return mask.getbbox() is not None

        min_x, min_y, max_x, max_y = coordinate
        height = max(1, max_y - min_y)
        img_w, img_h = img.size
        new_max_y = min(max_y + expand_times * height, img_h)
        expanded_box = (max(0, min_x), max(0, min_y), min(img_w, max_x), new_max_y)

        Hc, S, V = img.crop(expanded_box).convert("HSV").split()
        smin, vmin = int(smin), int(vmin)

        # Green
        GREEN_C, GREEN_T = deg2h(120), deg2h(green_deg_tol)
        green_mask = ImageMath.eval(
            "( (abs(h - gc) <= gt) & (s >= smin) & (v >= vmin) ) * 255",
            h=Hc, s=S, v=V, gc=GREEN_C, gt=GREEN_T, smin=smin, vmin=vmin
        ).convert("L")
        if has_pixels(green_mask):
            self.logging.info("Green pixels detected in expanded region.")
            return "green", expanded_box

        # Red (wraparound)
        RED_T = deg2h(red_deg_tol)
        red_mask = ImageMath.eval(
            "(((h <= rt) | (h >= (255 - rt))) & (s >= smin) & (v >= vmin)) * 255",
            h=Hc, s=S, v=V, rt=RED_T, smin=smin, vmin=vmin
        ).convert("L")
        if has_pixels(red_mask):
            self.logging.info("Red pixels detected in expanded region.")
            return "red", expanded_box

        self.logging.info("No red or green pixels detected in expanded region.")
        return "none", expanded_box

    def _return_response(self, message: str | Exception, return_type: str = "error", alt_key=True) -> dict:
        error_details = {}
        if return_type == "error" and not isinstance(message, str):
            tb = traceback.format_exc()
            class_name = self.__class__.__name__
            func_name = traceback.extract_tb(message.__traceback__)[-1][2]
            error_details = {"error": str(message), "class": class_name, "function": func_name, "traceback": tb}
            self.logging.error(error_details)

        log_function = getattr(self.logging, return_type, None)
        log_function(message)
        # getattr(self.logging, return_type, self.logging.info)(message)
        self.logging.save_log()

        self.ui_action.sleep(2)
        if alt_key:
            manager = WinSoftwareManager(keyword=SCRIPT_TITLE, logger=self.logging)
            manager.get_all_titles()
            full_screen = SCRIPT_TITLE == "NutraMate AI"
            manager.open_software(full_screen=full_screen)

        self._delete_inbound_documents()

        response = {return_type: message, "error_details": error_details}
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
        letters = string.ascii_lowercase
        return random.choice(string.ascii_uppercase) + ''.join(random.choice(letters) for _ in range(length - 1))

    def check_file(self, path_str: str, label: str = "") -> bool:
        p = Path(path_str)
        if p.exists() and p.is_file():
            size = p.stat().st_size
            if size > 0:
                self.logging.info(f"[OK] {label or p.name}: exists (size: {size} bytes) -> {p}")
                return True
            self.logging.info(f"[WARN] {label or p.name}: exists but is EMPTY -> {p}")
            return False
        self.logging.info(f"[MISS] {label or p.name}: file not found -> {p}")
        return False

    def _compare_pdf(self, pdf_path1, pdf_path2, timeout: int = 30) -> tuple[bool, bool | str]:
        step_status = False
        ok1 = self.check_file(pdf_path1, "pdf1")
        ok2 = self.check_file(pdf_path2, "pdf2")
        if not (ok1 and ok2):
            raise FileNotFoundError("[ComparePDFs] One or both PDF inputs are missing or empty.")

        try:
            with open(pdf_path1, "rb") as f1, open(pdf_path2, "rb") as f2:
                files = {
                    "pdf1": (Path(pdf_path1).name, f1, "application/pdf"),
                    "pdf2": (Path(pdf_path2).name, f2, "application/pdf"),
                }
                resp = requests.post(COMPARE_PDF_URL, files=files, timeout=timeout)

            if resp.status_code != 200:
                docs_matched = f"API error {resp.status_code}: {resp.text}"
                return step_status, docs_matched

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
        return requests.get(RXS_EXTRACTOR_URL).status_code == 200

    def _extract_document_data(self, file_path):
        try:
            if not self.check_file(file_path, "pdf1"):
                raise FileNotFoundError("[Extraction] PDF input is missing or empty.")

            with open(file_path, "rb") as f:
                files = {"prescription_file": (Path(file_path).name, f, "application/pdf")}
                data = {"pharmacy_id": str(self.pharmacy_id)}
                resp = requests.post(
                    RXS_EXTRACTOR_URL, files=files, data=data, timeout=300, allow_redirects=False
                )

            self.logging.info(
                f"[Extraction] {file_path} -> {resp.status_code} {resp.reason}; url={resp.url}; "
                f"history={[h.status_code for h in resp.history]}"
            )

            try:
                payload = resp.json()
            except ValueError:
                self.logging.warning(f"[Extraction] Non-JSON response for {file_path}: {resp.text[:500]}")
                return {}

            if resp.status_code in (200, 201):
                return payload

            # Remove embedded PDF (if present) from returned payload
            if isinstance(payload, dict) and "PDF" in payload:
                payload.pop("PDF", None)

            self.logging.warning(f"[Extraction] API error {resp.status_code}: {payload}")
            return {}
        except Exception as e:
            self.logging.error(f"[Extraction] Failed for {file_path}: {e}")
            return {}

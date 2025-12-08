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
import tomllib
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

from .microservices import paddleocr_v3
from .microservices import prescription_extraction
from . import ENCRYPT_ENDPOINT, SCRIPT_TITLE


_KROLL_TITLE_RE = re.compile(r'^\d+-.*')


class CollectInboundData:
    def __init__(self, inbound_storage_folder: str, work_storage_folder: str, work_id: str,
                 delete_inbound: bool, inbound_count: int | None, config_path: str):
        os.makedirs(inbound_storage_folder, exist_ok=True)
        os.makedirs(work_storage_folder, exist_ok=True)
        logs_file = os.path.join(inbound_storage_folder, "logs.log")

        config_path = Path(config_path)
        if not config_path.exists():
            raise FileNotFoundError(f"Config file not found: {config_path}")

        with config_path.open("rb") as f:
            config_data = tomllib.load(f)

        pharmacy_cnf = config_data.get("pharmacy", {})
        self.pharmacy_id = pharmacy_cnf.get("pharmacy_id", None)
        if self.pharmacy_id is None:
            raise KeyError("`pharmacy_id` is missing in config file")

        self.data_encrypted = pharmacy_cnf.get("data_encrypted", True)
        self.default_retry = pharmacy_cnf.get("default_retry", 10)

        self.logging = Logger(logs_file, self.data_encrypted)
        self.logging.info(f"Inbound Storage: {inbound_storage_folder}")
        self.logging.info(f"Work Storage: {work_storage_folder}")
        self.logging.info(f"Logs File: {logs_file}")

        self.inbound_storage_folder = inbound_storage_folder

        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M")
        self.work_id = work_id if work_id else f"WorkItem_{timestamp}"
        self.work_id_path = os.path.join(work_storage_folder, self.work_id)

        self.ui_action = UIAction(self.logging)
        kr_w, kr_h = self.ui_action.screen_size

        self.element_pos = {
            "kroll_window": [0, 0, kr_w, kr_h],  # x, y, w, h,
            "disp_qty": [],
            "adjudication_button": []
        }

        load_inbound_cnf = config_data.get("upload_prescription", {})
        self.recent_first = load_inbound_cnf.get("recent_first", False)
        self.show_inbound = load_inbound_cnf.get("show_inbound", "Pending")


        self.llm_model_version = config_data.get("extraction", {}).get("model", None)
        self.logging.info(f"LLM Model Version: {self.llm_model_version}")
        if not self.llm_model_version:
            raise KeyError("`llm_model_version` is missing in config file")

        self.delete_inbound = delete_inbound
        self.inbound_count = inbound_count
        self.session = prescription_extraction.build_session()

        self.response_message: str | Exception = self.work_id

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
            opened_kroll = self._step1__open_kroll_window()
            if not opened_kroll:
                return self._return_response(return_type="error")
            self.logging.info("Step 1 Completed!")

            # Step 2
            self.logging.info("Step 2: Load Inbound data.")
            step_status, pres_documents = self._step2__load_inbound_docs()
            self.logging.info(f"Number of prescriptions found: {len(pres_documents)}")
            self._delete_inbound_documents()
            if not step_status:
                return self._return_response(return_type="error")

            self.logging.info("Step 2 Completed!")

            process_end_time = time.time() - process_start_time
            self.logging.info(f"Process completed in {process_end_time} seconds.")
            return self._return_response(return_type="info")
        except Exception as e:
            self.response_message = e
            return self._return_response(return_type="error")

    # -------------------- Step 1 --------------------

    def _step1__open_kroll_window(self) -> bool:

        # open kroll software
        try:
            manager = WinSoftwareManager(keyword="", logger=self.logging)
            kroll_app = manager.get_kroll_window()
            self.logging.info(f"Kroll App: {kroll_app}")
            if not kroll_app:
                self.response_message = "Kroll not found. Please open the application."
                return False

            self.element_pos["kroll_window"] = kroll_app.get('geometry')
            self.ui_action.update_coors(self.element_pos["kroll_window"])
            self.logging.info(f"Kroll window coordinates (x,y,w,h): {self.element_pos["kroll_window"]}")
        except Exception as e:
            self.logging.info(f"Error: {e}")
            self.response_message = "Kroll found but failed to open. Please retry (logged in) or contact support."
            return False

        for _ in range(self.default_retry):
            self.ui_action.alt_hotkey("x")
            self.ui_action.sleep()

            current_window = manager.get_active_window_info()
            current_window_title = current_window.get("title")

            self.logging.info(f"[ATTACH Rx] Current Window: {current_window_title}")

            if "Start Screen" in current_window_title:
                return True

        self.response_message = ("Start screen (Alt+X) could not be opened. "
                                 "Close any pop-ups, and if Kroll is stuck, end it from Task Manager and restart. "
                                 "After that, run the automation again.")

        return False

    # -------------------- Step 2 --------------------

    def _step2__load_inbound_docs(self) -> tuple[bool, list]:
        inbound_documents: list[str] = []

        # Select inbound on Alt+X page
        manager = WinSoftwareManager(keyword="", logger=self.logging)
        current_window = manager.get_active_window_info()
        current_window_title = current_window.get("title")
        self.logging.info(f"[ATTACH Rx] Current Window: {current_window_title}")

        # Select inbound on Alt+X page
        inbound_pos = self._find_first_position(["inbound docs"], [2])
        if not inbound_pos:
            self.response_message = "Unable to find upload inbound documents button."
            return False, inbound_documents

        self.logging.info(f"Found inbound documents button @ {inbound_pos}")
        pos_x, pos_y = inbound_pos
        pos_x += self.element_pos["kroll_window"][0]
        pos_y += self.element_pos["kroll_window"][1]
        self.ui_action.click_at(pos_x, pos_y)

        # Select pending documents only
        self.ui_action.ctrl_hotkey("s")
        self.ui_action.ctrl_hotkey("a")
        self.ui_action.action("backspace")
        self._type_text(self.show_inbound)
        self.ui_action.action("enter")
        itr = 3 if self.show_inbound == "Pending" else 4
        for _ in range(itr):  # 4 for other than pending (3)
            self.ui_action.action("tab")

        # Ensure correct sorting of pending list
        search_result = self._find_words_positions(["date", "description"], [1])
        dx, dy, dxx, dyy = [None for _ in range(4)]
        date_pos = []
        for word in search_result:
            if word["word"] == "date" and len(word["positions"]):
                dx, dy, _, _ = word["positions"][0]["pos_details"]["coordinate"]
                date_pos = word["positions"][0]["pos_details"]["position"]

            if word["word"] == "description" and len(word["positions"]):
                _, _, dxx, dyy = word["positions"][0]["pos_details"]["coordinate"]

        coordinate = [dx, dy, dxx, dyy]
        self.logging.info(f"Date Description Coordinates: {coordinate}")
        if any([point is None for point in coordinate]):
            self.response_message = "Unable to find date description coordinates."
            return False, inbound_documents
        self.logging.info(f"Date Coordinates: {date_pos}")

        screenshot = self.ui_action.screenshot()
        red_or_green, _ = self._detect_green_or_red(screenshot, coordinate)
        if self.recent_first:
            change_order = True if red_or_green == "green" else False
        else:
            change_order = True if red_or_green == "red" else False

        self.logging.info(
            f"Current List Status: {red_or_green} | Recent First: {self.recent_first} | Change Needed?: {change_order}"
        )
        if change_order:
            pos_x, pos_y = date_pos
            pos_x += self.element_pos["kroll_window"][0]
            pos_y += self.element_pos["kroll_window"][1]
            self.ui_action.click_at(pos_x, pos_y)
            self.ui_action.sleep()

        # Work item folder
        os.makedirs(self.work_id_path, exist_ok=True)
        self.logging.info(f"Created work item: {self.work_id_path}")

        doc_ix = 1
        number_of_docs = 0
        doc_visited = 0
        start_point = 0

        manager = WinSoftwareManager(keyword="", logger=self.logging)

        while True:

            # Random name for the document
            current_doc_path = os.path.join(self.inbound_storage_folder, f"{self._generate_random_name()}.pdf")

            # Print to Microsoft Print to PDF
            self.ui_action.ctrl_hotkey("p")
            printer_option_opened = False
            for _ in range(self.default_retry):
                self.ui_action.sleep()
                current_window = manager.get_active_window_info()
                current_window_title = current_window.get("title")
                self.logging.info(f"[ATTACH Rx] Current Window: {current_window_title}")

                if current_window.get("geometry") == self.element_pos["kroll_window"]:
                    continue

                if "Print" in current_window_title:
                    printer_option_opened = True
                    break

            if not printer_option_opened:
                self.response_message = "unable to open printer option, please try again"
                return False, inbound_documents

            self._type_text("Microsoft Print")

            ms_pdf = False
            for _ in range(self.default_retry):
                if ms_pdf:
                    break

                self.ui_action.sleep()
                current_window = manager.get_active_window_info()
                buttons = self.filter_controls_by_text(
                    current_window.get("window_content", []),
                    labels=["Microsoft Print To PDF"],
                    partial_match=True
                )

                for _, button in buttons.items():
                    if button:
                        ms_pdf = True

            if not ms_pdf:
                current_window = manager.get_active_window_info()
                buttons = self.filter_controls_by_text(
                    current_window.get("window_content", []),
                    labels=["Cancel", "OK"],
                    partial_match=True
                )

                for _, button in buttons.items():
                    if button:
                        px, py = self.get_control_midpoint(button)
                        self.ui_action.click_at(px, py)
                        break

                self.response_message = ("Unable to select `Microsoft Print to PDF`, "
                                         "ensure required package ins installed.")
                return False, inbound_documents

            self.ui_action.action("enter")

            for _ in range(self.default_retry):
                self.ui_action.sleep()
                current_window = manager.get_active_window_info()
                current_window_title = current_window.get("title")

                if "Save Print Output As" in current_window_title:
                    self.ui_action.write_text(text=current_doc_path, action="enter")
                    break

            file_saved = False
            for _ in range(self.default_retry):
                self.ui_action.sleep()
                current_window = manager.get_active_window_info()
                current_window_title = current_window.get("title")
                self.logging.info(f"[ATTACH Rx] Current Window: {current_window_title}")

                if current_window.get("geometry") == self.element_pos["kroll_window"]:
                    file_saved = True
                    break

                if "Confirm Save As" in current_window_title:
                    self.ui_action.action("y")

            doc_saved = False
            if file_saved:
                p = Path(current_doc_path)
                for i in range(self.default_retry):
                    try:
                        s1 = p.stat().st_size
                        self.logging.info(f"Saving document: {p} (size={s1} bytes, attempt={i + 1})")
                        if s1 > 0:
                            if s1 == p.stat().st_size:
                                doc_saved = True
                                self.logging.info(f"Saved document: {p} (size={s1} bytes, attempt={i + 1})")
                                break
                    except FileNotFoundError as e:
                        raise FileNotFoundError(e)

                    self.ui_action.sleep()

            if not doc_saved:
                self.response_message = "Document maybe too large, taking longer time to save!"
                return False, inbound_documents

            # If identical to previous inbound doc, delete and stop
            if inbound_documents:
                last_doc_path = inbound_documents[-1]
                self.logging.info(f"Document Size: {len(inbound_documents)}")
                self.logging.info(f"Last Document: {last_doc_path}")
                self.logging.info(f"Current Document: {current_doc_path}")

                sub_ok, content_match = self._compare_pdf(last_doc_path, current_doc_path)
                if not sub_ok:
                    self.response_message = content_match
                    return False, inbound_documents

                self.logging.info(f"Content Result: {content_match}")
                if content_match:
                    os.remove(current_doc_path)
                    self.logging.info(f"Last 2 PDF files are identical. Removed: {current_doc_path}")
                    return False, inbound_documents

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
            doc_visited += 1
            deleted_inbound_doc = False

            if created_work_item:
                if self.delete_inbound:

                    self.ui_action.action('delete')
                    file_deleted = False

                    for _ in range(self.default_retry):
                        self.ui_action.sleep()
                        current_window = manager.get_active_window_info()
                        current_window_title = current_window.get("title")
                        self.logging.info(f"[ATTACH Rx] Current Window: {current_window_title}")

                        if current_window.get("geometry") == self.element_pos["kroll_window"]:
                            continue

                        if "Are you sure?" in current_window_title:
                            self.ui_action.action("y")
                            file_deleted = True
                            break

                    if not file_deleted:
                        self.response_message = ("Error in deleting a document, "
                                                 "please retry again after closing pop up if any.")
                        return False, inbound_documents

                    deleted_inbound_doc = True
            else:
                start_point += 1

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

                if deleted_inbound_doc:
                    [self.ui_action.action("up") for _ in range(doc_visited)]
                    [self.ui_action.action("down") for _ in range(start_point)]
                    doc_visited = start_point

                continue

            self.response_message = "Unable to find upload inbound documents button again."
            return False, inbound_documents

        return True, inbound_documents

    # -------------------- Step 3 --------------------

    def _step3__create_work_item(self, doc_ix, document_path) -> bool:
        extracted_data = self._extract_document_data(document_path)
        medicines = extracted_data.get("Medicine-Details", [])
        if not medicines:
            self.logging.info(f"Inbound Document #{doc_ix} is not valid prescription.")
            return False

        document_full_name = os.path.split(document_path)[-1]
        document_folder = os.path.join(self.work_id_path, document_full_name)
        os.makedirs(document_folder, exist_ok=True)

        sample_path = os.path.join(document_folder, document_full_name)

        if not self.data_encrypted:
            # Unencrypted flow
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
                if not out_path.endswith(".enc"):
                    out_path += ".enc"
                print(out_path)
                b64 = name_to_blob.get(in_name, "")
                if not b64:
                    raise ValueError(f"Encryption API missing item for {in_name}")
                with open(out_path, "wb") as f:
                    f.write(base64.b64decode(b64))

            shutil.copyfile(extracted_path, prescription_path)

        self.logging.info(f"Inbound Document #{doc_ix} moved to work item.")
        return True

    @staticmethod
    def filter_controls_by_text(window_content, labels, check_visible=True, check_enabled=True, check_size=True,
                                partial_match=False):
        """
        Filter window_content for controls matching text labels.
        Returns dict mapping each label to its control record or None.

        Args:
            window_content: List of control dictionaries
            labels: List of text values to search for
            check_visible: If True, filter only visible controls
            check_enabled: If True, filter only enabled controls
            check_size: If True, filter only controls with valid size > 0
            partial_match: If True, use substring matching (label in text), else exact match

        Returns:
            Dict mapping each label to control record or None
        """
        if not labels:
            return {}

        # Build lookup: text_upper -> control
        text_map = {}
        for c in window_content:
            if check_visible and not c.get("is_visible"):
                continue

            if check_enabled and not c.get("is_enabled"):
                continue

            if check_size:
                size = c.get("size", [0, 0])
                if size[0] <= 0 or size[1] <= 0:
                    continue

            text = (c.get("text") or "").strip().upper()
            if text:
                text_map[text] = c

        # Map each label to its control record
        results = {}
        for label in labels:
            label_upper = label.upper()

            if partial_match:
                # Find first text containing the label
                control = None
                for text, c in text_map.items():
                    if label_upper in text:
                        control = c
                        break
                results[label] = control
            else:
                # Exact match
                results[label] = text_map.get(label_upper)

        return results

    @staticmethod
    def get_control_midpoint(control, window_origin=None):
        """
        Calculate midpoint coordinates for a control.

        Args:
            control: Control dict with 'coords' and 'size' keys
            window_origin: Optional (x, y) offset tuple

        Returns:
            Tuple (mid_x, mid_y) or None if invalid control
        """
        if not control:
            return None

        coords = control.get("coords")
        size = control.get("size")

        if not coords or not size:
            return None

        win_x, win_y = window_origin if window_origin else (0, 0)

        x, y = coords
        w, h = size

        mid_x = int(x + win_x + w / 2)
        mid_y = int(y + win_y + h / 2)

        return mid_x, mid_y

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

    def _find_words_positions(
            self, search_for: list, look_in_grids: list = None, right_node=0
    ) -> list:
        screenshot = self.ui_action.screenshot()
        ui_web_agent = UIAnalysis(screenshot, logger=self.logging)
        res = ui_web_agent.find_words_positions(search_for, right_node)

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

    def _on_which_screen(self):
        self.ui_action.sleep(1)

        screenshot = self.ui_action.screenshot()
        ui_web_agent = UIAnalysis(screenshot, logger=self.logging)
        screen_name = ui_web_agent.on_which_screen()

        return screen_name

    def _detect_green_or_red(
            self, img, coordinate, smin=80, vmin=60, green_deg_tol=22, red_deg_tol=16, expand_times=0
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

    def _return_response(self, return_type: str = "error") -> dict:

        error_details = {}
        if return_type == "error" and not isinstance(self.response_message, str):
            tb = traceback.format_exc()
            class_name = self.__class__.__name__
            func_name = traceback.extract_tb(self.response_message.__traceback__)[-1][2]
            error_details = {
                "error": str(self.response_message),
                "class": class_name,
                "function": func_name,
                "traceback": tb
            }

            self.logging.error(error_details)

        log_function = getattr(self.logging, return_type, None)
        log_function(self.response_message)
        self.logging.save_log(self.pharmacy_id)

        manager = WinSoftwareManager(keyword=SCRIPT_TITLE, logger=self.logging)
        manager.get_all_titles()
        full_screen = SCRIPT_TITLE == "NutraMate AI"
        manager.open_software(full_screen=full_screen)

        response = {
            return_type: self.response_message,
            "error_details": error_details
        }

        if return_type == "error":
            print(f"error: {self.response_message}")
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

    def _compare_pdf(self, pdf_path1, pdf_path2) -> tuple[bool, bool | str]:
        step_status = False
        ok1 = self.check_file(pdf_path1, "pdf1")
        ok2 = self.check_file(pdf_path2, "pdf2")
        if not (ok1 and ok2):
            raise FileNotFoundError("[ComparePDFs] One or both PDF inputs are missing or empty.")

        try:
            data = paddleocr_v3.pdf_compare_from_paths(pdf_path1, pdf_path2)
            if data.get("status") == "success":
                step_status = True
                docs_matched = bool(data.get("identical"))
            else:
                docs_matched = data.get("message", "Unknown API response")
        except Exception as exc:  # noqa: BLE001
            docs_matched = f"Exception calling compare API: {exc}"

        return step_status, docs_matched

    def _extract_document_data(self, file_path):
        try:
            if not self.check_file(file_path, "pdf1"):
                raise FileNotFoundError("[Extraction] PDF input is missing or empty.")

            resp = prescription_extraction.extract_prescription(
                self.session, self.pharmacy_id, self.llm_model_version, file_path
            )

            payload = resp.get("extracted", {}) or {}
            payload["PrescriptionId"] = resp.get("prescription_id", "")
            self.logging.info(f"[Extraction] Completed!")
            return payload
        except Exception as e:
            self.logging.error(f"[Extraction] Failed for {file_path}: {e}")
            return {}

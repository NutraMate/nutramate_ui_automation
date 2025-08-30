import os
import re
import sys
import copy
import yaml
import json
import time
import shutil
import base64
import pathlib
import tempfile
import requests
import traceback
import Levenshtein
import pyperclip

import numpy as np

from rapidfuzz import fuzz
from datetime import datetime
from contextlib import ExitStack
from collections import defaultdict

from .logger import Logger
from .ui_actions import UIAction
from .ui_analysis import UIAnalysis
from .win_software_controller import WinSoftwareManager
from .microservices import pharmacy_drugs, drug_forms

from . import SCRIPT_TITLE, DECRYPT_ENDPOINT

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_FLOW_CONFIG = os.path.join(
    BASE_DIR, "configs", "patient_prescription_uploader_flow.yml"
)

NON_ALPHA = re.compile(r'[^A-Za-z\s]')
NUMBER_RE = re.compile(r'\d+\.\d+|\d+|\.\d+')
DIGIT_CUT = re.compile(r'\d.*', flags=re.DOTALL)
LEADING_NON_DIGITS = re.compile(r'^\D*')


class KrollUploadPrescription:

    def __init__(self, prescription_folder: str, pharmacy_id: str, start_over: bool = True):

        prescription_logs_file = os.path.join(prescription_folder, "logs.log")
        prescription_flow_file = os.path.join(prescription_folder, "automation_flow_config.yml")
        prescription_data_file = os.path.join(prescription_folder, "prescription.json")
        self.prescription_path = os.path.join(prescription_folder, "sample.pdf")

        self.logging = Logger(prescription_logs_file)
        self.logging.info(f"Prescription Folder: {prescription_folder}")
        self.logging.info(f"Logs File: {prescription_logs_file}")
        self.logging.info(f"Start Over: {start_over}")
        self.pharmacy_id = pharmacy_id
        self.start_over = start_over
        self.copy_over_without_strength = True

        self.flow_config_path = prescription_flow_file
        self.automation_flow = self._load_flow_from_config(start_over)
        self.logging.info(f"Automation flow: {self.flow_config_path}")

        self.pr_data = self._collect_prescription_data(prescription_data_file)
        self.logging.info(f"Prescription data path: {prescription_data_file}")

        self.ui_action = UIAction(self.logging)

        self.kr_x, self.kr_y = 0, 0
        self.kr_w, self.kr_h = self.ui_action.screen_size

        self.patient_nursing = False
        self.patient_age = 20

        self.qty_pos = []
        self.default_retry = 10
        self.rx_comment = ""
        self.response_message: str | Exception = ""

    def execute(self) -> dict:
        try:
            process_start_time = time.time()
            self.logging.info("***** Starting Automation *****")

            # Step 1: Open Kroll software and collect window details
            self.logging.info("Step 1: Open Kroll software and collect window details.")
            step1_details = self.automation_flow["step_1"]
            opened_kroll = getattr(self, step1_details["action"], None)
            if not opened_kroll():
                return self._return_response(return_type="error")
            self.logging.info(f"Step 1 Completed! Opened Kroll")
            self.automation_flow["process_last_step"] = "loaded-kroll"

            # Step 2: Open patient profile
            self.logging.info("Step 2: Select patient and collect patient details.")
            step2_details = self.automation_flow["step_2"]
            if not step2_details["status"]:
                selected_patient = getattr(self, step2_details["action"], None)
                if not selected_patient():
                    return self._return_response(return_type="error")
                step2_details["status"] = True
                self._get_patient_details()
            self.logging.info(f"Step 2 completed successfully: Patient selected.")
            self.automation_flow["process_last_step"] = "selected-patient"

            # Step 3: Select doctor
            self.logging.info("Step 3: Selecting doctor")
            step3_details = self.automation_flow["step_3"]
            if not step3_details["status"]:
                selected_doctor = getattr(self, step3_details["action"], None)
                if not selected_doctor():
                    return self._return_response(return_type="error")
                step3_details["status"] = True
            self.logging.info(f"Step 3 completed successfully: Doctor selected.")
            self.automation_flow["process_last_step"] = "selected-doctor"

            # Step 4: Upload prescription
            rx_count = len(self.pr_data["Medicine-Details"])
            rx_count = str(rx_count)
            self.logging.info(f"Rx Count: {rx_count}")

            self.logging.info("Step 4: Uploading prescription")
            step4_details = self.automation_flow["step_4"]
            if not step4_details["status"]:
                uploaded_pres = getattr(self, step4_details["action"], None)
                if not uploaded_pres(rx_count):
                    return self._return_response(return_type="error")
                step4_details["status"] = True
            self.logging.info(f"Step 4 completed successfully: Uploaded prescription.")
            self.automation_flow["process_last_step"] = "uploaded-script-file"

            # Step 5: Iterate over drugs and update drug data
            def get_current_rx():
                current_screen = self._get_current_screen(looking_for=["drop_off"])
                if current_screen != "drop_off":
                    return None

                search_for_ = ["rx is"]
                result = self._find_words_positions(search_for_, right_node=1)

                value_text = ""
                for r_word in result:
                    if r_word["word"] == "rx is" and len(r_word["positions"]):
                        first_word = r_word["positions"][0]
                        first_value = first_word["pos_details"]
                        value_text = first_value["text"]

                        if "right_node" in first_word.keys():
                            if len(first_word["right_node"]["position"]):
                                value_text += f" {first_word["right_node"]["text"]}"

                        break

                current_rx = next((c for c in value_text if c.isdigit()), None)
                self.logging.info(f"Current Rx: {value_text} --- {current_rx}")

                return current_rx

            for drug_ix in range(0, len(self.pr_data["Medicine-Details"])):
                drug_key = f"drug_{drug_ix + 1}"
                if drug_key not in self.automation_flow["step_5"].keys():
                    drug_flow_format = copy.deepcopy(self.automation_flow["step_5"]["drug_1"])
                    drug_flow_format["index"] = drug_ix
                    drug_flow_format["status"] = False
                    self.automation_flow["step_5"][drug_key] = drug_flow_format

            curr_rx = None
            for _ in range(int(self.default_retry/2)):
                curr_rx = get_current_rx()
                if curr_rx:
                    break

            if not curr_rx:
                self.response_message = ("Unable to find the current prescription number. "
                                         "Please retry, and if the issue persists, contact support.")
                return self._return_response(return_type="error")

            self._capture_qty_pos()

            for drug_idx in range(int(curr_rx), int(rx_count)+1):
                drug_key = f"drug_{drug_idx}"
                self.logging.info(f"Uploading, Rx - {drug_key} details")

                step5_details = self.automation_flow["step_5"][drug_key]
                drug_data = self.pr_data["Medicine-Details"][step5_details["index"]]
                self.logging.info(f"Step 5: Selecting drug: {drug_data['BrandName']}")

                if not step5_details["status"]:
                    drug_updated = getattr(self, step5_details["action"], None)
                    if not drug_updated(drug_data):
                        return self._return_response(return_type="error")
                    step5_details["status"] = True
                self.logging.info(f"Step 5 completed successfully: Selected Drug -> {drug_data}.")
                del step5_details
            self.automation_flow["process_last_step"] = "selected-drugs"

            exit()

            # Step 6: Start Adjudication process
            jd_call = self.pr_data.get("Adjudication-Decision", "ignore").lower()
            self.ui_action.sleep(1)
            if jd_call != "ignore":

                search_for = [jd_call]
                look_in_grids = [4]
                search_result = self._find_words_positions(search_for, look_in_grids)

                jd_button_pos = []
                for word in search_result:
                    if word["word"] in jd_call and len(word["positions"]):
                        jd_button_pos = word["positions"][0]["pos_details"]["position"]
                        break

                if not len(jd_button_pos):
                    return self._return_response(f"Unable to find button {jd_call}", return_type="error")

                px, py = jd_button_pos
                px += self.kr_x
                py += self.kr_y

                # self.ui_action.move_cursor_at(px, py)
                self.ui_action.click_at(px, py)

                self.ui_action.sleep(1)

                search_for = ["are you sure?"]
                look_in_grids = [1]
                search_result = self._find_words_positions(search_for, look_in_grids)
                search_set = set(search_for)

                for w in search_result:
                    if w.get("word") in search_set and w.get("positions"):
                        message = f"A refill/copy to new todo item already exists for this Rx"
                        self.logging.info(message)
                        self.ui_action.action("left")
                        self.ui_action.action("space")
                        self.ui_action.sleep(1)

            process_end_time = time.time() - process_start_time
            self.logging.info(f"Process completed in {process_end_time} seconds.")
            self.automation_flow["doc_status"] = True
            self.automation_flow["process_last_step"] = "completed"

            return self._return_response("Process completed successfully.", return_type="info")
        except Exception as e:
            self.response_message = e
            return self._return_response(return_type="error")

    def _step1__open_kroll_window(self) -> bool:

        def _open_kroll():
            drugs_db = pharmacy_drugs.count_by_pharmacy(self.pharmacy_id)
            self.logging.info(f"Pharmacy ID: {self.pharmacy_id}")
            drugs_count = drugs_db.get("total", 0)
            self.logging.info(f"Total Drug Count: {drugs_count}")

            if not drugs_count:
                self.response_message = "No drug data found. Please upload to continue."
                return False

            self.logging.info(f"Active Drug Count: {drugs_db.get("active", 0)}")
            self.logging.info(f"In-Active Drug Count: {drugs_db.get("inactive", 0)}")

            manager = WinSoftwareManager(keyword="", logger=self.logging)

            sub_step_status, sub_step_message = manager.check_screen_settings()
            if not sub_step_status:
                self.response_message = sub_step_message
                return False

            apps = manager.get_all_titles()
            pattern = re.compile(r'^\d+-.*')
            filtered_apps = [app for app in apps if pattern.match(app)]
            self.logging.info(f"Filtered applications: {filtered_apps}")
            kroll_app = filtered_apps[0] if filtered_apps else None

            if not kroll_app:
                self.response_message = "Kroll not found. Please open the application."
                return False

            manager = WinSoftwareManager(keyword=kroll_app, logger=self.logging)

            try:
                hwnd = manager.open_software()
                manager.center_window(hwnd)
                (starting_coors, win_width, win_height) = manager.get_window_geometry(hwnd)

                self.kr_x, self.kr_y = starting_coors
                self.kr_w, self.kr_h = [win_width, win_height]

                self.ui_action.update_coors([self.kr_x, self.kr_y, self.kr_w, self.kr_h])
                self.logging.info(f"Kroll window coordinates: {((self.kr_x, self.kr_y), (self.kr_w, self.kr_h))}")
                return True
            except Exception:
                self.response_message = "Kroll found but failed to open. Please retry or contact support."
                return True

        kroll_status = _open_kroll()
        if not kroll_status:
            return False

        if self.start_over:
            for _ in range(3):
                self.ui_action.alt_hotkey("x")
                current_screen = self._get_current_screen(looking_for=["kroll_screen"], retry=2)
                if current_screen == "kroll_screen":
                    return True
                else:
                    _open_kroll()
        else:
            last_step = self.automation_flow["process_last_step"]
            if not last_step or last_step == "loaded-kroll":
                self.ui_action.alt_hotkey("x")
                current_screen = self._get_current_screen(looking_for=["kroll_screen"])
                if current_screen == "kroll_screen":
                    return True

            elif last_step == "selected-patient":
                current_screen = self._get_current_screen(looking_for=["drop_off"], action_cmd="f11")
                if current_screen == "drop_off":
                    return True

            elif last_step in ["selected-doctor", "uploaded-script-file", "selected-drugs"]:
                current_screen = self._get_current_screen(looking_for=["drop_off", "upload_prescription"])
                if current_screen == "upload_prescription":
                    search_for = ["cancel"]
                    look_in_grids = [2]
                    search_result = self._find_words_positions(search_for, look_in_grids)

                    cancel_button = []
                    for word in search_result:
                        if word["word"] in "cancel" and len(word["positions"]):
                            cancel_button = word["positions"][0]["pos_details"]["position"]
                            break

                    if not len(cancel_button):
                        self.response_message = "Unable to cancel the upload scan. Please stop it manually."
                        return False

                    px, py = cancel_button
                    px += self.kr_x
                    py += self.kr_y

                    self.ui_action.click_at(px, py)

                self.ui_action.action("f11")
                current_screen = self._get_current_screen(looking_for=["drop_off"])
                if current_screen == "drop_off":
                    return True

            elif last_step in ["selected-drugs", "completed"]:
                self.response_message = "Prescription details have already been updated."

        return False

    def _step2__open_patient_profile(self) -> bool:

        patient_found = False

        # search patient using phn
        patient_phn = self.pr_data["Patient-Details"]["PHN"]
        if len(patient_phn):
            self.ui_action.write_text(text=patient_phn)
            self.ui_action.action(action="f3")

            current_screen = self._get_current_screen(looking_for=["patient_profile", "patient_search_list"])
            if current_screen == "patient_profile":
                self.logging.info("Found patient using PHN.")
                patient_found = True

        patient_name = ""
        if not patient_found:
            # search patient using name and dob
            self.ui_action.alt_hotkey("x")

            f_name = self.pr_data["Patient-Details"]["First-Name"].lower()
            l_name = self.pr_data["Patient-Details"]["Last-Name"].lower()
            first_part = f_name[:2] if len(f_name) > 2 else f_name
            last_part = l_name[:3] if len(l_name) > 3 else l_name
            patient_name = f"{last_part},{first_part}"

            self.ui_action.write_text(text=patient_name)
            self.ui_action.action(action="f3")

            current_screen = self._get_current_screen(looking_for=["patient_profile", "patient_search_list"])
            if current_screen == "patient_profile":
                self.logging.info("Found patient directly using patient name and dob")
                patient_found = True

            elif current_screen == "patient_search_list":

                table_of = "patient"
                record_available = self._check_records_availabiltiy(table_of)

                if record_available:
                    dob = self.pr_data["Patient-Details"]["DOB"].lower()
                    search_record = {
                        "Last Name": l_name,
                        "First Name": f_name,
                        "Birth": dob
                    }

                    record_pos, step_message = self._extract_table_data(table_of, search_record)

                    if len(record_pos):
                        px, py = record_pos
                        self.ui_action.double_click_at(px, py)

                        current_screen = self._get_current_screen(looking_for=["patient_profile"])
                        if current_screen == "patient_profile":
                            patient_found = True

        if patient_found:
            self._handle_pop_ups(search_for=["ok"], look_in_grids=[3, 4])
            return True

        error_message = f"No patient found with PHN '{patient_phn}'."
        error_message += f" Also, no match found for '{patient_name}'"
        self.response_message = error_message
        return False

    def _get_patient_details(self) -> None:

        # collecting patient details
        search_for = ["ward", "birthdate"]
        look_in_grids = [1, 2, 3]
        search_result = self._find_words_positions(search_for, look_in_grids, right_node=1)

        # check if patient is in nursing or not and patient's age
        for word in search_result:
            if word["word"] == "ward" and len(word["positions"]):
                self.patient_nursing = True

            if word["word"] == "birthdate" and len(word["positions"]):
                birth_date_pos = word["positions"][0]["pos_details"]["position"]
                if birth_date_pos:
                    cx, cy, cxx, cyy = word["positions"][0]["pos_details"]["coordinate"]
                    cw_half = cxx - cx
                    px = int(cxx + cw_half)
                    _, py = birth_date_pos
                    px += self.kr_x
                    py += self.kr_y

                    for _ in range(self.default_retry):
                        try:
                            self.ui_action.double_click_at(px, py)
                            self.ui_action.sleep(0.01)
                            self.ui_action.ctrl_hotkey("c")
                            dob_d = pyperclip.paste()

                            self.ui_action.sleep(0.01)
                            self.ui_action.action("right")
                            self.ui_action.ctrl_hotkey("c")
                            dob_m = pyperclip.paste()

                            self.ui_action.sleep(0.01)
                            self.ui_action.action("right")
                            self.ui_action.ctrl_hotkey("c")
                            dob_y = pyperclip.paste()

                            dob = f"{dob_d}/{dob_m}/{dob_y}"

                            self.logging.info(f"DOB: {dob}")

                            dob_date = datetime.strptime(dob, "%d/%m/%Y").date()
                            today = datetime.today().date()

                            # Calculate age
                            self.patient_age = today.year - dob_date.year - (
                                    (today.month, today.day) < (dob_date.month, dob_date.day)
                            )
                            break
                        except ValueError:
                            pass

        self.logging.info(f"Patient is in Nursing Home: {self.patient_nursing}")
        self.logging.info(f"Patient Age: {self.patient_age}")

    def _step3__select_doctor(self) -> bool:

        doctor_found = False

        self.ui_action.action("f11")

        f_name = self.pr_data["Doctor-Details"]["First-Name"].lower()
        l_name = self.pr_data["Doctor-Details"]["Last-Name"].lower()
        first_part = f_name[:2] if len(f_name) > 2 else f_name
        last_part = l_name[:3] if len(l_name) > 3 else l_name

        doctor_name = f"{last_part},{first_part}"

        self.ui_action.ctrl_hotkey("o")
        self.ui_action.ctrl_hotkey("a")
        self.ui_action.action("backspace")
        self.ui_action.write_text(text=doctor_name, action="enter")

        current_screen = self._get_current_screen(looking_for=["drop_off", "doctor_search_list"])

        if current_screen == "drop_off":
            doctor_found = True
        elif current_screen == "doctor_search_list":
            table_of = "doctor"
            record_available = self._check_records_availabiltiy(table_of)

            if record_available:
                phone = self.pr_data["Doctor-Details"]["First-Name"].lower()
                address = self.pr_data["Doctor-Details"]["First-Name"].lower()
                search_record = {
                    "Last Name": l_name,
                    "First Name": f_name,
                    "City": phone,
                    "Phone": address
                }

                record_pos, step_message = self._extract_table_data(table_of, search_record)

                if len(record_pos):
                    px, py = record_pos
                    self.ui_action.double_click_at(px, py)
                    doctor_found = True

        if doctor_found:
            self._handle_pop_ups(search_for=["ok"], look_in_grids=[3, 4])

            for _ in range(self.default_retry):
                self.ui_action.action("f11")

                current_screen = self._get_current_screen(looking_for=["drop_off"], retry=1)
                if current_screen == "drop_off":
                    self.logging.info("Found doctor using doctor details from search list.")
                    return True
                else:
                    self._handle_pop_ups(search_for=["ok"], look_in_grids=[3, 4])

        error_message = f"No doctor match found for '{doctor_name}'"
        self.response_message = error_message
        return False

    def _step4__upload_prescription(self, rx_count: str = "0") -> bool:

        search_for = ["scan script image", "import script image"]
        look_in_grids = [1, 3]
        search_result = self._find_words_positions(search_for, look_in_grids)

        upload_button = []
        for word in search_result:
            if word["word"] in search_for and len(word["positions"]):
                upload_button = word["positions"][0]["pos_details"]["position"]
                break

        if not len(upload_button):
            search_for = ["don't use this image"]
            look_in_grids = [3]
            search_result = self._find_words_positions(search_for, look_in_grids)

            for word in search_result:
                if word["word"] in search_for and len(word["positions"]):
                    return True

            self.response_message = "Upload script button not found. Retry or contact support if issue persists."
            return False

        self.logging.info(f"Found upload script button @ {upload_button}")
        px, py = upload_button
        px += self.kr_x
        py += self.kr_y
        self.ui_action.click_at(px, py)

        current_screen = self._get_current_screen(looking_for=["upload_prescription", "select_prescription"])
        if current_screen in ["upload_prescription", "select_prescription"]:

            select_prescription_screen = True if current_screen == "select_prescription" else False

            if not select_prescription_screen:
                for _ in range(10):
                    self.ui_action.ctrl_hotkey("l")
                    self.ui_action.sleep(1)

                    search_for = ["from other file"]
                    look_in_grids = [1]
                    search_result = self._find_words_positions(search_for, look_in_grids)

                    button_status = False
                    for word in search_result:
                        if word["word"] in search_for and len(word["positions"]):
                            button_status = True
                            break

                    if not button_status:
                        self._handle_pop_ups(search_for=["cancel", "ok"], look_in_grids=[3, 4], timeout=15)
                        continue
                    else:
                        self.ui_action.action("o")
                        current_screen = self._get_current_screen(looking_for=["select_prescription"])
                        if current_screen:
                            select_prescription_screen = True

                        break

            if select_prescription_screen:
                prescription_added = self._write_prescription_path()

                if prescription_added:
                    rx_count_flag = False
                    for _ in range(self.default_retry*2):
                        if rx_count_flag:
                            break

                        self.ui_action.sleep(1)
                        search_for = ["# of rxs on page"]
                        search_result = self._find_words_positions(search_for, right_node=1)

                        for word in search_result:
                            if word["word"] in search_for and len(word["positions"]):
                                first_word = word["positions"][0]
                                first_value = first_word["pos_details"]
                                value_text = first_value["text"]

                                if "right_node" in first_word.keys():
                                    if len(first_word["right_node"]["position"]):
                                        value_text += f" {first_word["right_node"]["text"]}"

                                self.logging.info(f"Updating # of Rx: {value_text} --- {rx_count}")
                                if rx_count not in value_text:

                                    _, py = word["positions"][0]["pos_details"]["position"]
                                    px = word["positions"][0]["pos_details"]["coordinate"][2]
                                    px += self.kr_x
                                    py += self.kr_y

                                    self.ui_action.click_at(px, py)
                                    self.ui_action.ctrl_hotkey("a")
                                    self.ui_action.write_text(text=f"{rx_count}")
                                    self.ui_action.shift_hotkey("tab")
                                else:
                                    rx_count_flag = True

                    if not rx_count_flag:
                        self.response_message = ("Unable to update prescription count on the page. "
                                                 "Please try again, and if the issue persists, contact support.")
                        return False

                    for _ in range(3):
                        self.ui_action.shift_hotkey("tab")
                    self.ui_action.ctrl_hotkey("a")
                    self.ui_action.action("backspace")

                    self.ui_action.ctrl_hotkey("s")
                    return True

        self.response_message = ("Unable to upload the prescription file. "
                                 "Please try again, and if the issue persists, contact support.")
        return False

    def _write_prescription_path(self):
        enc_prescription_path = f"{self.prescription_path}.enc"
        if os.path.exists(enc_prescription_path):
            encrypted_pdf_path = pathlib.Path(enc_prescription_path).expanduser()

            with ExitStack() as stack:
                # Build list-style payload (even for a single file), like encrypt_files.py
                fobj = stack.enter_context(encrypted_pdf_path.open("rb"))
                files_payload = [
                    ("files", (encrypted_pdf_path.name, fobj, "application/octet-stream"))
                ]

                # Post list, expect list back: [{"filename": "...", "decrypted": "<base64>"}]
                resp = requests.post(DECRYPT_ENDPOINT, files=files_payload, timeout=60)
                resp.raise_for_status()
                resp_data = resp.json()

                if not isinstance(resp_data, list) or not resp_data:
                    raise ValueError("Decryption API returned an unexpected payload (expected non-empty list).")

                # Try to find the matching item by filename; fallback to first item
                item = next(
                    (it for it in resp_data if it.get("filename") == encrypted_pdf_path.name),
                    resp_data[0],
                )

                decrypted_b64 = item.get("decrypted")
                if not decrypted_b64:
                    raise ValueError("Decryption API item missing 'decrypted' base64 payload.")

                # Write the decoded PDF to a temp file (cleaned up when the stack exits)
                tmp_fd, tmp_path = tempfile.mkstemp(suffix=".pdf")
                stack.callback(os.unlink, tmp_path)
                with os.fdopen(tmp_fd, "wb") as tmp_pdf:
                    tmp_pdf.write(base64.b64decode(decrypted_b64))

                # Use the decrypted file path in the UI
                self.ui_action.write_text(text=tmp_path, action="enter")

                current_screen = self._get_current_screen(looking_for=["upload_prescription"])
                if current_screen == "upload_prescription":
                    return True
        else:
            self.ui_action.write_text(text=self.prescription_path, action="enter")
            current_screen = self._get_current_screen(looking_for=["upload_prescription"])
            if current_screen == "upload_prescription":
                return True

        return False

    def _step5__select_rx(self, rx_data: dict) -> bool:
        current_screen = self._get_current_screen(looking_for=["drop_off"], action_cmd="f11", repeat_action=True)

        if current_screen != "drop_off":
            self.response_message = ("Not on the Drop Off screen. "
                                     "Please retry, and if the issue persists, contact support.")
            return False

        # if drug already select remove it
        search_for = ["don't add"]
        look_in_grids = [4]
        search_result = self._find_words_positions(search_for, look_in_grids)

        for word in search_result:
            if word["word"] == "don't add" and len(word["positions"]):
                px, py = word["positions"][0]["pos_details"]["position"]
                px += self.kr_x
                py += self.kr_y

                self.ui_action.click_at(px, py)
                self.ui_action.sleep(1)

        # select existed rx
        sub_step_status, sub_step_message, existed_rx, existed_rx_db = self._select_existed_rx(rx_data)
        if not sub_step_status:
            return sub_step_status, sub_step_message
        self.logging.info(f"Existed RX: {existed_rx}")
        exit()

        # check for RX already copied
        search_for = ["a refill/copy to new todo item already exists for this rx"]
        look_in_grids = [1, 2]
        search_result = self._find_words_positions(search_for, look_in_grids)
        search_set = set(search_for)

        for w in search_result:
            if w.get("word") in search_set and w.get("positions"):
                step_status = False
                step_message = f"{rx_data['BrandName']} - A refill/copy to new todo item already exists for this Rx"
                self.ui_action.action("space")
                self.logging.info(step_message)

                return step_status, step_message

        if existed_rx:
            doc_similarity = 0.00
            if "Doctor" in existed_rx:
                existed_doctor = existed_rx["Doctor"]

                f_name = self.pr_data["Doctor-Details"]["First-Name"]
                l_name = self.pr_data["Doctor-Details"]["Last-Name"]

                doc_name = f"{l_name},{f_name}"
                doc_similarity = self._words_similarity(existed_doctor, doc_name, "Doctor")

            if doc_similarity < 0.50:
                self._step3__select_doctor()

        # select new rx
        sub_step_status, sub_step_message, pack_size = self._select_rx(rx_data, existed_rx, existed_rx_db)
        if not sub_step_status:
            return sub_step_status, sub_step_message

        # update rx usage
        sub_step_status, sub_step_message = self._rx_usage_update(rx_data, pack_size, existed_rx)
        if not sub_step_status:
            return sub_step_status, sub_step_message

        # save rx
        self.ui_action.ctrl_hotkey("d")
        self.ui_action.ctrl_hotkey("s")
        self.ui_action.sleep(1)

        step_status = True
        return step_status, ""

    def _select_rx(self, rx_data: dict, existed_rx: dict = None, existed_rx_db: dict = None) -> tuple[bool, str, float]:
        step_status = False
        step_message = ""

        drop_off_screen = False
        rx_inactive = False

        # S1. Choose SelectBy
        select_type_get = rx_data.get("SelectBy", "regular").lower()
        if "priority" in select_type_get:
            select_type = "priority"
        elif "brand" in select_type_get:
            select_type = "brand"
        elif "generic" in select_type_get:
            select_type = "generic"
        else:
            select_type = "regular"

        self.logging.info(f"SelectBy Selected `{select_type_get}`, using operation: {select_type}")

        # S2. Check if drug change is required - either strength or form is different
        new_drug_db = {}
        existed_drug_info = {}

        existed_drug_din = existed_rx.get("DIN", "")
        if existed_drug_din:    # if existed_rx available
            change_drug = False if select_type == "regular" else True

            # collect current drug profile data
            existed_drug_info = self._get_drug_profile_data()

            # check if drug form has been changed
            existed_drug_form = existed_drug_info["form"]
            rx_form = rx_data.get("Form", "")
            similar_form = False
            if rx_form:
                result = drug_forms.resolve_drug_form(rx_form)
                rx_standard_form, rx_form_score = result.standard_form, result.score
                self.logging.info(f"Found Standard Form: `{rx_standard_form}` for `{rx_form}`")
                form_similarity = self._words_similarity(existed_drug_form, rx_standard_form, "Form")
                if form_similarity > 0.5:
                    similar_form = True
            else:
                rx_standard_form = rx_form

            # check if strength
            existed_rx_strength = existed_drug_info["strength"]
            rx_strength = rx_data.get("Strength", "").replace(" ", "").lower()
            rx_strength = rx_strength.replace("-", "/")
            strength_similarity = self._words_similarity(existed_rx_strength, rx_strength, "Strength")
            similar_strength = True if strength_similarity > 0.8 else False

            # drug change required because strength or form is different
            if similar_strength and similar_form:
                step_status = True
                drop_off_screen = True
            else:
                change_drug = True
                if existed_rx_db:
                    rx_form = rx_standard_form.split("(")[0].strip()
                    new_drug_name = f"{existed_rx_db.get('brand_name')} {rx_strength} {rx_form}"
                    self.logging.info(f"Searching new drug using: {new_drug_name}")
                    pharmacy_drug_db = pharmacy_drugs.search_by_drug(self.pharmacy_id, new_drug_name)
                    self.logging.info(f"Found drugs: {pharmacy_drug_db}")

                    if pharmacy_drug_db:
                        existed_pack_size = existed_rx_db.get("pack_size")

                        # Step 1: Filter by similarity > 0.85
                        filtered = [item for item in pharmacy_drug_db if item['similarity'] > 0.85]

                        # Step 2: Find match by existed_pack_size
                        match = next((item for item in filtered if item['pack_size'] == existed_pack_size), None)

                        # Step 3: Fallback to first filtered item if no match found
                        new_drug_db = match if match else (filtered[0] if filtered else None)
        else:
            change_drug = True

        self.logging.info(f"New Drug Needed?: {change_drug}")
        self.logging.info(f"Copy-over Rx: {existed_rx}")
        self.logging.info(f"New Drug from DB: {new_drug_db}")

        # S3. Select new drug if required also based on substitution allowed or not
        drug_changed_to_new = False
        substitution_allowed = rx_data.get("SubstitutionAllowed", True)
        if change_drug:     # drug search needed
            rx_strength = self._first_numeric(rx_data.get("Strength", ""))
            if substitution_allowed:
                if select_type == "regular" and new_drug_db:
                    rx_search = new_drug_db.get("din", "")
                else:   # in all case of select_type (Priority, Generic, Brand) will go here
                    select_type = "priority" if select_type == "regular" else select_type
                    rx_name = self._first_word(rx_data.get("GenericName", ""), full_text=True)
                    rx_search = f"{rx_name},{rx_strength}"
            else:
                rx_name = rx_data.get("BrandName", "")
                rx_search = f"{rx_name},{rx_strength}"

            step_status, step_message, drop_off_screen, rx_inactive = self._search_rx(
                rx_search, rx_data, existed_rx_db, substitution_allowed
            )

            if step_status:
                drug_changed_to_new = True
                self.logging.info(f"Searched Rx using: {rx_search}")
            else:
                return step_status, step_message, 0

        if not drop_off_screen:
            drop_off_error = (f"Something went wrong; not on the drop-off screen. Try again. "
                              f"If it still occurs, contact support.")
            self.logging.error(drop_off_error)
            return step_status, drop_off_error, 0

        # S4 Check if there is any pop up for select already generic
        search_for = ["select an option", "product is available"]
        look_in_grids = [1, 2]
        search_result = self._find_words_positions(search_for, look_in_grids)
        search_set = set(search_for)

        for w in search_result:
            if w.get("word") in search_set and w.get("positions"):
                self.ui_action.action("c")
                self.ui_action.sleep(1)
                break

        # S5. Look for generic equivalent only is a drug has been selected and substitution allowed
        if step_status and substitution_allowed:
            step_status, step_message = self._select_alternative_drug(select_type, rx_inactive)
            self.logging.info(f"Alternative drug selection status: {step_status} ({step_message})")
            self.ui_action.sleep(1)

            current_screen = self._get_current_screen(looking_for=["drop_off", "alt_drug_list"])
            if step_status and current_screen == "drop_off":
                pass
            else:
                self.logging.info(f"Unable to find drug in generic equivalent for "
                                  f"SearchBy {rx_data.get("SelectBy").upper()}")
                self.ui_action.action("esc")
                self.ui_action.sleep(1)
                step_status = True

        # S5.1 Check if there is any pop up for select already generic
        search_for = ["select an option", "product is available"]
        look_in_grids = [1, 2]
        search_result = self._find_words_positions(search_for, look_in_grids)
        search_set = set(search_for)

        for w in search_result:
            if w.get("word") in search_set and w.get("positions"):
                self.ui_action.action("c")
                self.ui_action.sleep(1)
                break

        # S6. Collect final selected drug profile data and check it
        if existed_drug_info and not drug_changed_to_new:
            selected_drug_info = existed_drug_info
        else:
            selected_drug_info = self._get_drug_profile_data()

        pack_size = 0
        dispense_in_pack_size = rx_data.get("Disp_In_Pack_Size", False)
        if dispense_in_pack_size:
            pack_size = selected_drug_info["pack_size"]

        drug_info_key = {
            "BrandName": "drug_name",
            "GenericName": "generic_name",
            "Strength": "strength",
            "Form": "form",
            "Route": "route"
        }

        similarity_scores = {}
        for key in drug_info_key:
            if rx_data.get(key, ""):
                similarity_scores[key] = self._words_similarity(
                    rx_data.get(key, ""), selected_drug_info[drug_info_key[key]], key
                )

        # Define weights
        weights = {
            "BrandName": 0.30,  # 30%
            "GenericName": 0.25,  # 25%
            "Strength": 0.25,  # 25%
            "Form": 0.15,  # 15%
            "Route": 0.05  # 5%
        }

        # Compute weighted average considering only available keys
        num = 0.0
        den = 0.0

        for key, weight in weights.items():
            if key in similarity_scores:  # only include if available
                num += similarity_scores[key] * weight
                den += weight

        weighted_avg = num / den if den > 0 else 0.0
        self.logging.info(f"Weighted Average: {format(weighted_avg, '.2f')}")

        if weighted_avg < 0.3:
            step_status = False
            step_message = (f"Unable to process this prescription, "
                            f"selected drug for `{rx_data['BrandName']}` might be incorrect."
                            f"Please update drug details correctly.")

        return step_status, step_message, pack_size

    def _get_drug_profile_data(self):

        drug_profile_data = {}

        self.ui_action.ctrl_hotkey("d")
        self.ui_action.action("enter")

        current_screen = self._get_current_screen(looking_for=["drop_off", "drug_search_list", "drug_profile"])

        if current_screen not in ["drug_profile"]:
            self.logging.info(f"Unable to open drug profile")
            return drug_profile_data

        self._handle_pop_ups(search_for=["ok"], look_in_grids=[3, 4])

        self.ui_action.copy()
        drug_name = pyperclip.paste()
        self.logging.info(f"Drug Name: {drug_name}")

        self.ui_action.action("tab")
        self.ui_action.copy()
        generic_name = pyperclip.paste()
        self.logging.info(f"Generic Name: {generic_name}")

        din_pos = []
        pack_size = 0

        search_for = ["din", "pack size"]
        look_in_grids = [1, 3]
        search_result = self._find_words_positions(search_for, look_in_grids, right_node=1)

        for word in search_result:
            if word["word"] == "din" and len(word["positions"]):
                din_pos = word["positions"][0]["pos_details"]["position"]

            if word["word"] == "pack size" and len(word["positions"]):
                first_value = word["positions"][0]
                if "right_node" in first_value.keys():
                    if len(first_value["right_node"]["position"]):
                        pack_size_text = first_value["right_node"]["text"]
                        match = re.search(r"[-+]?\d*\.?\d+", pack_size_text)

                        if match:
                            pack_size = match.group()
                            break

        if din_pos:
            px, py = din_pos
            px += self.kr_x
            py += self.kr_y

            self.ui_action.click_at(px, py)
        else:
            [self.ui_action.action("tab") for _ in range(16)]

        self.ui_action.sleep(1)
        [self.ui_action.action("tab") for _ in range(2)]
        self.ui_action.copy()
        strength = pyperclip.paste()
        self.logging.info(f"Drug Strength: {strength}")

        [self.ui_action.action("tab") for _ in range(4)]
        self.ui_action.copy()
        form = pyperclip.paste()
        self.logging.info(f"Drug Form: {form}")

        self.ui_action.action("tab")
        self.ui_action.copy()
        route = pyperclip.paste()
        self.logging.info(f"Drug Route: {route}")

        self.logging.info(f"Drug Pack Size: {pack_size}")

        drug_profile_data = {
            "drug_name": drug_name,
            "generic_name": generic_name,
            "strength": strength,
            "form": form,
            "route": route,
            "pack_size": pack_size
        }

        self.ui_action.action("f11")
        current_screen = self._get_current_screen(looking_for=["drop_off"])
        if current_screen == "drop_off":
            return drug_profile_data

        return drug_profile_data

    def _search_rx(self, search_string: str, rx_data: dict, existed_rx_db: dict, substitution_allowed: bool):

        error_message = f"No RX available for '{search_string}', please update right record in form."
        rx_found = False
        rx_inactive = False

        self.ui_action.ctrl_hotkey("d")
        self.ui_action.ctrl_hotkey("a")
        self.ui_action.action("backspace")

        self.ui_action.write_text(text=search_string, action="enter")
        self.ui_action.sleep(1)

        current_screen = self._get_current_screen(looking_for=["drop_off", "drug_search_list", "drug_profile"])

        if current_screen in ["drop_off", "drug_profile"]:
            self.logging.info(f"Found RX directly - {search_string}.")
            rx_found = True
        elif current_screen == "drug_search_list":



            def _advance_search_with_form(raw_form):
                form_result = drug_forms.resolve_drug_form(raw_form)
                standard_form, rx_form_sc = form_result.standard_form, form_result.score
                self.logging.info(f"Found Standard Form: `{standard_form}` ({rx_form_sc}) for `{raw_form}`")
                if rx_form_sc > 0.7:
                    self.ui_action.ctrl_hotkey("a")
                    self.ui_action.shift_hotkey("tab")
                    [self.ui_action.action("up") for _ in range(2)]
                    [self.ui_action.action("tab") for _ in range(5)]
                    self.ui_action.write_text(standard_form)
                    [self.ui_action.action("enter") for _ in range(2)]

                    return standard_form

                return ""

            standard_rx_form = ""
            # check if initial table has records
            records_available = _check_records_availabiltiy()
            # if records_available:
            #     if rx_data.get("Form", ""):
            #         # if rx form is available try to do advance search
            #         standard_rx_form = _advance_search_with_form(rx_data.get("Form"))
            #         self.ui_action.sleep(1)
            #         records_available = _check_records_availabiltiy()
            #
            #         # after advance search if no record available back to normal search
            #         if not records_available:
            #             self.ui_action.ctrl_hotkey("a")
            #             self.ui_action.action("enter")
            #             self.ui_action.sleep(1)
            #             records_available = _check_records_availabiltiy()

            # if still no record found look for in-active one
            if not records_available:
                self.ui_action.sleep(1)
                self.ui_action.ctrl_hotkey("a")
                self.ui_action.action("enter")
                rx_inactive = True

            records_available = _check_records_availabiltiy()

            if records_available:
                self.ui_action.sleep(2)
                table_of = "drug"
                search_for = {}
                rt_params = {}
                table_data = {}

                for _ in range(self.default_retry):
                    screenshot = self.ui_action.screenshot()
                    ui_web_agent = UIAnalysis(screenshot, logger=self.logging)
                    res = ui_web_agent.extract_table_data(table_of, search_for, rt_params)

                    table_data = res.get("table_data", {}).get("data", {})
                    if table_data.get("table_data", {}):
                        break

                if table_data:
                    # collect details of new drug asked for
                    if existed_rx_db and substitution_allowed:
                        new_rx_generic = existed_rx_db.get("generic_name")
                        new_rx_brand = existed_rx_db.get("brand_name")
                    else:
                        new_rx_generic = rx_data.get("GenericName", "")
                        new_rx_brand = rx_data.get("BrandName", "")

                    new_rx_strength = rx_data.get("Strength", "").replace("-", "/")
                    new_rx_form = rx_data["Form"] if not standard_rx_form else standard_rx_form

                    new_rx = {
                        "generic_name": new_rx_generic,
                        "brand_name": new_rx_brand,
                        "strength": new_rx_strength,
                        "form": new_rx_form
                    }

                    self.logging.info(f"Looking for Drug (in table): {new_rx}")

                    asked_drug = new_rx_brand if not substitution_allowed else new_rx_generic
                    asked_drug += f" {new_rx_strength} {new_rx_form}"

                    # analyzing table data
                    table_records = table_data.get("table_data")
                    table_drugs_db = {}
                    table_drugs_similarity = {}
                    self.logging.info("Collecting Table Records:")
                    for rec in table_records:
                        rec = str(rec)
                        drug_db = pharmacy_drugs.get_by_din(self.pharmacy_id, table_records[rec]["DIN"])
                        table_drugs_db[rec] = drug_db[0] if drug_db else {
                            "brand_name": table_records[rec]["BrandName"],
                            "generic_name": table_records[rec]["GenericName"]
                        }
                        table_drugs_db[rec]["strength"] = table_records[rec]["Strength"]

                        result = drug_forms.resolve_drug_form(table_records[rec]["Form"])
                        table_drugs_db[rec]["form"], rx_form_score = result.standard_form, result.score

                        if not substitution_allowed:
                            table_drug = table_drugs_db[rec]["brand_name"]
                        else:
                            table_drug = table_drugs_db[rec]["generic_name"]

                        table_drug += f" {table_drugs_db[rec]["strength"]} {table_drugs_db[rec]["form"]}"

                        table_drugs_similarity[rec] = self._words_similarity(
                            table_drug, asked_drug, "TableDrug"
                        )

                        # table_drugs_similarity[rec] = {
                        #     "strength": self._words_similarity(
                        #         table_drugs_db[rec]["strength"], new_rx["strength"], "TableStrength"
                        #     ),
                        #     "form": self._words_similarity(
                        #         table_drugs_db[rec]["form"], new_rx["form"], "TableForm"
                        #     )
                        # }
                        #
                        # if not substitution_allowed:
                        #     table_drugs_similarity[rec]["brand"] = self._words_similarity(
                        #         table_drugs_db[rec]["brand_name"], new_rx["brand_name"], "TableBrand"
                        #     )
                        # else:
                        #     table_drugs_similarity[rec]["generic"] = self._words_similarity(
                        #         table_drugs_db[rec]["generic_name"], new_rx["generic_name"], "TableGeneric"
                        #     )

                        self.logging.info(f"OCR #{int(rec) + 1}: {table_records[rec]}")
                        self.logging.info(f"Actual #{int(rec) + 1}: {table_drugs_db[rec]}")

                    self.logging.info(f"Drug Table Similarity: {table_drugs_similarity}")

                    best_record_key = max(table_drugs_similarity, key=table_drugs_similarity.get)
                    record_score = table_drugs_similarity[best_record_key]
                    self.logging.info(f"Record #{int(best_record_key)+1} with similarity {record_score}")

                    # Step 3: select record which is most matched
                    if record_score > 0.0:  # 0.8
                        best_record = table_records[best_record_key]
                        self.logging.info(f"Found matched record @ {best_record_key}")
                        self.logging.info(f"Matched record @ {best_record}")

                        table_coors = table_data.get("table_cells")
                        best_record_pos = table_coors[best_record_key]
                        self.logging.info(f"Matched record coordinates @ {best_record_pos}")

                        x_s, y_s = [], []
                        for key in best_record_pos:
                            x, y, w, h = best_record_pos[key]
                            x += self.kr_x
                            y += self.kr_y
                            x_s.append(x)
                            y_mean = np.mean([y, y + h]).astype(int)
                            y_s.append(y_mean)

                        record_pos = [int(np.mean(x_s)), int(np.mean(y_s))]
                        self.logging.info(f"Record Position: {record_pos}")

                        px, py = record_pos
                        self.ui_action.double_click_at(px, py)
                        self.logging.info(f"Found RX using RX details from search list.")
                        rx_found = True
                    else:
                        error_message = (f"Unable to find any matching record for "
                                         f"{str(new_rx).replace(":", "=")}")

        drop_off_screen = False
        loop_count = 0
        while not drop_off_screen:
            loop_count += 1
            self.ui_action.action("f11")
            current_screen = self._get_current_screen(looking_for=["drop_off", "drug_profile"])
            if current_screen == "drug_profile":
                self._handle_pop_ups(search_for=["ok"], look_in_grids=[3, 4])
            elif current_screen == "drop_off":
                drop_off_screen = True

            if loop_count == 3:
                break

        return rx_found, error_message, drop_off_screen, rx_inactive

    def _select_alternative_drug(self, search_method, rx_inactive) -> tuple[bool, str]:

        def _get_top_on_hand():
            self.ui_action.top_of_list()
            self.ui_action.action(['down'] * 7)

            num_of_scroll = 0
            alt_drugs_data = []

            table_of = "generic_equivalent"
            search_for = {}
            rt_params = {}

            last_screenshot = None
            for _ in range(10):

                screenshot = self.ui_action.screenshot()

                if last_screenshot is not None:
                    last_screenshot_array = np.asarray(last_screenshot)[..., :3]
                    screenshot_array = np.asarray(screenshot)[..., :3]

                    h = last_screenshot_array.shape[0] // 2
                    a_lower = last_screenshot_array[h:]
                    b_lower = screenshot_array[h:]

                    equal_pixels = np.all(a_lower == b_lower, axis=2)
                    similarity = equal_pixels.mean()

                    self.logging.info(f"Screens Similarity: {similarity}")

                    if similarity >= 0.99:
                        break
                    else:
                        num_of_scroll += 1

                    self.logging.info(f"Scroll #{num_of_scroll}")

                self.ui_action.action(['down'] * 8)

                ui_web_agent = UIAnalysis(screenshot, logger=self.logging)
                res = ui_web_agent.extract_table_data(table_of, search_for, rt_params)

                rec_pos = []
                rec_on_hand = 0
                if "table_data" in res:
                    table_data = res["table_data"]

                    if "data" in table_data:
                        data = table_data["data"]
                        if "search_result" in data:
                            search_result = data["search_result"]
                            record = search_result["record"]
                            coors = search_result["coors"]

                            x_s, y_s = [], []
                            for key in coors:
                                x, y, w, h = coors[key]
                                x += self.kr_x
                                y += self.kr_y
                                x_s.append(x)
                                y_mean = np.mean([y, y + h]).astype(int)
                                y_s.append(y_mean)

                            rec_pos = [int(np.mean(x_s)), int(np.mean(y_s))]
                            rec_on_hand = int(record["On Hand"])

                            self.logging.info(f"Found Record: {record}")
                            self.logging.info(f"Coordinates: {coors}")
                            self.logging.info(f"Record Pos: {rec_pos}")

                alt_drugs_data.append({
                    "scroll_num": num_of_scroll,
                    "on_hand": rec_on_hand,
                    "rec_pos": rec_pos
                })

                last_screenshot = copy.copy(screenshot)

            self.ui_action.top_of_list()
            self.logging.info(f"Num of Time Scrolled: {num_of_scroll}")

            return alt_drugs_data

        def _get_top_priority():
            def to_int(s) -> int:
                if s is None:
                    return 0
                s = str(s).replace(",", "").strip()
                m = re.search(r"-?\d+", s)
                return int(m.group()) if m else 0

            def to_float(s) -> float:
                if s is None:
                    return 0.0
                s = str(s).replace(",", "").strip()
                m = re.search(r"-?\d+(?:\.\d+)?", s)
                return float(m.group()) if m else 0.0

            def pick_max_on_hand(rows: dict):
                # keep only records where Pri is a positive integer (1,2,3,...)
                filtered = [rec for rec in rows.values() if to_int(rec.get("Pri", "")) > 0]
                best = max(filtered, key=lambda r: to_float(r.get("On Hand", ""))) if filtered else None
                if not best:
                    return filtered, None

                # cast Pri -> int, On Hand -> float (return a casted copy)
                best_cast = copy.deepcopy(best)
                best_cast["Pri"] = to_int(best_cast.get("Pri", ""))
                best_cast["On Hand"] = to_float(best_cast.get("On Hand", ""))

                return filtered, best_cast

            self.ui_action.top_of_list()

            table_of = "generic_equivalent"
            search_for = {}
            rt_params = {}

            screenshot = self.ui_action.screenshot()

            ui_web_agent = UIAnalysis(screenshot, logger=self.logging)
            res = ui_web_agent.extract_table_data(table_of, search_for, rt_params)

            filtered_records = []
            record_with_max_on_hand = {}

            data = res.get("table_data", {}).get("data", {})
            if data.get("table_data", {}):
                filtered_records, record_with_max_on_hand = pick_max_on_hand(data["table_data"])

                if record_with_max_on_hand:
                    def normalize(d):
                        return {k: str(v) for k, v in d.items()}

                    tmp_rc = normalize(record_with_max_on_hand)

                    for rec in data["table_data"]:
                        if normalize(data["table_data"][rec]) == tmp_rc:
                            coors = data["table_cells"][str(rec)]

                            x_s, y_s = [], []
                            for key in coors:
                                x, y, w, h = coors[key]
                                x += self.kr_x
                                y += self.kr_y
                                x_s.append(x)
                                y_mean = np.mean([y, y + h]).astype(int)
                                y_s.append(y_mean)

                            rec_pos = [int(np.mean(x_s)), int(np.mean(y_s))]

                            self.logging.info(f"Found Record: {record_with_max_on_hand}")
                            self.logging.info(f"Coordinates: {coors}")
                            self.logging.info(f"Record Pos: {rec_pos}")

                            p_x, p_y = rec_pos
                            self.ui_action.click_at(p_x, p_y)
                            self.ui_action.action("enter")
                            break

            self.logging.info(f"Priority Filtered count: {len(filtered_records)}")
            self.logging.info(f"Priority Max On Hand record: {record_with_max_on_hand}")

            return filtered_records, record_with_max_on_hand

        step_status = True
        step_message = ""

        self.logging.info(f"Selecting alternative drug using `{rx_inactive}`")
        current_rx_on_hand = self._get_rx_on_hand()

        selected_top_on_hand = True
        alt_data_available = True
        if rx_inactive or str(current_rx_on_hand) == "0":
            selected_top_on_hand = False
            self.ui_action.alt_hotkey("g")
            self.ui_action.sleep(1)

            current_screen = self._get_current_screen(looking_for=["alt_drug_list"])
            if current_screen == "alt_drug_list":
                top_on_hands = _get_top_on_hand()

                if len(top_on_hands):
                    sorted_alt_drugs = sorted(top_on_hands, key=lambda r: r["on_hand"], reverse=True)
                    self.logging.info(f"Alternative Drug References, {sorted_alt_drugs}")

                    top_on_hand = sorted_alt_drugs[0]
                    if int(top_on_hand["scroll_num"]):
                        self.ui_action.action(['down'] * 7)

                    for _ in range(int(top_on_hand["scroll_num"])):
                        self.ui_action.action(['down'] * 8)

                    self.ui_action.sleep(1)
                    record_pos = top_on_hand["rec_pos"]

                    if len(record_pos):
                        px, py = record_pos
                        self.ui_action.click_at(px, py)
                        self.ui_action.action("enter")

                        selected_top_on_hand = True
                    else:
                        alt_data_available = False

        self.logging.info(f"Selected Highest On Hand Status: {selected_top_on_hand}")
        if not alt_data_available:
            return step_status, step_message

        if search_method == "priority":
            self.ui_action.alt_hotkey("g")

            current_screen = self._get_current_screen(looking_for=["alt_drug_list"])
            if current_screen == "alt_drug_list":
                _, priority_record = _get_top_priority()
                if priority_record:
                    if priority_record["On Hand"]:
                        self.logging.info("Selected Priority Drug")
                        step_status = True
                        return step_status, ""

        elif search_method == "brand":
            self.ui_action.alt_hotkey("g")

            current_screen = self._get_current_screen(looking_for=["alt_drug_list"])
            if current_screen == "alt_drug_list":
                self.ui_action.bottom_of_list()
                self.ui_action.action("enter")

                step_status = True
                return step_status, ""

        return step_status, step_message

    def _get_rx_on_hand(self) -> float:
        on_hand = 0
        current_screen = self._get_current_screen(looking_for=["drop_off"])
        if current_screen == "drop_off":

            search_for = ["onhand"]
            look_in_grids = [2]
            search_result = self._find_words_positions(search_for, look_in_grids, right_node=1)

            for word in search_result:
                if word["word"] == "onhand" and len(word["positions"]):
                    first_value = word["positions"][0]
                    if "right_node" in first_value.keys():
                        if len(first_value["right_node"]["position"]):
                            on_hand_text = first_value["right_node"]["text"]
                            on_hand_text = on_hand_text.replace(",", "")
                            # Extract number (int or float, optional negative)
                            match = re.search(r"-?\d+(?:\.\d+)?", on_hand_text)
                            if match:
                                on_hand = float(match.group())

            if on_hand:
                self.logging.info(f"Found OnHand: {on_hand}")
            else:
                self.logging.info(f"Unable find OnHand")

        return on_hand

    def _select_existed_rx(self, rx_data: dict) -> tuple[bool, dict, dict]:
        current_drug = {}
        current_drug_db = {}

        self.ui_action.action("f3")
        self.ui_action.sleep(1)
        current_screen = self._get_current_screen(looking_for=["patient_profile"])
        if current_screen == "patient_profile":
            self._handle_pop_ups(search_for=["ok"], look_in_grids=[3, 4])

            rx_name = f"{rx_data["GenericName"]}"
            rx_strength = f"{rx_data["Strength"]}".replace(" ", "")

            rx_status = rx_data.get("Status", "Not-Found")
            self.logging.info(f"Rx Status: {rx_status}")

            filtered_with_strength = False
            if rx_status == "Not-Found":
                filter_rxs_with = self._first_word(rx_name)
            elif self.copy_over_without_strength:
                filter_rxs_with = rx_name
            else:
                filtered_with_strength = True
                filter_rxs_with = f"{rx_name} {rx_strength}"

            def _get_patient_filtered_rxs(rx_search) -> tuple[bool, dict]:
                self.ui_action.shift_hotkey("f3")
                self.ui_action.alt_hotkey("o")
                self.ui_action.action("f")

                self.logging.info(f"Filtering All Rxs using: {rx_search}")
                self.ui_action.write_text(text=rx_search)

                for _ in range(2):
                    self.ui_action.action("tab")
                self.ui_action.action("space")
                self.ui_action.sleep(1)

                table_of, p_search_for, rt_params = "patient_drug", {}, {}

                screenshot = self.ui_action.screenshot()
                ui_web_agent = UIAnalysis(screenshot, logger=self.logging)
                res = ui_web_agent.extract_table_data(table_of, p_search_for, rt_params)

                table_status = res.get("table_data", {}).get("status", "failed")
                table_data = res.get("table_data", {}).get("data", {})

                return table_status, table_data

            patient_rxs_status, patient_rxs = _get_patient_filtered_rxs(filter_rxs_with)
            if not patient_rxs_status:
                self.response_message = ("Please check the columns in the patient profile Rxs. "
                                         "Unable to extract tabular data.")

                return False, current_drug, current_drug_db

            if patient_rxs:
                records = [patient_rxs["table_data"][key] for key in patient_rxs["table_data"]]
                self.logging.info(f"Filtered Rxs Count: {len(records)}")

                unique_records = []
                seen_dins = set()

                for record in records:
                    din = record["DIN"]
                    if din not in seen_dins:
                        unique_records.append(record)
                        seen_dins.add(din)

                self.logging.info(f"Unique Rxs Count: {len(unique_records)}")
                self.logging.info(f"Unique Rxs: {unique_records}")

                unique_db_records = []
                for record in unique_records:
                    drug_db = pharmacy_drugs.get_by_din(self.pharmacy_id, record["DIN"])
                    drug_db = drug_db[0] if drug_db else {}
                    if drug_db:
                        c_drug_name = drug_db.get("drug")
                        _, cd_strength, cd_form = self.split_drug_string(c_drug_name)

                        if not drug_db.get("strength", ""):
                            drug_db["strength"] = cd_strength

                        if not drug_db.get("form", ""):
                            drug_db["form"] = cd_form
                        else:
                            drug_db["form"] = re.match(r"^\w+", drug_db["form"]).group()

                        self.logging.info(f"Found DB info using {record["DIN"]}: {drug_db}")
                        unique_db_records.append(drug_db)
                    else:
                        self.logging.info(f"Not-Found DB info using {record["DIN"]}")

                self.logging.info(f"Unique Rxs Count: {len(unique_db_records)}")
                self.logging.info(f"Unique Rxs DB: {unique_db_records}")

                def group_drugs(items, copy_over_without_strength: bool = False):
                    """
                    Groups records by:
                      1) form (lowercased)
                      2) generic_name (lowercased) OR generic_name+strength (both lowercased)
                         depending on copy_over_without_strength.
                    Returns a nested dict: {form: {inner_key: [records...]}}
                    """
                    groups = defaultdict(lambda: defaultdict(list))

                    for rec in items:
                        form = str(rec.get("form", "")).strip().lower()
                        generic = str(rec.get("generic_name", "")).strip().lower()
                        strength = str(rec.get("strength", "")).strip().lower()

                        inner_key = generic if not copy_over_without_strength else f"{generic} {strength}".strip()
                        groups[form][inner_key].append(rec)

                    # convert nested defaultdicts to plain dicts
                    return {form: dict(inner) for form, inner in groups.items()}

                if not (filtered_with_strength or self.copy_over_without_strength):
                    self.logging.info("Grouping by Generic & Strength as requested, "
                                      "but unable to filter with this combination.")
                    patient_rxs_groups = group_drugs(unique_db_records, copy_over_without_strength=True)
                else:
                    patient_rxs_groups = group_drugs(unique_db_records, copy_over_without_strength=False)

                self.logging.info(f"Filtered Rxs Grouping: {patient_rxs_groups}")

                # check form similarity
                asked_form = rx_data.get("Form", "")
                if asked_form:
                    rxs_forms_similarity = [
                        {uq_rx_form: self._words_similarity(uq_rx_form, asked_form, "Form", "partial")}
                        for uq_rx_form in patient_rxs_groups.keys()
                    ]
                    self.logging.info(f"Unique Forms Similarities: {rxs_forms_similarity}")
                    closet_form = max(
                        ((k, v) for d in rxs_forms_similarity for k, v in d.items()), key=lambda x: x[1]
                    )[0]
                else:
                    closet_form = list(patient_rxs_groups.keys())[0]

                self.logging.info(f"Proceeding with Form: {closet_form}")
                exit()


                copied_drug_similarity = self._words_similarity(
                    record["Status"], "copied", "Rx Copied?", "partial"
                )


                asked_drug = f"{rx_data['GenericName']} {rx_data['Strength']}".strip()
                similarity_scores = {}
                for record in unique_records:
                    drug_db = pharmacy_drugs.get_by_din(self.pharmacy_id, record["DIN"])
                    if drug_db:
                        record = drug_db[0]


                        rc_din = record.get("din")
                        rc_generic = f"{record.get("generic_name")} {cd_strength}"
                    else:
                        rc_din = record.get("DIN")
                        rc_generic = record.get("GenericName")

                    similarity_scores[rc_din] = self._words_similarity(
                        rc_generic, asked_drug, "Drugs Generic Name"
                    )

                self.logging.info(f"Unique Records Similarity: {similarity_scores}")

                # round to nearest 0.05
                rounded = {
                    k: round(v / 0.05) * 0.05
                    for k, v in similarity_scores.items()
                }

                # sort by scores descending
                sorted_items = sorted(rounded.items(), key=lambda x: x[1], reverse=True)
                self.logging.info(f"Unique Records Round-Off Similarity: {similarity_scores}")

                # pick first key (din) and score
                select_din, select_din_score = sorted_items[0]
                self.logging.info(f"Select row with DIN: {select_din} | Score ({select_din_score})")

                if select_din_score > 0.70:
                    row_num = 0
                    for record in records:
                        if str(record["DIN"]) == str(select_din):
                            current_drug = record
                            break
                        row_num += 1

                    self.logging.info(f"Select row number: {row_num}")
                    self.logging.info(f"Found Record: {current_drug}")

                    drug_db = pharmacy_drugs.get_by_din(self.pharmacy_id, current_drug["DIN"])
                    if drug_db:
                        current_drug_db = drug_db[0]

                    self.logging.info(f"Current Drug DB: {current_drug_db}")

                    copy_over = True
                    n_form = rx_data.get("Form", "")
                    if current_drug_db and n_form:
                        c_drug_name = current_drug_db.get("drug")
                        cd_name, cd_strength, cd_form = self.split_drug_string(c_drug_name)

                        form_similarity = self._words_similarity(cd_form, n_form, "Form", "partial")
                        if form_similarity < 0.5:
                            copy_over = False

                    if copy_over:
                        for _ in range(row_num):
                            self.ui_action.action("down")

                        self.ui_action.action("y")

        self.logging.info(f"Patient Drug Screen: {step_message}")

        self.ui_action.action("f11")
        current_screen = self._get_current_screen(looking_for=["drop_off"], retry=1)
        if current_screen == "drop_off":

            search_for = ["select an option", "product is available"]
            look_in_grids = [1, 2]
            search_result = self._find_words_positions(search_for, look_in_grids)
            search_set = set(search_for)

            for w in search_result:
                if w.get("word") in search_set and w.get("positions"):
                    self.ui_action.action("c")
                    self.ui_action.sleep(1)
                    break

            step_status = True
            return step_status, step_message, current_drug, current_drug_db

        step_message = "something went wrong, please contact support"

        return step_status, step_message, current_drug, current_drug_db

    def split_drug_string(self, drug_str: str):
        drug_str = re.sub(r"\s+", " ", drug_str.strip())
        parts = drug_str.split()

        d_form = ""
        d_strength = ""

        # Step 1: check if last part is FORM (all caps)
        if parts and parts[-1].isupper():
            d_form = parts.pop()

        # Step 2: check if last remaining part is STRENGTH (starts with digit)
        if parts and parts[-1][0].isdigit():
            d_strength = parts.pop()

        # Step 3: remaining is NAME
        d_name = " ".join(parts).strip()

        self.logging.info(f"Split Drug: {drug_str} -> [{d_name}], [{d_strength}], [{d_form}]")

        return d_name, d_strength, d_form

    def _rx_usage_update(self, rx_data: dict, pack_size: float, existed_rx: dict) -> tuple[bool, str]:
        step_status = False
        step_message = ""

        # ---------- 1. Add SIG Instruction in Kroll ----------
        sig = "1T" if not len(rx_data["Sig-Instruction"]) else rx_data["Sig-Instruction"]
        if self.patient_age is not False and self.patient_age <= 14:
            sig = sig.replace("TAKE", "GIVE")

        self.logging.info(f"SIG: {sig}")
        self.ui_action.ctrl_hotkey("d")
        self.ui_action.action("tab")
        self.ui_action.ctrl_hotkey("a")
        self.ui_action.write_text(text=sig, interval=0.03)

        current_screen = self._get_current_screen(looking_for=["drop_off"])
        if current_screen != "drop_off":
            return step_status, "after sig something went wrong"

        # ---------- 2. Collect Quantity, Refills and Days ----------
        if rx_data.get("Disp_In_Pack_Size", False) and pack_size:
            new_disp_qty = float(rx_data["Quantity"]) / float(pack_size)
            if new_disp_qty % 1 == 0:
                new_disp_qty = max(1, int(new_disp_qty))
            else:
                new_disp_qty = int(float(new_disp_qty)) + 1

            self.logging.info(f"Old Disp QTY: {rx_data["Quantity"]}")
            quantity = format(new_disp_qty * float(pack_size), ".2f")
        else:
            quantity = rx_data["Quantity"]

        qty = str(quantity)
        refills = str(rx_data["Refills"])
        days = str(rx_data["Days"])

        self.logging.info(f"DISP QTY: {qty}")
        self.logging.info(f"Refills: {refills}")
        self.logging.info(f"Days: {days}")

        # ---------- 2.1. Update Quantity, Refills and Days for Nursing  ----------
        if self.patient_nursing and not rx_data["Disp_In_Pack_Size"]:

            frequency = rx_data.get("Frequency", 1)
            if not frequency:
                frequency = 1
            self.logging.info(f"[Nursing] Frequency: {frequency}")

            dosage = rx_data.get("Dosage", 1)
            if not dosage:
                dosage = 1
            self.logging.info(f"[Nursing] Dosage: {dosage}")

            try:
                bubble_pack_days = int(re.sub(r'[^0-9]', '', str(existed_rx.get("Days", "28"))))
            except (TypeError, ValueError):
                bubble_pack_days = 28

            if int(qty) >= bubble_pack_days:
                qty = bubble_pack_days * (frequency * dosage)

            if int(days) >= bubble_pack_days:
                days_mod = int(days) // bubble_pack_days
                refills = days_mod - 1

                days = str(bubble_pack_days)
                if existed_rx:
                    if "Y" in existed_rx["U"].upper():
                        days = str(bubble_pack_days)

            self.logging.info(f"[Nursing] DISP QTY: {qty}")
            self.logging.info(f"[Nursing] Refills: {refills}")
            self.logging.info(f"[Nursing] Days: {days}")

        # ---------- 2.2. Add Quantity, Refills and Days in Kroll  ----------
        if len(self.qty_pos):
            px, py = self.qty_pos
            self.ui_action.click_at(px, py)
        else:
            self.ui_action.action("tab")

        self.ui_action.ctrl_hotkey("a")
        self.ui_action.write_text(text=qty)

        self.ui_action.action("tab")
        self.ui_action.ctrl_hotkey("a")
        self.ui_action.write_text(text=refills)

        self.ui_action.action("tab")
        self.ui_action.ctrl_hotkey("a")
        self.ui_action.write_text(text=days)

        # ---------- 3. Collect Rx-Status and Add in Kroll  ----------
        rx_status = rx_data.get("Rx-Status", "auto").lower()
        if rx_status == "auto":
            rx_status = "fill"
            if existed_rx:
                if "Due" in existed_rx:
                    self.logging.info(f"Existed Rx Due: {existed_rx["Due"]}")
                    if str(existed_rx["Due"].replace(" ", "")) and "-" not in str(existed_rx["Due"]):
                        rx_status = "unfill"

        self.logging.info(f"Rx Status: {rx_status}")

        self.ui_action.action("tab")
        self.ui_action.action("tab")
        for char in rx_status:
            self.ui_action.action(char)

        self.ui_action.action("tab")
        self.ui_action.action("tab")
        self.ui_action.write_text("Rx filled by AI")

        step_status = True
        self.ui_action.sleep(1)

        return step_status, step_message

    def _capture_qty_pos(self):

        refill_pos = []
        disp_info_xx = None

        search_for = ["disp qty", "refills"]
        look_in_grids = [4]
        search_result = self._find_words_positions(search_for, look_in_grids, right_node=1)

        for word in search_result:
            if word["word"] == "refills" and len(word["positions"]):
                if len(word["positions"]):
                    _, py = word["positions"][0]["pos_details"]["position"]
                    px = self.kr_x + word["positions"][0]["pos_details"]["coordinate"][0]
                    py += self.kr_y
                    refill_pos = [px, py]

                    self.logging.info(f"Refill Position: {refill_pos}")

            if word["word"] == "disp qty" in search_for and len(word["positions"]):
                if len(word["positions"]):
                    disp_info_xx = self.kr_x + word["positions"][0]["pos_details"]["coordinate"][2]

                    self.logging.info(f"Disp Qty MaxX: {disp_info_xx}")

        if len(refill_pos) and disp_info_xx:
            px, py = refill_pos
            px = (px + disp_info_xx) // 2
            self.logging.info(f"Qty Position: {(px, py)}")
            self.qty_pos = [px, py]

    def _handle_pop_ups(self, search_for: list, look_in_grids: list, timeout: float = 10, sleep: float = 1) -> None:

        start_time = time.time()
        while True:
            self.ui_action.sleep(sleep)
            search_result = self._find_words_positions(search_for, look_in_grids)

            if not len(search_result):
                break

            no_pop_up = True
            for word in search_result:
                for key in search_for:
                    if word["word"] == key and len(word["positions"]):
                        no_pop_up = False
                        px, py = word["positions"][0]["pos_details"]["position"]
                        px += self.kr_x
                        py += self.kr_y

                        self.ui_action.click_at(px, py)

            if no_pop_up:
                break

            time_threshold = time.time() - start_time
            if time_threshold > timeout:
                break

    def _check_records_availabiltiy(self, table_name):
        search_for_r = ["no records found"]
        search_result_r = self._find_words_positions(search_for_r)

        records_status = True
        for rc_word in search_result_r:
            if rc_word["word"] in search_for_r and len(rc_word["positions"]):
                rc_text = rc_word["positions"][0]["pos_details"]["text"]
                if "no" in rc_text:
                    records_status = False

        self.logging.info(f"Record Status {table_name}: {records_status}")
        return records_status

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

    def _extract_table_data(self, table_of: str, search_for: dict) -> tuple[list, str]:
        rt_params = {}

        screenshot = self.ui_action.screenshot()
        ui_web_agent = UIAnalysis(screenshot, logger=self.logging)
        res = ui_web_agent.extract_table_data(table_of, search_for, rt_params)

        rec_pos = []
        res_msg = ""
        if "table_data" in res:
            table_data = res["table_data"]
            res_msg = table_data["message"]

            if "data" in table_data:
                data = table_data["data"]
                if "search_result" in data:
                    search_result = data["search_result"]
                    record = search_result["record"]
                    coors = search_result["coors"]

                    x_s, y_s = [], []
                    for key in coors:
                        x, y, w, h = coors[key]
                        x += self.kr_x
                        y += self.kr_y
                        x_s.append(x)
                        y_mean = np.mean([y, y + h]).astype(int)
                        y_s.append(y_mean)

                    rec_pos = [int(np.mean(x_s)), int(np.mean(y_s))]

                    self.logging.info(f"Found Record: {record}")
                    self.logging.info(f"Coordinates: {coors}")
                    self.logging.info(f"Record Pos: {rec_pos}")

        return rec_pos, res_msg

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
        log_function(str | Exception)
        self._save_flow_to_config()
        self.logging.save_log()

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

    def _collect_prescription_data(self, prescription_path: str) -> dict:

        enc_prescription_path = f"{prescription_path}.enc"

        if os.path.exists(enc_prescription_path):
            encrypted_path = pathlib.Path(enc_prescription_path).expanduser()

            with ExitStack() as stack:
                # ① Open encrypted file
                enc_file = stack.enter_context(encrypted_path.open("rb"))

                # ② Post to batch endpoint exactly like decrypt_files.py (field name "files")
                #    Even for a single file, the API returns a list of result objects.
                files_payload = [("files", (encrypted_path.name, enc_file, "application/octet-stream"))]
                resp = requests.post(
                    DECRYPT_ENDPOINT,
                    files=files_payload,
                    timeout=60,
                )
                resp.raise_for_status()

                results = resp.json()
                if not isinstance(results, list) or not results:
                    raise ValueError("Decryption API returned unexpected payload (not a non-empty list).")

                item = results[0]
                filename = item.get("filename")
                if "error" in item:
                    raise RuntimeError(f"Decryption failed for {filename or encrypted_path.name}: {item.get('error')}")

                b64blob = item.get("decrypted")
                if not b64blob:
                    raise ValueError(
                        f"Decryption API response missing 'decrypted' for {filename or encrypted_path.name}.")

                # ③ Write decoded bytes to a temp file (mirrors your original temp-file flow)
                raw_bytes = base64.b64decode(b64blob)
                temp_fd, temp_path = tempfile.mkstemp(suffix=".json")
                stack.callback(os.unlink, temp_path)  # ensure deletion after use
                with os.fdopen(temp_fd, "wb") as tmp_out:
                    tmp_out.write(raw_bytes)

                # ④ Load JSON
                with open(temp_path, "r", encoding="utf-8") as jf:
                    data = json.load(jf)

                self.logging.info(
                    f"Prescription data decrypted & loaded successfully from {filename or encrypted_path.name}.")
                return data

        # Fallback: not encrypted — load directly
        with open(prescription_path, "r", encoding="utf-8") as json_file:
            data = json.load(json_file)
            self.logging.info("Prescription data loaded successfully.")
            return data

    def _load_flow_from_config(self, start_over: bool) -> dict:

        flow_config_path = self.flow_config_path
        if start_over and os.path.exists(flow_config_path):
            os.remove(flow_config_path)
            self.logging.info(f"Starting automation from beginning based on request.")

        if not os.path.exists(flow_config_path):
            self.logging.info(f"Creating new automation flow configuration.")
            shutil.copy(DEFAULT_FLOW_CONFIG, flow_config_path)
        else:
            self.logging.info(f"Loading existing automation flow configuration.")

        with open(flow_config_path) as yml_file:
            config = yaml.safe_load(yml_file)
            self.logging.info(f"Automation flow loaded successfully.")

            return config

    def _save_flow_to_config(self) -> None:

        with open(self.flow_config_path, "w") as yml_file:
            yaml.dump(self.automation_flow, yml_file)
            self.logging.info(f"Configuration updated and saved @ {self.flow_config_path}")

    @staticmethod
    def _first_word(text: str, full_text: bool = False) -> str:
        t = text.upper().strip()

        # 1) Strip leading symbol if the very first char is non-alpha (original rule)
        if t and NON_ALPHA.match(t[0]):
            # keep after the first symbol; if a 2nd symbol exists and comes later, stop before it
            m2 = NON_ALPHA.search(t, 1)
            segment = t[1:m2.start()] if m2 and m2.start() > 1 else t[1:]
            return segment.strip() if full_text else (segment.strip().split()[0] if segment.strip() else '')

        # 2) If we have an UPPERCASE prefix followed by a hyphen (e.g., APO-*, SANDOZ-*),
        #    treat it as a tag and keep what's after it.
        m_hy = re.match(r'^([A-Z]+)-(.+)$', t)
        if m_hy:
            rhs = m_hy.group(2).strip()
            return rhs if full_text else (rhs.split()[0] if rhs else '')

        # 3) Otherwise, normal case:
        #    - full_text=True → keep the whole string
        #    - full_text=False → keep before the first non-alpha (numbers/punct)
        if full_text:
            return t

        m1 = NON_ALPHA.search(t)
        segment = t[:m1.start()] if m1 else t
        token = segment.strip().split()[0] if segment.strip() else ''
        return token

    @staticmethod
    def _first_numeric(text: str) -> str:
        """
        Return the first numeric value (int or float) exactly as written.

        • The ‘number’ is everything from the first digit / leading dot
          up to—but *not including*—the first character that is neither
          a digit nor a dot.
        • If no number exists, return the empty string ''.
        """
        m = NUMBER_RE.search(text)
        return m.group(0) if m else ''

    def _words_similarity(self, word1: str, word2: str, operation: str, method: str = "full") -> float:
        word1 = re.sub(r"\s+", " ", str(word1).lower().strip())
        word2 = re.sub(r"\s+", " ", str(word2).lower().strip())

        if method == "full":
            similarity_score = Levenshtein.ratio(word1, word2)
        else:
            similarity_score = fuzz.partial_ratio(word1, word2) / 100

        self.logging.info(f"{operation} Similarity: {similarity_score} ({word1} || {word2})")

        return similarity_score

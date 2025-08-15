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

import numpy as np

from contextlib import ExitStack
from typing import Any, Dict, Optional

from .logger import Logger
from .ui_actions import UIAction
from .ui_analysis import UIAnalysis
from .win_software_controller import WinSoftwareManager
from .microservices import pharmacy_drugs

from . import SCRIPT_TITLE, DECRYPT_ENDPOINT, DRUG_SEARCH_ENDPOINT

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
        self.logging.info(f"Pharmacy ID: {pharmacy_id}")
        self.logging.info(f"Start Over: {start_over}")
        self.pharmacy_id = pharmacy_id
        self.start_over = start_over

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

    def execute(self) -> dict:
        try:
            process_start_time = time.time()
            self.logging.info("***** Starting Automation *****")

            # Step 1: Open Kroll software and collect window details
            self.logging.info("Step 1: Open Kroll software and collect window details.")
            step1_details = self.automation_flow["step_1"]
            method = getattr(self, step1_details["action"], None)
            step_status, step_message = method()
            if not step_status:
                return self._return_response(step_message, return_type="error")
            self.logging.info(f"Step 1 Completed! {step1_details['message']}")
            self.automation_flow["process_last_step"] = "loaded-kroll"

            # Step 2: Open patient profile
            self.logging.info("Step 2: Select and open patient's profile and collect patient details.")
            step2_details = self.automation_flow["step_2"]
            if not step2_details["status"]:
                method = getattr(self, step2_details["action"], None)
                step_status, step_message = method()
                if not step_status:
                    return self._return_response(step_message, return_type="error")
                step2_details["status"] = True
                self._get_patient_details()
            self.logging.info(f"Step 2 Completed! {step2_details['message']}")
            self.automation_flow["process_last_step"] = "selected-patient"

            # Step 3: Select doctor
            self.logging.info("Step 3: Select doctor")
            step3_details = self.automation_flow["step_3"]
            if not step3_details["status"]:
                method = getattr(self, step3_details["action"], None)
                step_status, step_message = method()
                if not step_status:
                    return self._return_response(step_message, return_type="error")
                step3_details["status"] = True
            self.logging.info(f"Step 3 Completed! {step3_details['message']}")
            self.automation_flow["process_last_step"] = "selected-doctor"

            # Step 4: Upload prescription
            rx_count = len(self.pr_data["Medicine-Details"])
            rx_count = str(rx_count)
            self.logging.info(f"Rx Count: {rx_count}")

            self.logging.info("Step 4: Upload prescription")
            step4_details = self.automation_flow["step_4"]
            if not step4_details["status"]:
                method = getattr(self, step4_details["action"], None)
                step_status, step_message = method(rx_count)
                if not step_status:
                    return self._return_response(step_message, return_type="error")
                step4_details["status"] = True
            self.logging.info(f"Step 4 Completed! {step4_details['message']}")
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
            for _ in range(2):
                curr_rx = get_current_rx()
                if curr_rx:
                    break

            if not curr_rx:
                step_message = "Unable to find current Rx Number."
                return self._return_response(step_message, return_type="error")

            self._capture_qty_pos()

            for drug_idx in range(int(curr_rx), int(rx_count)+1):
                drug_key = f"drug_{drug_idx}"
                self.logging.info(f"Uploading, Rx - {drug_key} details")

                step5_details = self.automation_flow["step_5"][drug_key]
                drug_data = self.pr_data["Medicine-Details"][step5_details["index"]]
                self.logging.info(f"Step 5: Selecting drug: {drug_data['BrandName']}")

                if not step5_details["status"]:
                    method = getattr(self, step5_details["action"], None)
                    step_status, step_message = method(drug_data)
                    if not step_status:
                        return self._return_response(step_message, return_type="error")
                    step5_details["status"] = True
                self.logging.info(f"Step 5 Completed! {step5_details['message']}")
                del step5_details
            self.automation_flow["process_last_step"] = "selected-drugs"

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
            return self._return_response(e, return_type="error")

    def _step1__open_kroll_window(self) -> tuple[bool, str]:
        def _open_kroll():
            drugs_db = pharmacy_drugs.count_by_pharmacy(self.pharmacy_id)
            drugs_count = drugs_db.get("count", 0)
            self.logging.info(f"Number of drugs available in database for pharmacy {self.pharmacy_id}: {drugs_count}")

            if not drugs_count:
                return False, "No data found in drug database for this Pharmacy, please upload drug data."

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

        if self.start_over:
            for _ in range(3):
                self.ui_action.alt_hotkey("x")
                current_screen = self._get_current_screen(looking_for=["kroll_screen"], retry=2)
                if current_screen == "kroll_screen":
                    step_status = True
                    return step_status, ""
                else:
                    _open_kroll()
        else:
            last_step = self.automation_flow["process_last_step"]
            if not last_step or last_step == "loaded-kroll":
                self.ui_action.alt_hotkey("x")
                current_screen = self._get_current_screen(looking_for=["kroll_screen"])
                if current_screen == "kroll_screen":
                    step_status = True
                    return step_status, ""

            elif last_step == "selected-patient":
                current_screen = self._get_current_screen(looking_for=["drop_off"], action_cmd="f11")
                if current_screen == "drop_off":
                    step_status = True
                    return step_status, ""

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
                        step_message = "Unable to cancel upload scanning, please do it manually."
                        return step_status, step_message

                    px, py = cancel_button
                    px += self.kr_x
                    py += self.kr_y

                    # self.ui_action.move_cursor_at(px, py)
                    self.ui_action.click_at(px, py)

                self.ui_action.action("f11")
                current_screen = self._get_current_screen(looking_for=["drop_off"])
                if current_screen == "drop_off":
                    step_status = True
                    return step_status, ""
            elif last_step in ["selected-drugs", "completed"]:
                step_message = "prescription details updated already"

        return step_status, step_message

    def _step2__open_patient_profile(self) -> tuple[bool, str]:
        step_status = False
        step_message = "No patient available with given details, please update right record in form."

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

                dob = self.pr_data["Patient-Details"]["DOB"].lower()

                table_of = "patient"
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
            step_status = True

        return step_status, step_message

    def _get_patient_details(self) -> None:

        # collecting patient details
        search_for = ["ward", "age"]
        look_in_grids = [1, 2, 3]
        search_result = self._find_words_positions(search_for, look_in_grids, right_node=1)

        # check if patient is in nursing or not and patient's age
        for word in search_result:
            if word["word"] == "ward" and len(word["positions"]):
                self.patient_nursing = True

            if word["word"] == "age" and len(word["positions"]):
                first_value = word["positions"][0]
                if "right_node" in first_value.keys():
                    if len(first_value["right_node"]["position"]):
                        age = re.sub(r"[^0-9]", "", first_value["right_node"]["text"])
                        try:
                            self.patient_age = int(age)
                        except ValueError:
                            self.logging.error(f"Invalid age value: {age}")

        self.logging.info(f"Patient is in Nursing Home: {self.patient_nursing}")
        self.logging.info(f"Patient Age: {self.patient_age}")

    def _step3__select_doctor(self) -> tuple[bool, str]:
        step_status = False
        step_message = "No doctor available with given details, please update right record in form."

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
            self.logging.info("Found doctor directly using name")
            step_status = True
            return step_status, ""
        elif current_screen == "doctor_search_list":

            phone = self.pr_data["Doctor-Details"]["First-Name"].lower()
            address = self.pr_data["Doctor-Details"]["First-Name"].lower()

            table_of = "doctor"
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

                for _ in range(self.default_retry):
                    self.ui_action.action("f11")

                    current_screen = self._get_current_screen(looking_for=["drop_off"], retry=1)
                    if current_screen == "drop_off":
                        self.logging.info("Found doctor using doctor details from search list.")
                        step_status = True
                        return step_status, ""
                    else:
                        self._handle_pop_ups(search_for=["ok"], look_in_grids=[3, 4])

        return step_status, step_message

    def _step4__upload_prescription(self, rx_count: str = "0") -> tuple[bool, str]:
        step_status = False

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
                    step_status = True
                    return step_status, ""

            return step_status, "Unable to find upload script button."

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
                    for _ in range(self.default_retry):
                        if rx_count_flag:
                            break

                        search_for = ["# of rxs on page"]
                        self.ui_action.sleep(1)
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
                        return step_status, "Unable to update rx count on page, please contact with support."

                    for _ in range(3):
                        self.ui_action.shift_hotkey("tab")
                    self.ui_action.ctrl_hotkey("a")
                    self.ui_action.action("backspace")

                    self.ui_action.ctrl_hotkey("s")
                    step_status = True

                    return step_status, ""

        return step_status, "Not able to upload prescription file, please contact with support."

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

                current_screen = self._get_current_screen(looking_for=["upload_prescription"], retry=10)
                if current_screen == "upload_prescription":
                    return True

        else:
            self.ui_action.write_text(text=self.prescription_path, action="enter")
            return True

        return False

    def _step5__select_rx(self, rx_data: dict) -> tuple[bool, str]:
        step_status = False

        current_screen = self._get_current_screen(looking_for=["drop_off"], action_cmd="f11", repeat_action=True)

        if current_screen != "drop_off":
            return step_status, "Not on drop off screen, please check the flow."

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
        sub_step_status, sub_step_message, existed_rx = self._select_existed_rx(rx_data)
        if not sub_step_status:
            return sub_step_status, sub_step_message
        self.logging.info(f"Existed RX: {existed_rx}")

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
        sub_step_status, sub_step_message, pack_size = self._select_rx(rx_data, existed_rx)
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

    def _select_rx(self, rx_data: dict, existed_rx: dict = None) -> tuple[bool, str, float]:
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
        cur_drug_db = {}
        new_drug_db = {}

        existed_drug_din = existed_rx.get("DIN", "")
        if existed_drug_din:    # if existed_rx available
            # get drug details from databases
            # HC Database
            hc_drug_db = self.fetch_drug_record(din=existed_drug_din)
            self.logging.info(f"Found Drug from HC DB using DIN ({existed_drug_din}): {hc_drug_db}")

            # Pharmacy Drug Database
            pharmacy_drug_db = pharmacy_drugs.get_by_din(self.pharmacy_id, existed_drug_din.lstrip('0'))
            self.logging.info(f"Found Drugs from Pharmacy DB using DIN ({existed_drug_din}): {pharmacy_drug_db}")
            if pharmacy_drug_db:
                pharmacy_drug_db = pharmacy_drug_db[0]

            if isinstance(pharmacy_drug_db, dict):    # existed_rx data found from database (hc or pharmacy)
                cur_drug_db = pharmacy_drug_db
                drug_name = cur_drug_db.get("drug")

                # collect existed drug form
                existed_drug_form = ""
                result = re.search(r'\b([A-Z][A-Z0-9]*)\b.*', drug_name)
                if result:
                    existed_drug_form = drug_name[drug_name.index(result.group(1)):]
                self.logging.info(f"Existed Drug Form: {existed_drug_form}")

                rx_form = rx_data.get("Form", "")
                form_similarity = self._words_similarity(existed_drug_form, rx_form, "Form")

                # collect existed drug strength
                if hc_drug_db.get("DIN", None):
                    existed_rx_strength = hc_drug_db.get("Strength", "").replace(" ", "")
                    self.logging.info(f"HC Strength: {existed_rx_strength}")
                else:
                    drug_name_short = drug_name.replace(existed_drug_form, "")
                    existed_rx_strength = self._keep_from_first_digit(drug_name_short)
                    self.logging.info(f"Pharmacy Strength: {existed_rx_strength}")
                self.logging.info(f"Existed Drug Strength: {existed_rx_strength}")

                rx_strength = rx_data.get("Strength", "")
                strength_similarity = self._words_similarity(existed_rx_strength, rx_strength, "Strength")

                # drug change required because strength or form is different
                if strength_similarity < 0.8 or form_similarity < 0.5:

                    rx_strength = rx_strength.replace(" ", "").lower()
                    rx_form = rx_form.upper()
                    new_drug_name = f"{cur_drug_db.get('brand_name')} {rx_strength} {rx_form}"
                    self.logging.info(f"Searching new drug using: {new_drug_name}")
                    pharmacy_drug_db = pharmacy_drugs.search_by_drug(self.pharmacy_id, new_drug_name)
                    self.logging.info(f"Found drugs: {pharmacy_drug_db}")

                    if pharmacy_drug_db:
                        existed_pack_size = cur_drug_db.get("pack_size")

                        # Step 1: Filter by similarity > 0.70
                        filtered = [item for item in pharmacy_drug_db if item['similarity'] > 0.70]

                        # Step 2: Find match by existed_pack_size
                        match = next((item for item in filtered if item['pack_size'] == existed_pack_size), None)

                        # Step 3: Fallback to first filtered item if no match found
                        new_drug_db = match if match else (filtered[0] if filtered else None)

                    # new_drug_db = self.fetch_drug_record(
                    #     company=cur_drug_db["Company"], brand=cur_drug_db["Product"], strength=rx_strength
                    # )
                else:   # drug change not required because new strength and form are same
                    step_status = True
                    drop_off_screen = True

            else:   # existed_rx data not found from database

                rx_strength = rx_data.get("Strength", "")
                current_rx_strength = self._keep_from_first_digit(existed_rx["BrandName"])
                strength_similarity = self._words_similarity(current_rx_strength, rx_strength, "Strength")
                if strength_similarity > 0.7:   # check if existed_rx strength and form are same as needed
                    step_status = True
                    drop_off_screen = True

        else:
            select_type = "priority" if select_type == "regular" else select_type

        self.logging.info(f"Existed Drug from DB using DIN ({existed_drug_din}): {cur_drug_db}")
        self.logging.info(f"New Drug from DB: {new_drug_db}")

        if step_status:
            self.logging.info(f"Copy-over Rx is didn't need any changes")
            self.logging.info(f"Copy-over Rx: {existed_rx}")
            self.logging.info(f"Requested Rx: {rx_data}")

        # S3. Select new drug if required also based on substitution allowed or not
        substitution_allowed = rx_data.get("SubstitutionAllowed", True)
        if not step_status:     # drug search needed

            rx_strength = self._first_numeric(rx_data.get("Strength", ""))
            if substitution_allowed:
                if select_type == "regular" and new_drug_db:
                    rx_search = new_drug_db.get("din", "")
                else:   # in all case of select_type (Priority, Generic, Brand) will go here
                    rx_name = self._first_word(rx_data.get("GenericName", ""), full_text=True)
                    rx_search = f"{rx_name},{rx_strength}"
            else:
                rx_name = self._alphabet_name(self._first_word(rx_data.get("BrandName", ""), full_text=True))
                rx_search = f"{rx_name},{rx_strength}"

            step_status, step_message, drop_off_screen, rx_inactive = self._search_rx(
                rx_search, rx_data, existed_rx, search_method=select_type
            )

            if step_status:
                self.logging.info(f"Searched Rx using: {rx_search}")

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

        # S6. If dispense is in pack size, open drug profile and collect its pack size
        pack_size = 0
        dispense_in_pack_size = rx_data.get("Disp_In_Pack_Size", False)
        if dispense_in_pack_size:
            self.ui_action.ctrl_hotkey("d")
            self.ui_action.action("enter")

            step_status, step_message, pack_size = self._get_rx_pack_size()
            self.logging.info(f"Pack Size: {pack_size}")

        return step_status, step_message, pack_size

    def _search_rx(self, search_string: str, rx_data: dict, existed_rx: dict, search_method):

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

            search_for = ["no records found"]
            search_result = self._find_words_positions(search_for)

            record_available = True
            for word in search_result:
                if word["word"] in search_for and len(word["positions"]):
                    text = word["positions"][0]["pos_details"]["text"]
                    if "no" in text:
                        record_available = False

            if record_available:
                if len(search_method):  # == "generic":
                    if existed_rx:
                        rx_name = existed_rx.get("GenericName", "")
                        brand_name = existed_rx.get("BrandName", "")
                    else:
                        rx_name = rx_data.get("GenericName", "")
                        brand_name = rx_data.get("BrandName", "")

                    rx_strength_org = rx_data.get("Strength", "")
                    rx_form = rx_data["Form"]

                    table_of = "drug"
                    search_record = {
                        "BrandName": brand_name,
                        "GenericName": rx_name,
                        "Strength": rx_strength_org,
                        "Form": rx_form
                    }

                    record_pos, step_message = self._extract_table_data(table_of, search_record)

                    if len(record_pos):
                        px, py = record_pos
                        self.ui_action.double_click_at(px, py)
                        self.logging.info(f"Found RX using RX details from search list.")
                        rx_found = True

                else:
                    self.ui_action.action("enter")
                    rx_found = True

            else:
                self.ui_action.ctrl_hotkey("a")
                self.ui_action.action("enter")
                self.ui_action.action("enter")

                for _ in range(3):
                    current_screen = self._get_current_screen(looking_for=["drug_profile", "drug_search_list"])
                    if current_screen == "drug_profile":
                        rx_inactive = True
                        rx_found = True
                    elif current_screen == "drug_search_list":

                        search_for = ["no records found"]
                        search_result = self._find_words_positions(search_for)

                        record_available = True
                        for word in search_result:
                            if word["word"] in search_for and len(word["positions"]):
                                text = word["positions"][0]["pos_details"]["text"]
                                if "no" in text:
                                    record_available = False

                        if not record_available:
                            break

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
        step_status = True
        step_message = ""

        if search_method == "generic" and rx_inactive:
            self.ui_action.alt_hotkey("g")

            current_screen = self._get_current_screen(looking_for=["alt_drug_list"])
            if current_screen == "alt_drug_list":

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

                if len(alt_drugs_data):
                    sorted_alt_drugs = sorted(alt_drugs_data, key=lambda r: r["on_hand"], reverse=True)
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

        elif search_method == "priority":
            self.ui_action.alt_hotkey("g")

            current_screen = self._get_current_screen(looking_for=["alt_drug_list"])
            if current_screen == "alt_drug_list":
                self.ui_action.top_of_list()
                self.ui_action.action("enter")

                step_status = True
                return step_status, ""

        return step_status, step_message

    def _get_rx_pack_size(self) -> tuple[bool, str, float]:
        step_status = False
        pack_size = 0

        current_screen = self._get_current_screen(looking_for=["drug_profile"])
        if current_screen == "drug_profile":
            self._handle_pop_ups(search_for=["ok"], look_in_grids=[3, 4])

            search_for = ["pack size"]
            look_in_grids = [3]
            search_result = self._find_words_positions(search_for, look_in_grids, right_node=1)

            for word in search_result:
                if word["word"] == "pack size" and len(word["positions"]):
                    first_value = word["positions"][0]
                    if "right_node" in first_value.keys():
                        if len(first_value["right_node"]["position"]):
                            pack_size_text = first_value["right_node"]["text"]
                            match = re.search(r"[-+]?\d*\.?\d+", pack_size_text)

                            if match:
                                pack_size = match.group()
                                break

            if pack_size:
                self.ui_action.action("f11")
                current_screen = self._get_current_screen(looking_for=["drop_off"])
                if current_screen == "drop_off":
                    step_status = True
                    return step_status, "pack_size", pack_size

        return step_status, "not able to find pack size", pack_size

    def _select_existed_rx(self, rx_data: dict) -> tuple[bool, str, dict]:
        step_status = False
        step_message = ""
        current_drug = {}

        self.ui_action.action("f3")

        current_screen = self._get_current_screen(looking_for=["patient_profile"])
        if current_screen == "patient_profile":
            self._handle_pop_ups(search_for=["ok"], look_in_grids=[3, 4])

            self.ui_action.shift_hotkey("f3")
            self.ui_action.alt_hotkey("o")
            self.ui_action.action("f")

            rx_name = f"{rx_data["GenericName"]}" if f"{rx_data["GenericName"]}" else f"{rx_data["BrandName"]}"
            rx_search = self._first_word(rx_name)
            self.ui_action.write_text(text=rx_search)

            for _ in range(2):
                self.ui_action.action("tab")
            self.ui_action.action("space")

            self.ui_action.sleep(2)

            table_of, search_for, rt_params = "patient_drug", {}, {}

            screenshot = self.ui_action.screenshot()
            ui_web_agent = UIAnalysis(screenshot, logger=self.logging)
            res = ui_web_agent.extract_table_data(table_of, search_for, rt_params)

            if "table_data" in res:
                table_data = res["table_data"]
                step_message = table_data["message"]

                if "data" in table_data:
                    data = table_data["data"]
                    if "search_result" in data:
                        search_result = data["search_result"]
                        current_drug = search_result["record"]

                        self.logging.info(f"Found Record: {current_drug}")

                        ex_generic = self._first_word(self._remove_after_first_digit(current_drug["GenericName"]))
                        generic_similarity = self._words_similarity(ex_generic, rx_search, "Generic")

                        if generic_similarity < 0.3:
                            ex_brand = self._first_word(self._remove_after_first_digit(current_drug["BrandName"]))
                            brand_similarity = self._words_similarity(ex_brand, rx_search, "Brand")

                            if brand_similarity < 0.3:
                                current_drug = {}

                        self.ui_action.action("y")
                        # for _ in range(5):
                        #     self.ui_action.action("c")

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
            return step_status, step_message, current_drug

        step_message = "something went wrong, please contact support"

        return step_status, step_message, current_drug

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

    def _return_response(self, message: str | Exception, return_type: str = "error") -> dict:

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
        self._save_flow_to_config()
        self.logging.save_log()

        manager = WinSoftwareManager(keyword=SCRIPT_TITLE, logger=self.logging)
        manager.get_all_titles()
        full_screen = SCRIPT_TITLE == "NutraMate AI"
        manager.open_software(full_screen=full_screen)

        response = {
            return_type: message,
            "error_details": error_details
        }

        if return_type == "error":
            print(f"error: {message}")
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
    def _alphabet_name(text: str) -> str:
        match = re.search(r'[^A-Za-z\s]', text)  # stop at first char that's NOT a letter or space
        if match:
            return text[:match.start()].strip()
        return text.strip()

    @staticmethod
    def _first_word_old(text: str, full_text: bool = False) -> str:
        """
        • Locate the 1st and (if present) 2nd non-alphabetic, non-space character.
        • If the very first character of the string is non-alpha  … keep the part
          *after* it (and, when a 2nd is present, stop *before* the 2nd).
        • Otherwise …                       keep the part *before* the 1st
          (or between the 1st and 2nd when a 2nd exists).
        • Finally, split on whitespace and return the first token.
        """
        m1 = NON_ALPHA.search(text)

        if not m1:  # no special chars at all
            segment = text
        else:
            p1 = m1.start()
            m2 = NON_ALPHA.search(text, p1 + 1)  # look for a 2nd one
            p2 = m2.start() if m2 else None

            if p1 == 0:  # string starts with a symbol
                segment = text[p1 + 1: p2] if p2 is not None else text[p1 + 1:]
            else:  # symbol somewhere inside
                if p2 is not None:  # two symbols → keep between them
                    segment = text[p1 + 1: p2]
                else:  # only one symbol → keep before it
                    segment = text[:p1]

        # first whitespace-separated token
        if full_text:
            return segment.strip()
        else:
            return segment.strip().split()[0] if segment.strip() else ''

    @staticmethod
    def _remove_after_first_digit(text: str, *, strip: bool = True) -> str:
        """
        Remove the substring starting at the first numeric character (0-9), inclusive.
        Examples:
            "Pantoprazole Sodium40mg" -> "Pantoprazole Sodium"
            "123ABC" -> ""
            "NoDigitsHere" -> "NoDigitsHere"
        """
        result = DIGIT_CUT.sub('', text)
        return result.strip() if strip else result

    @staticmethod
    def _keep_from_first_digit(text: str, *, strip: bool = False, default: str = "") -> str:
        """
        Keep the substring starting at the first numeric character (0-9) *inclusive*.
        Remove everything before it.

        Examples:
            "Pantoprazole Sodium40mg" -> "40mg"
            "ABC123DEF"               -> "123DEF"
            "123ABC"                  -> "123ABC"
            "NoDigitsHere"            -> ""  (override with default=... if desired)

        Args:
            text: Input string.
            strip: Whether to strip() the result (off by default; useful if a space precedes digits you *don't* keep).
            default: What to return when no digit is found.

        Returns:
            The kept tail substring, or `default` if no digit exists.
        """
        # Substitute leading non-digits with nothing; result starts at first digit (if any).
        out = LEADING_NON_DIGITS.sub('', text)
        if out == text and not any(ch.isdigit() for ch in text):  # no digit found
            return default
        return out.strip() if strip else out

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

    def _words_similarity(self, word1: str, word2: str, operation: str) -> float:
        word1 = str(word1).lower()
        word2 = str(word2).lower()

        similarity_score = Levenshtein.ratio(word1.lower(), word2.lower())
        self.logging.info(f"{operation} Similarity: {similarity_score} ({word1} || {word2})")

        return similarity_score

    def fetch_drug_record(
            self,
            din: str = "",
            company: str = "",
            brand: str = "",
            strength: str = "",
            *,
            timeout: float = 5.0,
            raise_on_http_error: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """
        POST to the unified drug search endpoint.

        Params default to "" (empty) per API contract.
        Returns parsed JSON (dict) on 2xx success; None on error unless raise_on_http_error=True.

        Examples:
            fetch_drug_record(din="02244062")
            fetch_drug_record(brand="PainAway")
            fetch_drug_record(brand="PainAway 200", strength="200 mg caplet")
        """
        payload = {
            "din": din.upper() or "",
            "company": company.upper() or "",
            "brand": brand.upper() or "",
            "strength": strength.upper() or "",
        }

        try:
            resp = requests.post(DRUG_SEARCH_ENDPOINT, json=payload, timeout=timeout)
        except requests.RequestException as exc:  # network / connection error
            self.logging.info(f"Request error: {exc}")
            return None

        if raise_on_http_error:
            try:
                resp.raise_for_status()
            except requests.HTTPError as exc:
                self.logging.info(f"HTTP error: {exc}  (status={resp.status_code})")
                # still try to return JSON content if any
                try:
                    return resp.json()
                except Exception:
                    return None

        # For non‑2xx when not raising, just return JSON (may contain empty row)
        try:
            return resp.json()
        except ValueError:
            self.logging.info("Response was not valid JSON.")
            return None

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
import pyperclip
import tomllib

import numpy as np
import pandas as pd

from dateutil import parser
from pathlib import Path
from datetime import datetime
from contextlib import ExitStack
from rapidfuzz import process, fuzz
from typing import Dict, Tuple, List, Optional

from .logger import Logger
from .ui_actions import UIAction
from .ui_analysis import UIAnalysis
from .win_software_controller import WinSoftwareManager
from .microservices import pharmacy_drugs, drug_forms
# from .drugCombination import classify_fixed_dose_combo

from . import SCRIPT_TITLE, DECRYPT_ENDPOINT

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_FLOW_CONFIG = os.path.join(
    BASE_DIR, "configs", "patient_prescription_uploader_flow.yml"
)

NUMBER_RE = re.compile(r'\d+\.\d+|\d+|\.\d+')
NONALPHA_SPLIT = re.compile(r'[^A-Z]+')
VALID_STRENGTH_TOKEN = re.compile(r'^(?=.*\d)[0-9a-zA-Z./\-%%µμ]+$')


def _default_preprocess(x: str) -> str:
    if x is None:
        return ""
    x = str(x).strip().lower()
    # collapse inner spaces and drop *very* noisy punctuation
    x = " ".join(x.split())
    return x


class KrollUploadPrescription:

    def __init__(self, prescription_folder: str, config_path: str, start_over: bool = True):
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

        prescription_logs_file = os.path.join(prescription_folder, "logs.log")
        prescription_flow_file = os.path.join(prescription_folder, "automation_flow_config.yml")
        prescription_data_file = os.path.join(prescription_folder, "prescription.json")
        self.prescription_path = os.path.join(prescription_folder, "sample.pdf")

        self.logging = Logger(prescription_logs_file, self.data_encrypted)
        self.logging.info(f"Pharmacy ID: {self.pharmacy_id}")
        self.logging.info(f"Prescription Folder: {prescription_folder}")
        self.logging.info(f"Logs File: {prescription_logs_file}")
        self.logging.info(f"Start Over: {start_over}")

        self.start_over = start_over

        upload_pres_cnf = config_data.get("upload_prescription", {})
        self.full_rx_in_copy_over = upload_pres_cnf.get("full_rx_in_copy_over", False)
        self.full_rx_in_drug_search = upload_pres_cnf.get("full_rx_in_drug_search", False)
        self.fill_rx_date = upload_pres_cnf.get("fill_rx_date", False)
        self.drug_filter_using_full_form = upload_pres_cnf.get("drug_filter_using_full_form", False)
        self.check_sig_change_needed = upload_pres_cnf.get("check_sig_change_needed", True)
        self.check_qty_change_needed = upload_pres_cnf.get("check_qty_change_needed", True)
        self.patient_profile_drug_status = upload_pres_cnf.get("patient_profile_drug_status", [])
        self.patient_profile_drug_priority = upload_pres_cnf.get("patient_profile_drug_priority", {})
        if not self.patient_profile_drug_priority:
            raise KeyError("`patient_profile_drug_priority` is missing in config file")

        self.wait_for = config_data.get("wait_for", {})
        if not self.wait_for:
            raise KeyError("`patient_profile_drug_priority` is missing in config file")

        self.flow_config_path = prescription_flow_file
        self.automation_flow = self._load_flow_from_config(start_over)
        self.logging.info(f"Automation flow: {self.flow_config_path}")

        self.pr_data = self._collect_prescription_data(prescription_data_file)
        self.logging.info(f"Prescription data path: {prescription_data_file}")

        self.patient_info = {
            "in_nursing_home": False,
            "age": 20
        }

        self.ui_action = UIAction(self.logging)
        kr_w, kr_h = self.ui_action.screen_size

        self.element_pos = {
            "kroll_window": [0, 0, kr_w, kr_h],  # x, y, w, h,
            "disp_qty": [],
            "adjudication_button": []
        }

        self.rx_comment = "AI-Filled;"
        self.response_message: str | Exception = ""
        self.status_response: list = []

    def execute(self) -> dict:
        try:
            process_start_time = time.time()
            self.logging.info("***** Starting Automation *****")

            missing = [key.replace('-', ' ') for key in ["Patient-Details", "Doctor-Details", "Medicine-Details"]
                       if not self.pr_data.get(key)]
            if missing:
                self.response_message = f"Missing or empty: {', '.join(missing)}"
                return self._return_response(return_type="error")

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
            # Get elements on drop off screen
            self._get_elements_of_drop_off_screen()

            self.logging.info("Step 4: Uploading prescription")
            step4_details = self.automation_flow["step_4"]
            if not step4_details["status"]:
                uploaded_pres = getattr(self, step4_details["action"], None)
                if not uploaded_pres():
                    return self._return_response(return_type="error")
                step4_details["status"] = True
            self.logging.info(f"Step 4 completed successfully: Uploaded prescription.")
            self.automation_flow["process_last_step"] = "uploaded-script-file"

            # Step 5: Iterate over drugs and update drug data
            rx_count = len(self.pr_data["Medicine-Details"])
            # rx_count = str(rx_count)
            self.logging.info(f"Rx Count: {rx_count}")

            def get_current_rx():
                search_for_ = ["okayed", "rx is"]
                result = self._find_words_positions(search_for_, right_node=1)

                okayed_pos = []
                value_text = ""
                for r_word in result:
                    if r_word["word"] == "okayed" and len(r_word["positions"]):
                        self.logging.info(f"Rx's already filled by Kroll")

                        for word in r_word["positions"]:
                            word = word["pos_details"]
                            if word["grid"] == 4:
                                ok_px, ok_py = word["position"]
                                ok_px += self.element_pos["kroll_window"][0]
                                ok_py += self.element_pos["kroll_window"][1]
                                okayed_pos = [ok_px, ok_py]

                                self.logging.info(f"Okayed Position: {okayed_pos}")
                                break

                    if r_word["word"] == "rx is" and len(r_word["positions"]):
                        first_word = r_word["positions"][0]
                        first_value = first_word["pos_details"]
                        value_text = first_value["text"]

                        if "right_node" in first_word.keys():
                            if len(first_word["right_node"]["position"]):
                                value_text += f" {first_word["right_node"]["text"]}"

                value_text = value_text.lower().split("page")[0]
                current_rx = next((c for c in value_text if c.isdigit()), None)
                self.logging.info(f"Current Rx: {value_text} --- {current_rx}")

                return current_rx, okayed_pos

            curr_rx = None
            prefilled = None
            for _ in range(self.default_retry):
                curr_rx, prefilled = get_current_rx()
                if curr_rx:
                    break

                self.ui_action.action("tab")
                self.ui_action.sleep()

            for drug_ix in range(0, len(self.pr_data["Medicine-Details"])):
                drug_key = f"drug_{drug_ix + 1}"
                if drug_key not in self.automation_flow["step_5"].keys():
                    drug_flow_format = copy.deepcopy(self.automation_flow["step_5"]["drug_1"])
                    drug_flow_format["index"] = drug_ix
                    drug_flow_format["status"] = False
                    self.automation_flow["step_5"][drug_key] = drug_flow_format

            if not curr_rx:
                self.response_message = ("Unable to find the current prescription number. "
                                         "Please retry, and if the issue persists, contact support.")
                return self._return_response(return_type="error")

            self.logging.info(f"Rx Count - {rx_count}")
            if prefilled:
                drugs_filled = 0
                for drug_idx in range(int(curr_rx), rx_count + 1):
                    self.logging.info(f"Step 5: Selecting drug: #{drug_idx}")

                    ok_x, ok_y = prefilled
                    self.ui_action.click_at(ok_x, ok_y)
                    drugs_filled += 1
                    self.logging.info(f"Selected Drug #{drug_idx}.")

                    if drug_idx == (rx_count + 1):
                        break

                    for _ in range(self.default_retry):
                        curr_rx, prefilled = get_current_rx()
                        if int(curr_rx if curr_rx else -1) == int(drug_idx + 1):
                            break

                    if not prefilled:
                        break

                    self.logging.info(f"Drug #{drug_idx + 1} Loaded.")

                self.status_response.append(f"Kroll prefilled the prescription;")
                if drugs_filled != rx_count:
                    self.status_response.append(f"{rx_count - drugs_filled} medications are missed;")
            else:
                for drug_idx in range(int(curr_rx), rx_count+1):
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
            # return self._return_response(return_type="info")

            # Step 6: Start Adjudication process
            self.ui_action.sleep(self.wait_for["before_adjudication"])
            if self.element_pos["adjudication_button"]:
                px, py = self.element_pos["adjudication_button"]
                self.ui_action.click_at(px, py)
                self.ui_action.sleep()
            else:
                jd_call = self.pr_data.get("Adjudication-Decision", "ignore").lower()
                self.response_message = f"Unable to find the button '{jd_call}'."
                return self._return_response(return_type="error")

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
                    self.ui_action.sleep()

            pres_filled = False
            manager = WinSoftwareManager(keyword="", logger=self.logging)
            for _ in range(self.default_retry):
                self.ui_action.sleep()
                current_window = manager.get_active_window_info()
                current_window_title = current_window.get("title")
                self.logging.info(f"[ATTACH Rx] Current Window: {current_window_title}")

                buttons = self.filter_controls_by_text(
                    current_window.get("window_content", []),
                    labels=["Fill Later"],
                    partial_match=True,

                )
                button = buttons["Fill Later"]
                if not button:
                    pres_filled = True
                    # self.status_response.insert(
                    #     0, "Unable to verify whether the prescription is filled; "
                    # )
                    break

                current_window_geom = current_window.get("geometry")
                if current_window_geom != self.element_pos["kroll_window"]:
                    is_pop_up = self._check_pop_up_window(labels=["OK"])
                    if is_pop_up:
                        continue

                if current_window_geom == self.element_pos["kroll_window"] and "Patient" in current_window_title:
                    pres_filled = True
                    break

            if not pres_filled:
                self.response_message = f"Something went wrong. Unable to verify whether the prescription is filled."
                return self._return_response(return_type="error")

            process_end_time = time.time() - process_start_time
            self.logging.info(f"Process completed in {process_end_time} seconds.")
            self.automation_flow["doc_status"] = True
            self.automation_flow["process_last_step"] = "completed"

            self.response_message = "Process completed successfully."
            return self._return_response(return_type="info")
        except Exception as e:
            self.response_message = e
            return self._return_response(return_type="error")

    def _step1__open_kroll_window(self) -> bool:

        # check pharmacy drug database, before proceeding
        drugs_db = pharmacy_drugs.count_by_pharmacy(self.pharmacy_id)
        drugs_count = drugs_db.get("total", 0)
        active_drugs_count = drugs_db.get("active", 0)
        in_active_drugs_count = drugs_db.get("inactive", 0)

        self.logging.info(f"Total Drug Count: {drugs_count}")
        self.logging.info(f"Active Drug Count: {active_drugs_count}")
        self.logging.info(f"In-Active Drug Count: {in_active_drugs_count}")

        if not all((drugs_count, active_drugs_count, in_active_drugs_count)):
            self.response_message = (f"Active or inactive drugs are missing from the database. "
                                     f"Please upload {drugs_db} to continue.")
            return False

        # open kroll software
        try:
            manager = WinSoftwareManager(keyword="", logger=self.logging)
            kroll_opened = False
            for _ in range(self.default_retry):
                kroll_app = manager.get_kroll_window()
                self.logging.info(f"Kroll App: {kroll_app}")
                if not kroll_app:
                    self.response_message = "Kroll not found. Please open the application."
                    return False

                self.element_pos["kroll_window"] = kroll_app.get('geometry')
                self.ui_action.update_coors(self.element_pos["kroll_window"])
                self.logging.info(f"Kroll window coordinates (x,y,w,h): {self.element_pos["kroll_window"]}")

                if all(self.element_pos["kroll_window"][2:]):
                    kroll_opened = True
                    break

            if not kroll_opened:
                raise Exception("Unable to open kroll window coordinates. Please try again.")
        except Exception as e:
            self.logging.info(f"Error: {e}")
            self.response_message = "Kroll found but failed to open. Please retry (logged in) or contact support."
            return False

        # open starting page of Kroll
        if self.start_over:
            x, y, w, h = self.element_pos["kroll_window"]
            cx = int(x + w / 2)
            cy = int(y + h / 2)

            for _ in range(self.default_retry):
                self.ui_action.alt_hotkey("x")
                self.ui_action.sleep()

                self.ui_action.click_at(cx, cy)
                self.ui_action.sleep()

                current_window = manager.get_active_window_info()
                current_window_title = current_window.get("title")
                self.logging.info(f"[ATTACH Rx] Current Window: {current_window_title}")

                current_window_geom = current_window.get("geometry")
                if current_window_geom != self.element_pos["kroll_window"]:

                    buttons = self.filter_controls_by_text(
                        current_window.get("window_content", []),
                        labels=["No", "OK"],
                        partial_match=True
                    )

                    for _, button in buttons.items():
                        if button:
                            px, py = self.get_control_midpoint(button)
                            self.ui_action.click_at(px, py)
                            break

                    continue

                if "Start Screen" in current_window_title:
                    return True

            self.response_message = ("Start screen (Alt+X) could not be opened. "
                                     "Close any pop-ups, and if Kroll is stuck, end it from Task Manager and restart. "
                                     "After that, run the automation again.")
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
                    for _ in range(self.default_retry):
                        self.ui_action.action("esc")
                        self.ui_action.sleep()

                        current_screen = self._get_current_screen(looking_for=["drop_off", "upload_prescription"])
                        if current_screen == "drop_off":
                            break

                self.ui_action.action("f11")
                current_screen = self._get_current_screen(looking_for=["drop_off"])
                if current_screen == "drop_off":
                    return True

            elif last_step in ["selected-drugs", "completed"]:
                self.response_message = "Prescription details have already been updated."

        return False

    def _step2__open_patient_profile(self) -> bool:

        patient_found = False

        pat_search = "Pat Search"
        pat_profile = "Patient"

        manager = WinSoftwareManager(keyword="", logger=self.logging)

        # search patient using phn
        patient_phn = self.pr_data["Patient-Details"]["PHN"].replace(" ", "")
        if patient_phn:
            self.ui_action.write_text(text=patient_phn)
            self.ui_action.action(action="f3")

            for _ in range(self.default_retry):
                self.ui_action.sleep()
                current_window = manager.get_active_window_info()
                current_window_title = current_window.get("title")
                self.logging.info(f"[ATTACH Rx] Current Window: {current_window_title}")

                if pat_profile in current_window_title:
                    self.logging.info("Found patient using PHN.")
                    patient_found = True
                    break
                elif pat_search in current_window_title:
                    break

        patient_name = ""
        if not patient_found:
            # search patient using name and dob
            [self.ui_action.action("backspace") for _ in range(len(patient_phn)+2)]

            f_name = self.pr_data["Patient-Details"]["First-Name"].lower()
            l_name = self.pr_data["Patient-Details"]["Last-Name"].lower()
            first_part = f_name[:2] if len(f_name) > 2 else f_name
            last_part = l_name[:3] if len(l_name) > 3 else l_name

            if first_part or last_part:
                patient_name = f"{last_part},{first_part}"

                self.ui_action.write_text(text=patient_name, action="enter")
                self.ui_action.action(action="f3")

                for _ in range(self.default_retry):
                    current_window = manager.get_active_window_info()
                    current_window_title = current_window.get("title")
                    self.logging.info(f"[ATTACH Rx] Current Window: {current_window_title}")

                    if pat_profile in current_window_title:
                        self.logging.info("Found patient directly using patient name")
                        patient_found = True
                        break
                    elif pat_search in current_window_title:

                        table_of = "patient"
                        record_available = self._check_records_availabiltiy(table_of)

                        if record_available:
                            search_record = {
                                "Last Name": l_name,
                                "First Name": f_name,
                            }
                            weights = {"Last Name": 1.5, "First Name": 1.0}

                            record_num = self._select_record_from_table(table_of, search_record, weights)
                            [self.ui_action.action("down") for _ in range(record_num)]
                            self.ui_action.action("enter")

                            current_screen = self._get_current_screen(looking_for=["patient_profile"])
                            if current_screen == "patient_profile":
                                self.logging.info("Found patient from search list")
                                patient_found = True

                        break

                    self.ui_action.sleep()

        if patient_found:
            for _ in range(self.default_retry):
                self.ui_action.sleep()
                is_pop_up = self._check_pop_up_window(labels=["OK"])
                if is_pop_up:
                    continue

                current_window = manager.get_active_window_info()
                current_window_title = current_window.get("title")
                self.logging.info(f"[ATTACH Rx] Current Window: {current_window_title}")

                if pat_profile in current_window_title:
                    return True

        error_message = f"No patient found with PHN '{patient_phn}'."
        error_message += f" Also, no match found for '{patient_name}'"
        self.response_message = error_message
        return False

    def _check_pop_up_window(self, labels):
        manager = WinSoftwareManager(keyword="", logger=self.logging)
        current_window = manager.get_active_window_info()
        current_window_title = current_window.get("title")
        self.logging.info(f"[ATTACH Rx] Current Window: {current_window_title}")

        current_window_geom = current_window.get("geometry")
        if current_window_geom != self.element_pos["kroll_window"]:
            self.logging.info("[ATTACH Rx] Popup detected.")
            buttons = self.filter_controls_by_text(
                current_window.get("window_content", []),
                labels=labels,
                partial_match=True
            )

            for _, button in buttons.items():
                if button:
                    px, py = self.get_control_midpoint(button)
                    self.ui_action.click_at(px, py)
                    return True

        return False

    def _get_patient_details(self) -> None:

        # collecting patient details
        search_for = ["ward", "birthdate"]
        look_in_grids = [1, 2, 3]
        search_result = self._find_words_positions(search_for, look_in_grids, right_node=1)

        # check if patient is in nursing or not and patient's age
        for word in search_result:
            if word["word"] == "ward" and len(word["positions"]):
                self.patient_info["in_nursing_home"] = True

            if word["word"] == "birthdate" and len(word["positions"]):
                birth_date_pos = word["positions"][0]["pos_details"]["position"]
                if birth_date_pos:
                    cx, cy, cxx, cyy = word["positions"][0]["pos_details"]["coordinate"]
                    cw_half = cxx - cx
                    px = int(cxx + cw_half)
                    _, py = birth_date_pos
                    px += self.element_pos["kroll_window"][0]
                    py += self.element_pos["kroll_window"][1]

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
                            self.patient_info["age"] = today.year - dob_date.year - (
                                    (today.month, today.day) < (dob_date.month, dob_date.day)
                            )
                            break
                        except ValueError:
                            pass

        self.logging.info(f"Patient is in Nursing Home: {self.patient_info["in_nursing_home"]}")
        self.logging.info(f"Patient Age: {self.patient_info["age"]}")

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
            self.logging.info("Found doctor directly using doctor name")
            doctor_found = True

        elif current_screen == "doctor_search_list":
            table_of = "doctor"
            records_available = self._check_records_availabiltiy(table_of)

            if not records_available:
                self.ui_action.ctrl_hotkey("a")
                self.ui_action.action("enter")
                self.ui_action.sleep()
                records_available = self._check_records_availabiltiy(table_of)
                if not records_available:
                    self.ui_action.ctrl_hotkey("a")

            if records_available:
                phone = self.pr_data["Doctor-Details"]["First-Name"].lower()
                address = self.pr_data["Doctor-Details"]["First-Name"].lower()
                search_record = {
                    "Last Name": l_name,
                    "First Name": f_name,
                    "City": phone,
                    "Phone": address
                }
                weights = {"Last Name": 1.5, "First Name": 1.0, "Phone": 1.0}

                record_num = self._select_record_from_table(table_of, search_record, weights)
                [self.ui_action.action("down") for _ in range(record_num)]
                self.ui_action.action("enter")

                self.logging.info("Found doctor from search list")
                doctor_found = True

        if doctor_found:
            for _ in range(self.default_retry):
                self.ui_action.sleep()
                is_pop_up = self._check_pop_up_window(labels=["OK"])
                if is_pop_up:
                    continue

                if current_screen == "drop_off":
                    return True

                self.ui_action.action("f11")
                current_screen = self._get_current_screen(looking_for=["drop_off"], retry=1)

        error_message = f"No doctor match found for '{doctor_name}'"
        self.response_message = error_message
        return False

    def _get_elements_of_drop_off_screen(self):

        search_for = ["scan script image", "import script image", "disp qty", "refills", "auth qty"]
        jd_call = self.pr_data.get("Adjudication-Decision", "ignore").lower()
        if jd_call != "ignore":
            search_for.append(jd_call)

        search_result = self._find_words_positions(search_for)

        jd_button_pos = []
        upload_button_pos = []
        refill_pos = []
        disp_info_xx = None
        auth_qty_pos = []

        look_upload_button_in_grids = [1, 3]

        win_x, win_y = self.element_pos["kroll_window"][0], self.element_pos["kroll_window"][1]

        for word in search_result:
            if not len(word["positions"]):
                continue

            if word["word"] in search_for and not upload_button_pos:
                for pos_ix, pos_data in enumerate(word["positions"]):
                    pos_details = pos_data["pos_details"]
                    if pos_details["grid"] in look_upload_button_in_grids:
                        px, py = pos_details["position"]
                        px += win_x
                        py += win_y
                        upload_button_pos = [px, py]

                        self.logging.info(f"Upload Script Button Position: {upload_button_pos}")
                        break

            word_info = word["positions"][0]["pos_details"]
            word_corr = word_info["coordinate"]

            if word["word"] == jd_call and not jd_button_pos:
                px, py = word_info["position"]
                px += win_x
                py += win_y
                jd_button_pos = [px, py]

                self.logging.info(f"Adjudication Button Position: {jd_button_pos}")

            if word["word"] == "refills" and not refill_pos:
                _, py = word_info["position"]
                px = word_corr[0] + win_x
                py += win_y
                refill_pos = [px, py]

                self.logging.info(f"Refill Position: {refill_pos}")

            if word["word"] == "disp qty" in search_for and not disp_info_xx:
                disp_info_xx = word_corr[2] + win_x

                self.logging.info(f"Disp Qty MaxX: {disp_info_xx}")

            if word["word"] == "auth qty" and not auth_qty_pos:
                px, py = word_info["position"]
                px += (word_corr[2] - word_corr[0]) + win_x
                py += win_y
                auth_qty_pos = [px, py]

                self.logging.info(f"AuthQty Position: {auth_qty_pos}")

        if len(refill_pos) and disp_info_xx:
            px, py = refill_pos
            px = (px + disp_info_xx) // 2
            self.logging.info(f"Qty Position: {(px, py)}")
            self.element_pos["disp_qty"] = [px, py]

        self.element_pos["auth_qty"] = auth_qty_pos
        self.element_pos["upload_script_button"] = upload_button_pos
        self.element_pos["adjudication_button"] = jd_button_pos

    def _step4__upload_prescription(self) -> bool:

        px, py = self.element_pos["upload_script_button"]
        self.ui_action.click_at(px, py)

        current_screen = self._get_current_screen(looking_for=["upload_prescription", "select_prescription"])
        if current_screen in ["upload_prescription", "select_prescription"]:

            manager = WinSoftwareManager(keyword="", logger=self.logging)
            rx_added = False

            for _ in range(self.default_retry * 3):
                current_window = manager.get_active_window_info()
                current_window_title = current_window.get("title")
                self.logging.info(f"[ATTACH Rx] Current Window: {current_window_title}")

                current_window_geom = current_window.get("geometry")
                if current_window_geom == self.element_pos["kroll_window"]:
                    continue

                if "Open" in current_window_title:
                    prescription_added = self._write_prescription_path()
                    if prescription_added:
                        rx_added = True
                        break

                if "Scan Image" in current_window_title:
                    self.ui_action.ctrl_hotkey("l")
                    self.ui_action.action("o")
                    continue

                buttons = self.filter_controls_by_text(
                    current_window.get("window_content", []),
                    labels=["CANCEL", "OK"]
                )

                for _, button in buttons.items():
                    if button:
                        px, py = self.get_control_midpoint(button)
                        self.ui_action.click_at(px, py)
                        break

                self.ui_action.sleep()

            self.logging.info(f"[ATTACH Rx] Prescription Added.")

            rx_saved = False
            if rx_added:
                for _ in range(self.default_retry * 3):
                    self.ui_action.sleep()
                    current_window = manager.get_active_window_info()
                    current_window_title = current_window.get("title")
                    self.logging.info(f"[ATTACH Rx] Current Window: {current_window_title}")

                    all_windows = manager.get_all_titles()
                    scan_wins = [win for win in all_windows if "Scan Image" in win]
                    self.logging.info(f"Scan Image Windows: {scan_wins}")
                    scan_win = scan_wins[0] if scan_wins else None

                    if "Scan Image" in current_window_title:
                        buttons = self.filter_controls_by_text(
                            current_window.get("window_content", []),
                            labels=["Save"],
                            partial_match=True
                        )

                        button = buttons.get("Save", {})
                        if button:
                            px, py = self.get_control_midpoint(button)
                            self.ui_action.click_at(px, py)
                            continue

                    elif scan_win:
                        manager = WinSoftwareManager(keyword=scan_win, logger=self.logging)
                        manager.open_software()
                        continue

                    buttons = self.filter_controls_by_text(
                        current_window.get("window_content", []),
                        labels=["Don't Use This Image"],
                        partial_match=True
                    )

                    button = buttons.get("Don't Use This Image", None)
                    if button:
                        rx_saved = True
                        self.ui_action.sleep()
                        break

            self.logging.info(f"[ATTACH Rx] Prescription Saved.")

            if rx_saved:
                x, y, w, h = self.element_pos["kroll_window"]
                cx = int(x + w / 2)
                cy = int(y + h / 2)

                # Get number of meds per page
                meds = self.pr_data.get("Medicine-Details", []) or []

                # Start with all pages from 1, page_count initialized to 0
                # page_totals = {p: 0 for p in range(1, page_count + 1)}

                # Count meds per page; default PageNum to 1 if missing/invalid
                # for item in meds:
                #     p = item.get("PageNum", 1)
                #     try:
                #         p = int(p)
                #     except (TypeError, ValueError):
                #         p = 1
                #     if p < 1:
                #         p = 1
                #     page_totals[p] = page_totals.get(p, 0) + 1  # keep counts even if p > page_count

                page_totals = {1: len(meds)}
                self.logging.info(f"Rx Count Per Page: {page_totals}")

                cx = int(np.mean([cx, self.element_pos["kroll_window"][0]]))

                for page_num, rx_count in page_totals.items():
                    self.ui_action.click_at(cx, cy)
                    [self.ui_action.action("tab") for _ in range(2)]
                    self.ui_action.ctrl_hotkey("a")
                    self.ui_action.write_text(rx_count)
                    self.ui_action.shift_hotkey("tab")

                    # if page_num < page_count:
                    #     self.ui_action.ctrl_hotkey("right")
                    #     self.ui_action.sleep()

                # for _, rx_count in list(page_totals.items())[-2::-1]:
                #     if not rx_count:
                #         break
                #     self.ui_action.ctrl_hotkey("left")
                # self.ui_action.ctrl_hotkey("d")
                # [self.ui_action.action("tab") for _ in range(9)]
                # self.ui_action.action("up")

                # self.ui_action.ctrl_hotkey("d")
                return True

        self.response_message = ("Unable to upload the prescription file. "
                                 "Please try again, and if the issue persists, contact support.")
        return False

    def _write_prescription_path(self):

        def _pres_attached_status():
            manager = WinSoftwareManager(keyword="", logger=self.logging)

            for _ in range(self.default_retry):
                current_window = manager.get_active_window_info()
                current_window_title = current_window.get("title")
                self.logging.info(f"[ATTACH Rx] Current Window: {current_window_title}")

                if current_window_title == "Scan Image":
                    self.ui_action.sleep()
                    return True

            return False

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
                    return _pres_attached_status()

        else:
            self.ui_action.write_text(text=self.prescription_path, action="enter")

            current_screen = self._get_current_screen(looking_for=["upload_prescription"])
            if current_screen == "upload_prescription":
                return _pres_attached_status()

        return False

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

    def _step5__select_rx(self, rx_data: dict) -> bool:
        rx_data["Strength"] = rx_data["Strength"].lower().replace(" ", "")
        drug_names = (rx_data["BrandName"] + rx_data["GenericName"]).lower()
        if "ramipril" in drug_names:
            rx_data["Form"] = "TAB (Tablet)"

        current_screen = self._get_current_screen(looking_for=["drop_off"], action_cmd="f11", repeat_action=True)

        if current_screen != "drop_off":
            self.response_message = ("Not on the Drop Off screen. "
                                     "Please retry, and if the issue persists, contact support.")
            return False

        # if drug already select remove it
        manager = WinSoftwareManager(keyword="", logger=self.logging)
        current_window = manager.get_active_window_info()

        buttons = self.filter_controls_by_text(
            current_window.get("window_content", []),
            labels=["Don't Add"],
            partial_match=True
        )

        for _, button in buttons.items():
            if button:
                px, py = self.get_control_midpoint(button)
                self.ui_action.click_at(px, py)
                self.ui_action.sleep()

        # select existed rx
        sub_step_status, existed_rx = self._select_existed_rx(rx_data)
        if not sub_step_status:
            return False
        self.logging.info(f"Existed RX: {existed_rx}")

        # check for RX already copied
        search_for = ["a refill/copy to new todo item already exists for this rx"]
        look_in_grids = [1, 2]
        search_result = self._find_words_positions(search_for, look_in_grids)
        search_set = set(search_for)

        for w in search_result:
            if w.get("word") in search_set and w.get("positions"):
                msg = f"{rx_data['BrandName']} — Refill/Copy already exists for this Rx."
                self.logging.info(msg)
                self.response_message = msg

                self.ui_action.action("space")
                return False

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
        sub_step_status, pack_size, drug_changed = self._select_rx(rx_data, existed_rx)
        if not sub_step_status:
            return False

        # update rx usage
        sub_step_status = self._rx_usage_update(rx_data, pack_size, existed_rx, drug_changed)
        if not sub_step_status:
            return False

        # save rx
        self.ui_action.ctrl_hotkey("d")
        self.ui_action.ctrl_hotkey("s")
        self.ui_action.sleep(self.wait_for["save_rx"])

        is_pop_up = self._check_pop_up_window(labels=["OK"])
        if is_pop_up:
            msg = f"{rx_data['BrandName']} — Refill/Copy already exists for this Rx."
            self.logging.info(msg)
            self.response_message = msg
            return False

        return True

    def _select_rx(self, rx_data: dict, existed_rx: dict = None) -> tuple[bool, float, bool]:
        drop_off_screen = True
        pack_size = 0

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
        change_drug = True
        existed_drug_din = existed_rx.get("DIN", "")
        if existed_drug_din:

            db_records = pharmacy_drugs.get_by_din(self.pharmacy_id, existed_drug_din)
            existed_drug_info = next((r for r in db_records if not r["is_active"]), db_records[0] if db_records else {})
            self.logging.info(f"Collect drug from database: {existed_drug_info}")

            if not existed_drug_info:
                self.response_message = f"Unable to find a drug with DIN {existed_drug_din} in the database."
                return False, pack_size, change_drug

            # check if strength
            existed_rx_strength = existed_drug_info["strength"]
            rx_strength = rx_data.get("Strength", "")
            self.logging.info(
                f"Check Strength Similarity: [copy_over_strength {existed_rx_strength} | asked_strength {rx_strength}]"
            )
            strength_similarity = self._words_similarity(existed_rx_strength, rx_strength, "Strength")
            similar_strength = True if strength_similarity > 0.91 else False

            # drug change required because strength or form is different
            if similar_strength:
                change_drug = False
            else:
                self.rx_comment += f" Dosage Changed;"
                if existed_rx:
                    rx_form = existed_rx.get("Form").split("(")[0].strip()
                    new_drug_name = f"{existed_rx.get('BrandName')} {rx_strength} {rx_form}"
                    self.logging.info(f"Searching new drug using: {new_drug_name}")

                    pharmacy_drug_db = pharmacy_drugs.search_by_drug(
                        self.pharmacy_id, new_drug_name, limit=1, is_active=True
                    )
                    self.logging.info(f"Found drugs: {pharmacy_drug_db}")

                    if pharmacy_drug_db:
                        # Step 1: Filter by similarity > 0.85
                        filtered = [item for item in pharmacy_drug_db if item['similarity'] > 0.85]

                        # Step 2: Take the first filtered item if available
                        new_drug_db = filtered[0] if filtered else None

        self.logging.info(f"New Drug Needed?: {change_drug}")
        self.logging.info(f"Copy-over Rx: {existed_rx}")
        self.logging.info(f"New Drug from DB: {new_drug_db}")

        # S3. Select new drug if required also based on substitution allowed or not
        substitution_allowed = rx_data.get("SubstitutionAllowed", True)
        self.logging.info(f"Substitution Allowed?: {substitution_allowed}")

        if change_drug:
            step_status, drop_off_screen, rx_inactive = self._search_rx(
                rx_data, new_drug_db, select_type, substitution_allowed
            )
            if not step_status:
                return False, pack_size, change_drug

        if not drop_off_screen:
            msg = "Not on the Drop Off screen. Please retry, and if the issue persists, contact support."
            self.logging.error(msg)
            self.response_message = msg
            return False, pack_size, change_drug

        # S3.1 Check if there is any pop up for select already generic
        def avoid_generic_equivalent_pop_up():
            search_for = ["select an option", "product is available"]
            look_in_grids = [1, 2]
            search_result = self._find_words_positions(search_for, look_in_grids)
            search_set = set(search_for)

            for w in search_result:
                if w.get("word") in search_set and w.get("positions"):
                    self.ui_action.action("c")
                    self.ui_action.sleep()
                    break

        avoid_generic_equivalent_pop_up()

        # S4. Look for generic equivalent only is a drug has been selected and substitution allowed
        if change_drug and substitution_allowed:
            self._select_alternative_drug(select_type)

        # S4.1 Check if there is any pop up for select already generic
        avoid_generic_equivalent_pop_up()

        # S6. Collect final selected drug profile data and check it
        dispense_in_pack_size = rx_data.get("PackSize", False)
        if dispense_in_pack_size:
            selected_drug_info = self._get_drug_profile_data(pack_size_only=True)
            pack_size = selected_drug_info["pack_size"]

        return True, pack_size, change_drug

    def _get_drug_profile_data(self, pack_size_only: bool = False):

        drug_profile_data = {}

        self.ui_action.ctrl_hotkey("d")
        self.ui_action.action("enter")

        current_screen = self._get_current_screen(looking_for=["drug_profile"])

        if current_screen != "drug_profile":
            self.response_message = "Unable to open the drug profile. Please try again."
            return drug_profile_data

        for _ in range(self.default_retry):
            self.ui_action.sleep()
            is_pop_up = self._check_pop_up_window(labels=["OK"])
            if is_pop_up:
                continue

            break

        if not pack_size_only:
            self.ui_action.copy()
            drug_name = pyperclip.paste()
            self.logging.info(f"Drug Name: {drug_name}")

            self.ui_action.action("tab")
            self.ui_action.copy()
            generic_name = pyperclip.paste()
            self.logging.info(f"Generic Name: {generic_name}")

            self.ui_action.action("tab")
            self.ui_action.copy()
            description = pyperclip.paste()
            self.logging.info(f"Description: {generic_name}")
        else:
            drug_name, generic_name, description = ["" for _ in range(3)]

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

        self.logging.info(f"Drug Pack Size: {pack_size}")

        if not pack_size_only:
            if din_pos:
                px, py = din_pos
                px += self.element_pos["kroll_window"][0]
                py += self.element_pos["kroll_window"][1]

                self.ui_action.click_at(px, py)
            else:
                [self.ui_action.action("tab") for _ in range(16)]

            self.ui_action.sleep()
            self.ui_action.action("tab")
            self.ui_action.copy()
            din = pyperclip.paste()
            self.logging.info(f"Drug DIN: {din}")

            self.ui_action.action("tab")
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

            updated_drugs = pharmacy_drugs.update_details(
                self.pharmacy_id, din,
                description=description, form=form, strength=strength, route=route
            )
            self.logging.info(f"Drug Update Status: {updated_drugs}")

            if len(updated_drugs["items"]):
                drug_profile_data = updated_drugs["items"][0]
                drug_profile_data["pack_size"] = pack_size
            else:
                self.response_message = (f"Unable to update the drug database, "
                                         f"or DIN {din} is not available in the database.")

        else:
            drug_profile_data = {
                "pack_size": pack_size
            }

        self.ui_action.action("f11")
        current_screen = self._get_current_screen(looking_for=["drop_off"])
        if current_screen != "drop_off":
            self.response_message = ("Not on the Drop Off screen. "
                                     "Please retry, and if the issue persists, contact support.")

        return drug_profile_data

    def _search_rx(self, rx_data: dict, new_drug_db: dict, select_type: str, substitution_allowed: bool):
        rx_found = False
        rx_inactive = False
        drop_off_screen = True

        rx_status = rx_data.get("Status", "Not-Found")
        searched_with = "generic" if substitution_allowed else "brand"
        rx_name = rx_data.get("GenericName", "") if substitution_allowed else rx_data.get("BrandName", "")
        if not self.full_rx_in_drug_search:
            rx_name = rx_name.split()[0].split('/')[0]

        rx_strength = f"{rx_data.get("Strength", "")}".replace(" ", "")
        rx_strength = self._first_numeric(rx_strength)
        if select_type == "regular" and new_drug_db:
            rx_search = new_drug_db.get("din", "")
        else:
            rx_name = rx_name if rx_status != "Not-Found" else self._first_word(rx_name)
            rx_search = f"{rx_name},{rx_strength}" if rx_strength else rx_name

        self.logging.info(f"First attempt drug search using `{rx_search}`")
        self.ui_action.ctrl_hotkey("d")
        self.ui_action.ctrl_hotkey("a")
        self.ui_action.action("backspace")

        if not rx_search or rx_search.strip() == ",":
            self.response_message = "Not found any data for drug search."
            return rx_found, drop_off_screen, rx_inactive

        self.ui_action.write_text(text=rx_search)
        self.ui_action.sleep(0.5)
        self.ui_action.action("enter")
        self.ui_action.sleep()

        current_screen = self._get_current_screen(looking_for=["drop_off", "drug_search_list", "drug_profile"])
        if current_screen != "drop_off":
            drop_off_screen = False

        if current_screen in ["drop_off", "drug_profile"]:
            self.logging.info(f"Found RX directly - {rx_search}.")
            rx_found = True

        elif current_screen == "drug_search_list":

            table_of = "drug"
            records_available = self._check_records_availabiltiy(table_of)

            if not records_available:
                self.ui_action.ctrl_hotkey("a")
                self.ui_action.action("enter")
                self.ui_action.sleep()
                records_available = self._check_records_availabiltiy(table_of)
                if records_available:
                    rx_inactive = True
                else:
                    self.ui_action.ctrl_hotkey("a")

            if not records_available:
                searched_with = "brand"
                rx_name = rx_data.get("BrandName", "")
                if not self.full_rx_in_drug_search:
                    rx_name = rx_name.split()[0].split('/')[0]

                new_rx_name = rx_name if rx_status != "Not-Found" else self._first_word(rx_name)
                new_rx_search = f"{new_rx_name},{rx_strength}" if rx_strength else new_rx_name

                if not rx_search or rx_search.strip() == ",":
                    self.response_message = "Not found any data for drug search."
                    return rx_found, drop_off_screen, rx_inactive

                self.logging.info(f"Second attempt drug search using `{new_rx_search}`")
                if new_rx_search == rx_search:
                    self.logging.info(f"Not performing 2nd attempt because searching strings are same")
                else:
                    for _ in range(len(rx_search)):
                        self.ui_action.action("backspace")
                    self.ui_action.sleep()

                    self.ui_action.write_text(new_rx_search)
                    self.ui_action.action("enter")
                    self.ui_action.sleep()
                    records_available = self._check_records_availabiltiy(table_of)

            if not records_available:
                self.ui_action.ctrl_hotkey("a")
                self.ui_action.action("enter")
                self.ui_action.sleep()
                records_available = self._check_records_availabiltiy(table_of)
                if records_available:
                    rx_inactive = True
                else:
                    self.ui_action.ctrl_hotkey("a")

            if records_available:

                def merge_form_with_next(df: pd.DataFrame, form_col: str = "Form") -> pd.DataFrame:
                    """
                    If the column immediately after `form_col` has no header (''/NaN/'Unnamed: x'),
                    merge its values into `form_col` and drop that empty column.
                    """
                    cols = list(df.columns)
                    if form_col not in cols:
                        return df  # nothing to do

                    i = cols.index(form_col)
                    if i + 1 >= len(cols):
                        return df  # no next column

                    next_name = cols[i + 1]
                    is_empty_name = (
                            pd.isna(next_name)
                            or str(next_name).strip() == ""
                            or str(next_name).lower().startswith("unnamed")
                    )

                    if is_empty_name:
                        left = df[form_col].fillna("").astype(str)
                        right = df[next_name].fillna("").astype(str)
                        # join, collapse repeated spaces, and trim
                        df[form_col] = (left + right).str.replace(r"\s+", " ", regex=True).str.strip()
                        df = df.drop(columns=[next_name])

                    return df

                screenshot = self.ui_action.screenshot()
                ui_web_agent = UIAnalysis(screenshot, logger=self.logging)
                table_status, _, _, table_df = ui_web_agent.extract_table_data(table_of)

                table_data_df = merge_form_with_next(table_df)
                self.logging.info(f"Clean Drug Table: \n{table_data_df.to_markdown()}")

                table_data = table_data_df.T.to_dict()

                if table_status == "failed":
                    self.response_message = ("Please check the columns in the drug search list. "
                                             "Unable to extract tabular data.")
                else:
                    # collect details of new drug asked for
                    new_rx_generic = rx_data.get("GenericName", "")
                    new_rx_brand = rx_data.get("BrandName", "")
                    new_rx_strength = rx_data.get("Strength", "")
                    new_rx_form = rx_data.get("Form", "")

                    new_rx = {
                        "generic_name": new_rx_generic,
                        "brand_name": new_rx_brand,
                        "strength": new_rx_strength,
                        "form": new_rx_form
                    }

                    self.logging.info(f"Looking for Drug (in table): {new_rx}")

                    row_num = self._select_row_from_drug_list(table_data, new_rx, substitution_allowed, searched_with)
                    self.logging.info(f"Selecting row number: {row_num}")
                    [self.ui_action.action('down') for _ in range(row_num)]
                    self.ui_action.action("enter")

                    rx_found = True

            else:
                self.response_message = (f"No prescription available for '{rx_search}'. "
                                         f"Please update the correct record in the form.")

        for _ in range(self.default_retry):
            self.ui_action.sleep()
            is_pop_up = self._check_pop_up_window(labels=["OK"])
            if is_pop_up:
                continue

            if current_screen == "drop_off":
                drop_off_screen = True
                break

            self.ui_action.action("f11")
            current_screen = self._get_current_screen(looking_for=["drop_off"], retry=1)

        return rx_found, drop_off_screen, rx_inactive

    def _select_row_from_drug_list(self, table_data, new_rx, substitution_allowed, searched_with):
        """Select best matching drug from table_data using weighted similarity scoring."""

        # Build records with normalized DINs and DB lookups
        records = []
        missing_dins = []

        for record in table_data.values():
            din = re.sub(r"\D", "", str(record["DIN"])).zfill(8)

            db_records = pharmacy_drugs.get_by_din(self.pharmacy_id, din)
            drug_db = next((r for r in db_records if r.get("is_active")), db_records[0] if db_records else {})

            rc_strength = record["Strength"]
            rc_form = record["Form"] or drug_db.get("form", "")
            if rc_form:
                result = drug_forms.resolve_drug_form(rc_form)
                rc_form = result.standard_form

            drug_generic = ""
            drug_brand = ""

            if drug_db:
                rc_strength = rc_strength or drug_db.get("strength", "")
                drug_generic = drug_db.get("generic_name", "")
                drug_brand = drug_db.get("brand_name", "")
            else:
                missing_dins.append(din)

                if record.get("GenericName"):
                    fallback_db = pharmacy_drugs.search_by_generic(self.pharmacy_id, record["GenericName"])
                    drug_generic = fallback_db[0].get("generic_name", "") if fallback_db else ""

                if record.get("BrandName"):
                    fallback_db = pharmacy_drugs.search_by_brand(self.pharmacy_id, record["BrandName"])
                    drug_brand = fallback_db[0].get("brand_name", "") if fallback_db else ""

            rc_strength = rc_strength.replace(" ", "")

            records.append({
                "DIN": din,
                "GenericName": drug_generic,
                "BrandName": drug_brand,
                "Strength": rc_strength,
                "Form": "TAB (Tablet)" if "caplet" in rc_form.lower() else rc_form,
                "Pack Size": record["Pack Size"],
                "OnHand": record["On Hand"],
                "CombinationDrug": self.is_combination_drug(drug_generic, rc_strength)
            })

        self.logging.info(f"Drugs List Count: {len(records)}")
        drugs_df = pd.DataFrame(records)

        if drugs_df.empty:
            self.response_message = f"DIN(s) {','.join(missing_dins)} missing in database — please update drug data."
            return 0

        if missing_dins:
            self.rx_comment += f" Missing DIN(s) {','.join(missing_dins)} in Drug Search;"

        # Filter by combination drug type
        asked_generic_name = new_rx.get("generic_name")
        asked_strength = new_rx.get("strength")
        asked_combination_drug = self.is_combination_drug(asked_generic_name, asked_strength)

        search_list = drugs_df[drugs_df["CombinationDrug"] == asked_combination_drug].copy()
        if search_list.empty:
            search_list = drugs_df.copy()

        # Normalize OnHand values to numeric (empty becomes 0)
        search_list["OnHand"] = pd.to_numeric(
            search_list["OnHand"].astype(str).str.replace(",", "").str.strip(),
            errors="coerce"
        ).fillna(0)

        # Normalize HCL in drug names
        search_list['GenericName'] = search_list['GenericName'].apply(self.normalize_hcl)
        search_list['BrandName'] = search_list['BrandName'].apply(self.normalize_hcl)

        # Determine search column and weights
        if not substitution_allowed and searched_with == "brand":
            col_name = "BrandName"
            asked_name = new_rx["brand_name"]
            weight_name, weight_strength, weight_form = 0.50, 0.30, 0.20
            self.logging.info("Using BRAND search: Name=50%, Strength=30%, Form=20%")
        else:
            col_name = "GenericName"
            asked_name = new_rx["generic_name"]
            weight_name, weight_strength, weight_form = 0.40, 0.40, 0.20
            self.logging.info("Using GENERIC search: Name=40%, Strength=40%, Form=20%")

        asked_name = self.normalize_hcl(asked_name)
        asked_form = new_rx.get("form")

        # Form normalization function
        def form_key(fs: str) -> str:
            fs = str(fs or '')
            if self.drug_filter_using_full_form:
                return fs.strip().lower()
            m = re.match(r'[A-Za-z]+', fs)
            return (m.group(0) if m else fs.strip()).lower()

        # Calculate similarity scores
        search_list["NameSimilarity"] = search_list[col_name].str.lower().apply(
            lambda x: self._words_similarity(x, asked_name, col_name)
        )
        search_list["StrengthSimilarity"] = search_list["Strength"].str.lower().apply(
            lambda x: self._words_similarity(x, asked_strength, "Strength")
        )
        search_list["FormSimilarity"] = search_list["Form"].apply(form_key).apply(
            lambda x: self._words_similarity(x, asked_form, "Form")
        )

        # Calculate weighted composite score
        search_list["CompositeScore"] = (
                (search_list["NameSimilarity"] * weight_name) +
                (search_list["StrengthSimilarity"] * weight_strength) +
                (search_list["FormSimilarity"] * weight_form)
        )

        self.logging.info("\nComposite Scores:")
        for idx, row in search_list.iterrows():
            self.logging.info(
                f"DIN {row['DIN']}: Score={row['CompositeScore']:.4f} "
                f"(Name={row['NameSimilarity']:.2f}, Strength={row['StrengthSimilarity']:.2f}, "
                f"Form={row['FormSimilarity']:.2f})"
            )

        # Filter top candidates (within 1% tolerance of max score)
        max_score = search_list["CompositeScore"].max()
        top_candidates = search_list[search_list["CompositeScore"] >= (max_score - 0.01)].copy()

        self.logging.info(f"\nTop candidates (score >= {max_score - 0.01:.4f}):")
        self.logging.info(
            f"{top_candidates[['DIN', col_name, 'Strength', 'Form', 'CompositeScore', 'OnHand']].to_markdown()}"
        )

        # Select drug with maximum OnHand from top candidates
        selected_drug = top_candidates.loc[top_candidates["OnHand"].idxmax()].to_dict()

        self.logging.info(
            f"\nSelected: DIN={selected_drug['DIN']}, {col_name}={selected_drug[col_name]}, "
            f"Score={selected_drug['CompositeScore']:.4f}, OnHand={selected_drug['OnHand']:.0f}"
        )

        # Find row number in original table_data
        for rc_idx, (key, rc) in enumerate(table_data.items()):
            if rc["DIN"] == selected_drug["DIN"] and rc["Pack Size"] == selected_drug["Pack Size"]:
                return rc_idx

        return 0

    def _select_row_from_drug_list_old(self, table_data, new_rx, substitution_allowed, searched_with):
        """Select best matching drug from table_data based on new_rx criteria."""

        # Step 1: Build records with normalized DINs and DB lookups
        records = []
        missing_dins = []

        for key in table_data:
            record = table_data[key]
            din = re.sub(r"\D", "", str(record["DIN"])).zfill(8)
            table_data[key]["DIN"] = din

            # Fetch drug from database
            db_records = pharmacy_drugs.get_by_din(self.pharmacy_id, din)
            drug_db = next((r for r in db_records if not r["is_active"]), db_records[0] if db_records else {})

            # Resolve form and strength
            rc_strength = record["Strength"]
            rc_form = record["Form"] or drug_db.get("form", "")
            result = drug_forms.resolve_drug_form(rc_form)
            rc_form, form_score = result.standard_form, result.score
            self.logging.info(f"Standard Form: `{rc_form}` ({form_score}) for `{record['Form']}`")

            # Get drug names and route
            drug_route = drug_db.get("route", "")

            if drug_db:
                self.logging.info(f"Found DB info using {din}: {drug_db}")
                rc_strength = rc_strength or drug_db.get("strength", "")
                drug_generic = drug_db.get("generic_name", "")
                drug_brand = drug_db.get("brand_name", "")
            else:
                missing_dins.append(din)
                self.logging.info(f"Not-Found DB info using {din}")

                # Fallback: search by generic/brand
                fallback_db = pharmacy_drugs.search_by_generic(self.pharmacy_id, record["GenericName"])
                drug_generic = fallback_db[0].get("generic_name", "") if fallback_db else ""
                self.logging.info(f"Found DB info using (Generic) {record['GenericName']}: {fallback_db}")

                fallback_db = pharmacy_drugs.search_by_brand(self.pharmacy_id, record["BrandName"])
                drug_brand = fallback_db[0].get("brand_name", "") if fallback_db else ""
                self.logging.info(f"Found DB info using (Brand) {record['BrandName']}: {fallback_db}")

            rc_strength = rc_strength.replace(" ", "")
            # Build record
            rx_row = {
                "DIN": din,
                "GenericName": drug_generic,
                "BrandName": drug_brand,
                "Strength": rc_strength,
                "Form": rc_form,
                "Route": drug_route,
                "Pack Size": record["Pack Size"],
                "OnHand": record["On Hand"],
                "Active": True,
                "CombinationDrug": self.is_combination_drug(drug_generic, rc_strength)
            }
            records.append(rx_row)

        self.logging.info(f"Drugs List Count: {len(records)}")
        drugs_df = pd.DataFrame(records)
        self.logging.info(f"Drugs List:\n{drugs_df.to_markdown()}")

        # Handle missing DINs
        if drugs_df.empty:
            self.response_message = f"DIN(s) {','.join(missing_dins)} missing in database — please update drug data."
            return 0

        if missing_dins:
            self.rx_comment += f" Missing DIN(s) {','.join(missing_dins)} in Drug Search;"

        # Step 2: Filter by combination drug type
        asked_generic_name = new_rx.get("generic_name")
        asked_strength = new_rx.get("strength").replace(" ", "").replace("-", "/")
        asked_combination_drug = self.is_combination_drug(asked_generic_name, asked_strength)
        self.logging.info(f"Asked Combination Drug? ({asked_generic_name},{asked_strength}): {asked_combination_drug}")

        search_list = drugs_df[drugs_df["CombinationDrug"] == asked_combination_drug].copy()
        self.logging.info(f"# of Drugs to search: {search_list.shape[0]}")

        if search_list.empty:
            search_list = drugs_df.copy()
            self.logging.info(f"# of Drugs to search (fallback): {search_list.shape[0]}")

        # Step 3: Filter by strength similarity
        search_list["Strength"] = search_list["Strength"].str.lower()
        unique_strengths = search_list["Strength"].unique()

        strength_scores = {
            strength: self._words_similarity(strength, asked_strength, "Strength")
            for strength in unique_strengths
        }
        self.logging.info(f"Strength Similarities: {strength_scores}")

        max_score = max(strength_scores.values())
        top_strengths = {s for s, score in strength_scores.items() if score == max_score}
        self.logging.info(f"Proceeding with Strength(s): {', '.join(sorted(top_strengths))} ({max_score})")

        search_list = search_list[search_list["Strength"].isin(top_strengths)]
        self.logging.info(f"# of Drugs after strength filter: {search_list.shape[0]}")

        # Step 4: Filter by form similarity
        def form_key(fs: str) -> str:
            fs = str(fs or '')
            if self.drug_filter_using_full_form:
                return fs.strip().lower()
            m = re.match(r'[A-Za-z]+', fs)
            return (m.group(0) if m else fs.strip()).lower()

        asked_form = new_rx.get("form")
        search_list["Form"] = search_list["Form"].apply(form_key)
        unique_forms = search_list["Form"].unique()

        form_scores = {
            form: self._words_similarity(form, asked_form, "Form")
            for form in unique_forms
        }
        self.logging.info(f"Form Similarities: {form_scores}")

        max_score = max(form_scores.values())
        top_forms = {f for f, score in form_scores.items() if score == max_score}
        self.logging.info(f"Proceeding with Form(s): {', '.join(sorted(top_forms))} ({max_score})")

        search_list = search_list[search_list["Form"].isin(top_forms)]
        self.logging.info(f"# of Drugs after form filter: {search_list.shape[0]}")

        # Step 5: Filter by drug name similarity
        col_name = "BrandName" if (not substitution_allowed and searched_with == "brand") else "GenericName"
        asked_name = new_rx["brand_name"] if col_name == "BrandName" else new_rx["generic_name"]

        search_list[col_name] = search_list[col_name].str.lower()
        unique_names = search_list[col_name].unique()

        name_scores = {
            name: self._words_similarity(name, asked_name, col_name)
            for name in unique_names
        }
        self.logging.info(f"{col_name} Similarities: {name_scores}")

        max_score = max(name_scores.values())
        top_names = {n for n, score in name_scores.items() if score == max_score}
        self.logging.info(f"Most Similar {col_name}(s): {', '.join(sorted(top_names))} ({max_score})")

        search_list = search_list[search_list[col_name].isin(top_names)]
        self.logging.info(f"# of Drugs after {col_name} filter: {search_list.shape[0]}\n{search_list.to_markdown()}")

        # Step 6: Select drug with maximum OnHand quantity
        search_list["OnHand"] = pd.to_numeric(
            search_list["OnHand"].astype(str).str.replace(",", "").str.strip(),
            errors="coerce"
        ).fillna(0)

        selected_drug = search_list.loc[search_list["OnHand"].idxmax()].to_dict()
        self.logging.info(f"Final Selected Drug: {selected_drug}")

        # Step 7: Find row number in original table_data
        for rc_idx, key in enumerate(table_data):
            rc = table_data[key]
            if rc["DIN"] == selected_drug["DIN"] and rc["Pack Size"] == selected_drug["Pack Size"]:
                return rc_idx

        return 0

    def _select_alternative_drug(self, search_method) -> None:
        self.logging.info(f"Selecting alternative drug using `{search_method}`")
        self.ui_action.alt_hotkey("g")

        manager = WinSoftwareManager(keyword="", logger=self.logging)

        for _ in range(self.default_retry):
            self.ui_action.sleep()
            current_window = manager.get_active_window_info()
            current_window_title = current_window.get("title")
            self.logging.info(f"[ATTACH Rx] Current Window: {current_window_title}")

            if current_window.get("geometry") == self.element_pos["kroll_window"]:
                continue

            if "Drug Formulary" in current_window_title:

                if search_method == "brand":
                    self.ui_action.bottom_of_list()
                    self.ui_action.action("enter")

                else:
                    # Collect all generic equivalent records
                    seen = set()
                    unique_records = []

                    current_screenshot = self.ui_action.screenshot()
                    ui_web_agent = UIAnalysis(current_screenshot, logger=self.logging)
                    table_status, table_message, table_data, _ = ui_web_agent.extract_table_data("generic_equivalent")

                    if "no record" not in table_message:
                        self.ui_action.top_of_list()
                        self.ui_action.action(['down'] * 7)
                        self.ui_action.sleep()
                        current_screenshot = self.ui_action.screenshot()

                        retry_count = max(1, int(self.default_retry / 3))

                        for _ in range(self.default_retry):
                            table_data = {}

                            # Collect records from current screenshot
                            for _ in range(retry_count):
                                ui_web_agent = UIAnalysis(current_screenshot, logger=self.logging)
                                table_status, table_message, table_data, _ = ui_web_agent.extract_table_data(
                                    "generic_equivalent")

                                if "no record" in table_message:
                                    break

                            if table_status == "failed":
                                self.rx_comment += " GE Table Error;"

                            if not table_data:
                                break

                            # Append unique records
                            records = self._update_ocr_records_din([table_data[key] for key in table_data])
                            for record in records:
                                din = record.get("DIN")
                                if din and din not in seen:
                                    seen.add(din)
                                    unique_records.append(record)

                            if len(records) < 8:
                                break

                            # Scroll down and check similarity
                            self.ui_action.action(['down'] * 8)
                            self.ui_action.sleep()

                            last_screenshot = current_screenshot
                            current_screenshot = self.ui_action.screenshot()

                            # Compare lower half of screenshots
                            last_array = np.asarray(last_screenshot)[..., :3]
                            curr_array = np.asarray(current_screenshot)[..., :3]
                            h = last_array.shape[0] // 2

                            similarity = np.all(last_array[h:] == curr_array[h:], axis=2).mean()
                            self.logging.info(f"Screens Similarity: {similarity}")

                            if similarity >= 0.99:
                                break

                        self.ui_action.top_of_list(len(unique_records) + 2)
                        self.logging.info(f"Alternative Drugs Count: {len(unique_records)}")

                    # Process and select best alternative
                    if unique_records:
                        df = pd.DataFrame(unique_records)
                        self.logging.info(f"Generic Equivalents:\n{df.to_markdown()}")

                        # Normalize columns
                        df["On Hand"] = df["On Hand"].astype(str).str.replace(",", "", regex=False).str.strip()
                        df[["On Hand", "Pri", "Unit Cost"]] = df[["On Hand", "Pri", "Unit Cost"]].apply(
                            pd.to_numeric, errors="coerce"
                        ).fillna(0)

                        # Find max on hand record
                        max_record = df.loc[df["On Hand"].idxmax()].to_dict()
                        self.logging.info(f"Record with Max-OnHand: {max_record}")

                        # Find priority records
                        priority_df = df[df["Pri"] == 1]
                        self.logging.info(f"Records with Priority: {priority_df.to_dict(orient='records')}")

                        # Select best alternative
                        selected_alt_drug = max_record
                        if search_method in {"priority", "regular"} and not priority_df.empty and (
                                priority_df["On Hand"] > 0).any():
                            selected_alt_drug = priority_df.sort_values(
                                ["On Hand", "Unit Cost"], ascending=[False, True]
                            ).iloc[0].to_dict()

                        self.logging.info(f"Selected Alternative Drug: {selected_alt_drug}")

                        # Navigate to selected row
                        row_num = next(
                            (idx for idx, rc in enumerate(unique_records) if rc["DIN"] == selected_alt_drug["DIN"]), 0)
                        self.logging.info(f"Selecting row number: {row_num}")
                        [self.ui_action.action('down') for _ in range(row_num)]
                        self.ui_action.action("enter")

                break

        for _ in range(self.default_retry):
            self.ui_action.sleep()
            current_window = manager.get_active_window_info()
            self.logging.info(f"[ATTACH Rx] Current Window: {current_window.get('title')}")

            if "Drug Formulary" not in current_window.get("title"):
                break

            self.ui_action.action("esc")

    def _select_existed_rx(self, rx_data: dict) -> tuple[bool, dict]:
        current_drug = {}

        self.ui_action.action("f3")
        current_screen = self._get_current_screen(looking_for=["patient_profile"])
        if current_screen == "patient_profile":
            for _ in range(self.default_retry):
                is_pop_up = self._check_pop_up_window(labels=["OK"])
                if is_pop_up:
                    continue

                break

            # function to get table data from patient profile
            def _get_patient_filtered_rxs(rx_search) -> tuple[bool, dict]:
                self.ui_action.sleep()
                last_screenshot = self.ui_action.screenshot()
                last_similarity = float(-1.0)

                self.ui_action.shift_hotkey("f3")
                self.ui_action.alt_hotkey("o")
                self.ui_action.action("f")

                self.logging.info(f"Filtering All Rxs using: {rx_search}")
                self.ui_action.write_text(text=rx_search)

                for _ in range(2):
                    self.ui_action.action("tab")
                self.ui_action.action("space")
                self.ui_action.sleep()

                for _ in range(self.default_retry):
                    current_screenshot = self.ui_action.screenshot()

                    # convert them into array and check there similarity
                    last_screenshot_array = np.asarray(last_screenshot)[..., :3]
                    current_screenshot_array = np.asarray(current_screenshot)[..., :3]

                    h = last_screenshot_array.shape[0] // 2
                    a_lower = last_screenshot_array[h:]
                    b_lower = current_screenshot_array[h:]

                    equal_pixels = np.all(a_lower == b_lower, axis=2)
                    similarity = equal_pixels.mean()
                    self.logging.info(f"Screens Similarity: {similarity}")

                    if round(similarity, 3) == round(last_similarity, 3):
                        break

                    last_similarity = copy.copy(similarity)
                    last_screenshot = current_screenshot.copy()
                    self.ui_action.sleep()

                table_of = "patient_drug"

                screenshot = self.ui_action.screenshot()
                ui_web_agent = UIAnalysis(screenshot, logger=self.logging)
                table_status, _, table_data, _ = ui_web_agent.extract_table_data(table_of)

                return table_status, table_data

            # get rx-status
            rx_status = rx_data.get("Status", "Not-Found")
            self.logging.info(f"Rx Status: {rx_status}")

            filtered_with = "generic"
            rx_name = rx_data["GenericName"]
            if not self.full_rx_in_copy_over:
                rx_name = rx_name.split()[0].split('/')[0]

            filter_rxs_with = rx_name if rx_status != "Not-Found" else self._first_word(rx_name)

            patient_rxs_status, patient_rxs = _get_patient_filtered_rxs(filter_rxs_with)

            # if no record found filter patient profile using brand name
            if not patient_rxs:
                self.logging.info(f"No record found using `{filter_rxs_with}` in patient profile.")

                filtered_with = "brand"
                rx_name = rx_data["BrandName"]
                if not self.full_rx_in_copy_over:
                    rx_name = rx_name.split()[0].split('/')[0]

                filter_rxs_with_brand = rx_name if rx_status != "Not-Found" else self._first_word(rx_name)

                if filter_rxs_with_brand != filter_rxs_with:
                    patient_rxs_status, patient_rxs = _get_patient_filtered_rxs(filter_rxs_with_brand)
                else:
                    self.logging.info(f"Not filtering with brand `{filter_rxs_with_brand}` since both are same.")

            # if columns are incorrect
            if not patient_rxs_status:
                self.response_message = ("Please check the columns in the patient profile Rxs. "
                                         "Unable to extract tabular data.")

                return False, current_drug

            # if filtered table is available
            if patient_rxs:
                self.logging.info(f"Filtered Rxs Count: {len(patient_rxs.keys())}")

                # collect unique din records
                unique_records = []
                seen_dins = set()
                missing_dins = []
                for key in patient_rxs:
                    record = patient_rxs[key]
                    digits = re.sub(r"\D", "", str(record["DIN"]))
                    din = str(digits).zfill(8)
                    patient_rxs[key]["DIN"] = din

                    if din not in seen_dins:
                        seen_dins.add(din)

                        db_records = pharmacy_drugs.get_by_din(self.pharmacy_id, din)
                        drug_db = next((r for r in db_records if not r["is_active"]), db_records[0] if db_records else {})
                        if drug_db:
                            form_val = drug_db.get("form", "") or ""
                            m = re.match(r"^\w+", form_val)
                            drug_db["form"] = m.group() if m else form_val
                            self.logging.info(f"Found DB info using {din}: {drug_db}")

                        else:
                            missing_dins.append(din)
                            self.logging.info(f"Not-Found DB info using {din}")

                            ocr_generic_name = record.get("GenericName", "")
                            generic_name, cd_strength, _ = self.split_drug_string(ocr_generic_name)

                            ocr_brand_name = record.get("BrandName", "")
                            brand_name, _, _ = self.split_drug_string(ocr_brand_name)

                            drug_db = {
                                "generic_name": generic_name,
                                "brand_name": brand_name,
                                "strength": cd_strength
                            }

                        d_status = re.sub(r"\s+", " ", record.get("Status", ""))

                        if not d_status:
                            d_rc_status = "blank"
                        else:

                            d_rc_status = "other"
                            copied_score = 1.0 if "copied" in d_status.lower() else self._words_similarity(
                                "copied", d_status, "Status"
                            )

                            if copied_score < 0.90:
                                rx_status_similarity = [{
                                    pob_status: self._words_similarity(
                                            pob_status, d_status, "Status"
                                        )
                                    } for pob_status in self.patient_profile_drug_status
                                ]
                                self.logging.info(f"Status Similarities: {rx_status_similarity}")
                                closet_status, sim_score = max(
                                    ((k, v) for d in rx_status_similarity for k, v in d.items()),
                                    key=lambda x: x[1]
                                )
                                self.logging.info(f"Found Status: {closet_status} ({sim_score})")

                                if "inact" in d_status and closet_status != "transferred out (inact)":
                                    d_rc_status = "inact"
                                elif sim_score > 0.6:
                                    d_rc_status = closet_status

                        rx_form = drug_db.get("form", "")
                        drug_names = (drug_db.get("generic_name", "") + drug_db.get("brand_name", "")).lower()
                        if "ramipril" in drug_names:
                            rx_form = "TAB"

                        rx_row = {
                            "Status": d_status,
                            "SRef": d_rc_status,
                            "SPriority": self.patient_profile_drug_priority[d_rc_status],
                            "U": record.get("U", ""),
                            "DIN": din,
                            "Days": record.get("Days", ""),
                            "Due": record.get("Due", ""),
                            "Ago": record.get("Ago", ""),
                            "Doctor": record.get("Doctor", ""),
                            "GenericName": drug_db.get("generic_name", ""),
                            "BrandName": drug_db.get("brand_name", ""),
                            "Strength": drug_db.get("strength", "").replace(" ", ""),
                            "Form": rx_form,
                            "Route": drug_db.get("route", ""),
                            "Active": drug_db.get("is_active", False),
                        }

                        rx_row["CombinationDrug"] = self.is_combination_drug(rx_row["GenericName"], rx_row["Strength"])

                        unique_records.append(rx_row)

                self.logging.info(f"Unique Rxs Count: {len(unique_records)}")
                existed_rx_db = pd.DataFrame(unique_records)
                self.logging.info(f"Unique Rxs: \n{existed_rx_db.to_markdown()}")

                missing_dins = ",".join(missing_dins)
                if existed_rx_db.empty:
                    self.response_message = f"DIN(s) {missing_dins} missing in database — please update drug data."
                    return False, current_drug

                if missing_dins:
                    self.rx_comment += f" Missing DIN(s) {missing_dins} in patient's profile Rxs;"

                existed_rx_db = existed_rx_db[existed_rx_db["SPriority"] != -1].reset_index(drop=True)
                if not existed_rx_db.empty:
                    # collect relevant drugs to search - combination or regular drugs
                    asked_generic_name = rx_data.get("GenericName", "")
                    rx_strength = rx_data.get("Strength", "")
                    asked_combination_drug = self.is_combination_drug(asked_generic_name, rx_strength)
                    self.logging.info(
                        f"Asked Combination Drug? ({asked_generic_name},{rx_strength}):{asked_combination_drug}"
                    )

                    search_list = existed_rx_db[existed_rx_db["CombinationDrug"] == asked_combination_drug].copy()
                    self.logging.info(f"# of Drugs to search: {search_list.shape[0]}")

                    if not search_list.empty:
                        # Apply to dataframe columns
                        rx_name = self.normalize_hcl(rx_name)
                        search_list['GenericName'] = search_list['GenericName'].apply(self.normalize_hcl)
                        search_list['BrandName'] = search_list['BrandName'].apply(self.normalize_hcl)

                        # filter using form
                        asked_form = rx_data.get("Form", "")
                        asked_form = asked_form.split("(")[0]

                        unique_forms = search_list["Form"].unique()
                        rxs_forms_similarity = [
                            {uq_rx_form: self._words_similarity(uq_rx_form, asked_form, "Form")}
                            for uq_rx_form in unique_forms
                        ]
                        self.logging.info(f"Unique Forms Similarities: {rxs_forms_similarity}")
                        max_score = max(score for d in rxs_forms_similarity for score in d.values())
                        top_forms = {form for d in rxs_forms_similarity for form, score in d.items() if
                                     score == max_score}
                        self.logging.info(
                            f"Proceeding with Form(s): {', '.join(sorted(top_forms))} (score={max_score})")

                        search_list = search_list[search_list["Form"].isin(top_forms)]
                        self.logging.info(f"# of Drugs to search after form filter: {search_list.shape[0]}")

                        if max_score > 0.5:
                            col_name = "BrandName" if filtered_with == "brand" else "GenericName"
                            unique_drug_names = search_list[col_name].unique()

                            rxs_generics_similarity = [
                                {
                                    uq_drug_name: self._words_similarity(
                                        uq_drug_name, rx_name, filtered_with.upper()
                                    )
                                } for uq_drug_name in unique_drug_names
                            ]

                            self.logging.info(f"Unique {col_name} Similarities: {rxs_generics_similarity}")
                            max_score = max(score for d in rxs_generics_similarity for score in d.values())
                            top_names = {name for d in rxs_generics_similarity for name, score in d.items() if
                                         score == max_score}
                            self.logging.info(
                                f"Most Similar {col_name}(s): {', '.join(sorted(top_names))} ({max_score})")

                            if max_score < 0.7 and filtered_with == "generic":
                                filtered_with = "brand"
                                self.logging.info(f"Comparing `{rx_name}` against BrandName column.")

                                col_name = "BrandName"
                                unique_drug_names = search_list[col_name].unique()
                                rxs_generics_similarity = [
                                    {
                                        uq_drug_name: self._words_similarity(
                                            uq_drug_name, rx_name, filtered_with.upper()
                                        )
                                    } for uq_drug_name in unique_drug_names
                                ]

                                self.logging.info(f"Unique {col_name} Similarities: {rxs_generics_similarity}")
                                max_score = max(score for d in rxs_generics_similarity for score in d.values())
                                top_names = {name for d in rxs_generics_similarity for name, score in d.items() if
                                             score == max_score}

                                self.logging.info(
                                    f"Most Similar {col_name}(s): {', '.join(sorted(top_names))} ({max_score})")

                            # copy over most similar drug only if similarity greater then 70%
                            if max_score > 0.7:     # 0.7
                                search_list = search_list[search_list[col_name].isin(top_names)]
                                self.logging.info(
                                    f"# of Drugs to search after filter using drug name: {search_list.shape[0]}"
                                )
                                self.logging.info(
                                    f"Final filtered list on `{filtered_with}`:\n{search_list.to_markdown()}"
                                )

                                # Select the group with lowest SPriority value
                                groups = dict(tuple(search_list.groupby("SPriority")))
                                lowest_priority = min(groups.keys())
                                valid_drugs_df = groups[lowest_priority].reset_index(drop=True)

                                # Print the lowest SPriority value
                                self.logging.info(f"Highest Status Priority Found: {lowest_priority}")
                                self.logging.info(
                                    f"{valid_drugs_df.to_markdown()}"
                                )

                                if valid_drugs_df.shape[0] >= 2:
                                    # Group by strength
                                    unique_strengths = valid_drugs_df["Strength"].unique()
                                    rxs_strength_similarity = [{
                                        uq_rx_strength: self._words_similarity(
                                            uq_rx_strength, rx_strength, "Strength",
                                        )}
                                        for uq_rx_strength in unique_strengths
                                    ]
                                    self.logging.info(f"Unique Strength Similarities: {rxs_strength_similarity}")
                                    max_score = max(score for d in rxs_strength_similarity for score in d.values())
                                    top_strengths = {strength for d in rxs_strength_similarity for strength, score in
                                                     d.items() if score == max_score}

                                    self.logging.info(
                                        f"Most Similar Strength(s): {', '.join(sorted(top_strengths))} ({max_score})")

                                    valid_drugs_df = valid_drugs_df[valid_drugs_df["Strength"].isin(top_strengths)]
                                    self.logging.info(
                                        f"# of Drugs to search after filter using strength: {valid_drugs_df.shape[0]}"
                                    )
                                    self.logging.info(f"Final strength filtered list:\n{valid_drugs_df.to_markdown()}")

                                current_drug = valid_drugs_df.iloc[0].to_dict()
                                self.logging.info(f"Selecting record to copy-over: {current_drug}")

                                row_num = 0
                                for rc_idx, key in enumerate(patient_rxs):
                                    if patient_rxs[key]["DIN"] == current_drug["DIN"]:
                                        row_num = rc_idx
                                        break

                                self.logging.info(f"Selecting row number: {row_num}")
                                [self.ui_action.action('down') for _ in range(row_num)]

                                msg = (f"Copy Overed Rx: ({current_drug["BrandName"]},{current_drug["Strength"]}); "
                                       f"{current_drug["Ago"]} Days Ago")
                                self.logging.info(msg)
                                self.rx_comment += f" {msg};"

                                self.ui_action.action("y")

                            else:
                                msg = (f"Didn't copy over, closet {filtered_with} found ({format(max_score, ".2f")}): "
                                       f"{', '.join(sorted(top_names))}")
                                self.logging.info(msg)
                                self.rx_comment += f" {msg};"
                        else:
                            self.rx_comment += (f" Closet form found {', '.join(sorted(top_forms))}({max_score}) "
                                                f"for {asked_form};")
                    else:
                        tag = "combination" if asked_combination_drug else "non-combination"
                        self.rx_comment += f" No {tag} drugs, matched to {rx_name},{rx_strength};"
                else:
                    self.rx_comment += f" All records have `copied` in their status;"

        self.ui_action.action("f11")
        current_screen = self._get_current_screen(looking_for=["drop_off"])
        if current_screen == "drop_off":
            return True, current_drug

        self.response_message = "Something went wrong. Please try again, and if the issue persists, contact support."
        return False, current_drug

    def split_drug_string(self, drug_str: str):
        """
            Splits a drug string into (name, strength, form).

            Example:
                Gauze (4" x 4") MIS → ('Gauze (4" x 4")', '', 'MIS')
                Metformin 500mg TAB → ('Metformin', '500mg', 'TAB')
            """
        # Clean and split input
        drug_str = re.sub(r"\s+", " ", str(drug_str).strip())
        parts = drug_str.split()

        d_form = ""
        d_strength = ""

        # Step 1: FORM → must be all caps and alphabetic only
        if parts and parts[-1].isupper() and parts[-1].isalpha():
            d_form = parts.pop()

        # Step 2: STRENGTH → must contain a digit and be made of valid chars only
        if parts and VALID_STRENGTH_TOKEN.match(parts[-1]):
            d_strength = parts.pop()

        # Step 3: Remaining → NAME
        d_name = " ".join(parts).strip()

        parts = d_strength.split()
        cleaned = [p for p in parts if not re.search(r"[A-Z]", p)]
        d_strength = " ".join(cleaned).strip()
        d_strength = re.sub(r"[^a-zA-Z0-9]+$", "", d_strength)

        self.logging.info(f"Split Drug: {drug_str} -> [{d_name}], [{d_strength}], [{d_form}]")

        return d_name, d_strength, d_form

    def _rx_usage_update(self, rx_data: dict, pack_size: float, existed_rx: dict, drug_changed: bool) -> bool:

        # ---------- 1. Collect SIG Quantity, Refills and Days ----------
        if rx_data.get("PackSize", False) and pack_size:
            new_disp_qty = float(rx_data["Quantity"]) / float(pack_size)
            if new_disp_qty % 1 == 0:
                new_disp_qty = max(1, int(new_disp_qty))
            else:
                new_disp_qty = int(float(new_disp_qty)) + 1

            self.logging.info(f"Old Disp QTY: {rx_data["Quantity"]}")
            quantity = format(new_disp_qty * float(pack_size), ".2f")
        else:
            quantity = rx_data["Quantity"]

        qty = quantity
        refills = rx_data.get("Refills", 0)
        auth_qty = rx_data.get("AuthorizedQuantity", "")
        if not auth_qty or rx_data.get("PackSize", False):
            auth_qty = (refills + 1) * float(qty)

        days = rx_data.get("Days", 30)

        self.logging.info(f"DISP QTY: {qty}")
        self.logging.info(f"Refills: {refills}")
        self.logging.info(f"Auth QTY: {auth_qty}")
        self.logging.info(f"Days: {days}")

        # ---------- 1.1. Update Quantity, Refills and Days for Nursing  ----------
        if self.patient_info["in_nursing_home"] and not rx_data["PackSize"]:

            msg = "Bubble Pack."
            self.logging.info(msg)
            self.rx_comment += f" {msg};"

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
                days = str(bubble_pack_days)

            self.logging.info(f"[Nursing] DISP QTY: {qty}")
            self.logging.info(f"[Nursing] Days: {days}")

        # ---------- 1.2. Check if SIG change needed ----------
        change_sig = True
        if self.check_sig_change_needed and not drug_changed:
            curr_usage = self._get_current_usage_data()

            same_days = str(curr_usage["days"]) == str(days)
            self.logging.info(f"Same Days: {same_days} ({curr_usage["days"]}, {days})")

            qty_changeable_due_to_form = not any(f in rx_data["Form"].lower() for f in ["tablet", "caplet", "capsule"])
            if self.check_qty_change_needed and same_days and qty_changeable_due_to_form:
                self.logging.info(f"Quantity will remain same!")
                qty = curr_usage["qty"]

            same_qty = round(float(curr_usage["qty"]), 3) == round(float(qty), 3)
            self.logging.info(f"Same Qty: {same_qty} ({curr_usage["qty"]}, {qty})")

            if same_qty and same_days:
                msg = "Review SIG."
                self.logging.info(msg)
                self.rx_comment += f" {msg};"
                change_sig = False

        self.logging.info(f"Change SIG Status: {change_sig}")

        # ---------- 2. Add SIG Instruction in Kroll ----------
        if change_sig:
            sig = " " if not len(rx_data["Sig-Instruction"]) else rx_data["Sig-Instruction"]
            if self.patient_info["age"] <= 14:
                sig = sig.replace("TAKE", "GIVE")

            self.logging.info(f"SIG: {sig}")
            self.ui_action.ctrl_hotkey("d")
            self.ui_action.action("tab")
            self.ui_action.ctrl_hotkey("a")
            self.ui_action.write_text(text=sig, interval=0.03)

            current_screen = self._get_current_screen(looking_for=["drop_off"])
            if current_screen != "drop_off":
                self.response_message = "Something went wrong during or after SIG writing. Please try again."
                return False
        else:
            self.ui_action.ctrl_hotkey("d")
            self.ui_action.action("tab")
        self.ui_action.sleep()

        # ---------- 3. Add Quantity, Refills and Days in Kroll  ----------
        if len(self.element_pos["disp_qty"]):
            px, py = self.element_pos["disp_qty"]
            self.ui_action.click_at(px, py)
        else:
            self.ui_action.action("tab")

        self.ui_action.ctrl_hotkey("a")
        self.ui_action.write_text(text=qty)
        self.ui_action.action("tab")
        self.ui_action.sleep(0.5)

        if len(self.element_pos["auth_qty"]):
            px, py = self.element_pos["auth_qty"]
            self.ui_action.click_at(px, py)

            self.ui_action.ctrl_hotkey("a")
            self.ui_action.write_text(text=auth_qty)
        else:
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

        [self.ui_action.action("tab") for _ in range(2)]
        for char in rx_status:
            self.ui_action.action(char)

        if self.fill_rx_date:
            self.ui_action.action("tab")

            rx_date = self.pr_data.get("Rx-Date", "")
            try:
                if rx_date:
                    parsed_date = parser.parse(rx_date, dayfirst=True)
                    rx_date = parsed_date.strftime("%d/%m/%Y")
                else:
                    rx_date = datetime.today().strftime("%d/%m/%Y")
            except:
                rx_date = datetime.today().strftime("%d/%m/%Y")

            self.logging.info(f"Rx Date: {rx_date}")
            if rx_date:
                rx_date_str = rx_date.replace("/", "")
                self.ui_action.write_text(text=rx_date_str)

            self.ui_action.action("tab")
        else:
            [self.ui_action.action("tab") for _ in range(2)]

        self.status_response.append(f"{rx_data["DrugName"]}: "
                                    f"{self.rx_comment.replace("AI-Filled;", "").strip()}")

        self.ui_action.write_text(self.rx_comment)
        self.rx_comment = "AI-Filled;"
        self.ui_action.sleep(self.wait_for["finalize_rx"])

        return True

    def _get_current_usage_data(self):

        self.ui_action.ctrl_hotkey("d")

        self.ui_action.action("tab")
        self.ui_action.copy()
        curr_sig = pyperclip.paste()
        self.logging.info(f"Current SIG: {curr_sig}")

        if len(self.element_pos["disp_qty"]):
            px, py = self.element_pos["disp_qty"]
            self.ui_action.click_at(px, py)
        else:
            self.ui_action.action("tab")
        self.ui_action.copy()
        curr_qty = pyperclip.paste()
        self.logging.info(f"Current Dispense Qty: {curr_qty}")

        [self.ui_action.action("tab") for _ in range(2)]
        self.ui_action.copy()
        curr_days = pyperclip.paste()
        self.logging.info(f"Current days: {curr_days}")

        return {
            "sig": curr_sig,
            "qty": curr_qty,
            "days": curr_days
        }

    def _handle_pop_ups(self, search_for: list, look_in_grids: list, timeout: float = 10, sleep: float = 1) -> None:

        start_time = time.time()
        while True:
            self.ui_action.sleep(sleep)
            self._click_center()
            search_result = self._find_words_positions(search_for, look_in_grids)

            if not len(search_result):
                break

            no_pop_up = True
            for word in search_result:
                for key in search_for:
                    if word["word"] == key and len(word["positions"]):
                        no_pop_up = False
                        px, py = word["positions"][0]["pos_details"]["position"]
                        px += self.element_pos["kroll_window"][0]
                        py += self.element_pos["kroll_window"][1]

                        self.ui_action.click_at(px, py)

            if no_pop_up:
                break

            time_threshold = time.time() - start_time
            if time_threshold > timeout:
                break

        self._click_center()

    def _click_center(self):
        kr_x, kr_y, kr_w, kr_h = self.element_pos["kroll_window"]
        center_x = kr_x + kr_w // 2
        center_y = kr_y + kr_h // 2
        self.ui_action.click_at(center_x, center_y)

    def _check_records_availabiltiy(self, table_name):
        records_status = True
        search_for_r = ["no records found"]

        for _ in range(self.default_retry):
            search_result_r = self._find_words_positions(search_for_r)

            records_loaded = True
            for rc_word in search_result_r:
                if rc_word["word"] in search_for_r and len(rc_word["positions"]):
                    rc_text = rc_word["positions"][0]["pos_details"]["text"]
                    if "no" in rc_text:
                        records_status = False
                else:
                    records_loaded = False

            if records_loaded:
                break

        self.logging.info(f"Record Status {table_name}: {records_status}")
        return records_status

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

    def _select_record_from_table(self, table_of: str, search_for: dict, weights: dict) -> int:

        screenshot = self.ui_action.screenshot()
        ui_web_agent = UIAnalysis(screenshot, logger=self.logging)
        _, _, _, records_df = ui_web_agent.extract_table_data(table_of)

        self.logging.info(f"Searching for: {search_for}")
        row_num, best_row, score, per_col = self.best_row_match(records_df, search_for, weights=weights)
        self.logging.info(f"Chosen Row #{row_num} ({score}): {best_row.to_dict()}")
        self.logging.info(f"Individual Column Scores: {per_col.to_dict()}")

        return row_num

    @staticmethod
    def best_row_match(
            df: pd.DataFrame,
            search_record: Dict[str, str],
            *,
            weights: Optional[Dict[str, float]] = None,
            scorer=fuzz.ratio,
            preprocess=_default_preprocess,
            return_top_n: int = 1
    ) -> Tuple[int, pd.Series, float, pd.Series]:
        """
        Return the best matching row for search_record.
        - df: pandas DataFrame
        - search_record: e.g. {"Last Name": "bear", "First Name": "allan"}
        - weights: per-column weights, defaults to equal for used columns
        - scorer: any RapidFuzz scorer (fuzz.WRatio / fuzz.token_set_ratio / distance.Levenshtein.normalized_similarity)
        - preprocess: function applied to both search and df values
        - return_top_n: set >1 to get top-k; returns best row but per-row scores allows you to sort
        Returns: (best_row, best_total_score, per_column_best_scores_for_that_row)
        """

        if df.empty:
            raise ValueError("DataFrame is empty")

        # use only columns present in both
        cols: List[str] = [c for c in search_record.keys() if c in df.columns]
        if not cols:
            raise ValueError("No overlapping columns between DataFrame and search_record")

        # build weights
        if weights is None:
            weights = {c: 1.0 for c in cols}
        else:
            # keep only relevant weights, default missing to 1.0
            weights = {c: float(weights.get(c, 1.0)) for c in cols}

        # preprocessed copy (only needed columns to minimize work)
        work = df[cols].copy()
        for c in cols:
            work[c] = work[c].map(preprocess)

        # preprocess the queries
        q = {c: preprocess(search_record[c]) for c in cols}

        # compute a score vector per column using vectorized cdist
        # cdist expects a list of queries; we pass [q[c]] so shape -> (1, n_rows)
        # n = len(work)
        per_col_scores = {}
        for c in cols:
            choices = work[c].tolist()
            # cdist returns a matrix; we take row 0
            mat = process.cdist([q[c]], choices, scorer=scorer, workers=-1, score_cutoff=0)
            per_col_scores[c] = np.asarray(mat[0], dtype=float)

        # weighted sum & normalization by sum of weights actually applied *per row*
        # (all rows get same weights for used columns → constant denominator)
        wvec = np.array([weights[c] for c in cols], dtype=float)
        score_matrix = np.vstack([per_col_scores[c] for c in cols])  # shape (k, n)
        combined = (wvec[:, None] * score_matrix).sum(axis=0) / wvec.sum()

        # pick best rows
        order = np.argsort(-combined)  # descending
        top_idx = order[:return_top_n]
        best_idx = int(top_idx[0])

        # per-column scores for the best row (as a Series)
        best_col_scores = pd.Series({c: float(per_col_scores[c][best_idx]) for c in cols})

        best_row = df.iloc[best_idx]
        row_num: int = int(best_idx)

        return row_num, best_row, float(combined[best_idx]), best_col_scores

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
        self.ui_action.sleep()

        screenshot = self.ui_action.screenshot()
        ui_web_agent = UIAnalysis(screenshot, logger=self.logging)
        screen_name = ui_web_agent.on_which_screen()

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

        prescription_id = self.pr_data.get("PrescriptionId", self.pr_data.get("title", ""))
        self.logging.info(f"Prescription ID: {prescription_id}")

        if return_type == "info":
            response_message = "\t".join(self.status_response)
        else:
            response_message = self.response_message

        log_function = getattr(self.logging, return_type, None)
        log_function(response_message)
        self._save_flow_to_config()
        self.logging.save_log(self.pharmacy_id, prescription_id)

        manager = WinSoftwareManager(keyword=SCRIPT_TITLE, logger=self.logging)
        manager.get_all_titles()
        full_screen = SCRIPT_TITLE == "NutraMate AI"
        manager.open_software(full_screen=full_screen)

        response = {
            return_type: response_message,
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

    def _first_word(self, text: str) -> str:
        """
        Updated logic:
          1) Uppercase, trim, and collapse internal spaces.
          2) Split on any non-alpha characters (spaces, punctuation, digits, etc.).
          3) Filter out tokens shorter than 3 characters.
          4) Compute median token length.
          5) Return the first token whose length > median length.
             If none, return the first token.
          6) If full_text=True, return the normalized text instead of a token.
        """
        if not text:
            return ""

        self.logging.info(f"[FirstWord] Raw Text: `{text}`")

        if isinstance(text, str) and '-' not in text:
            parts = [p.strip() for p in text.split('-')]
            text = max(parts, key=len)

        # 1) Normalize casing and spaces
        t = " ".join(text.upper().strip().split())

        # 2) Tokenize on non-alpha; filter out empties
        tokens: List[str] = [tok for tok in NONALPHA_SPLIT.split(t) if tok]

        # 3) Filter out tokens shorter than 3 characters
        tokens = [tok for tok in tokens if len(tok) >= 3]
        if not tokens:
            return text

        return tokens[0]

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

    @staticmethod
    def _update_ocr_records_din(records):
        for r_ix, record in enumerate(records):
            din = record["DIN"]
            digits = re.sub(r"\D", "", str(din))
            records[r_ix]["DIN"] = str(digits).zfill(8)

        return records

    def _words_similarity(self, word1: str, word2: str, operation: str) -> float:
        word1 = re.sub(r"\s+", " ", str(word1).lower().strip())
        word2 = re.sub(r"\s+", " ", str(word2).lower().strip())

        similarity_score = float(fuzz.token_set_ratio(word1, word2)) / 100.0
        self.logging.info(f"{operation} Similarity: {similarity_score} ({word1} || {word2})")

        return similarity_score

    @staticmethod
    def is_combination_drug(gn_name, st_name):
        g_comb = "/" in gn_name
        cleaned = re.sub(r'[^0-9/]', '', st_name)
        s_comb = bool(re.search(r'\d+/\d+', cleaned))

        return any((g_comb, s_comb))    # classify_fixed_dose_combo(st_name, gn_name, self.logging)

    @staticmethod
    def normalize_hcl(value):
        """Convert HCL to Hydrochloride (case insensitive)"""
        if pd.isna(value):
            return value
        return re.sub(r'\bHCL\b', 'Hydrochloride', str(value), flags=re.IGNORECASE)
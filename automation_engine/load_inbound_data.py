import os
import time
import fitz
import json
import shutil
import base64
import string
import random
import ctypes
import requests
import traceback

import numpy as np

from ctypes import wintypes
from datetime import datetime

from .logger import Logger
from .ui_actions import UIAction
from .ui_analysis import UIAnalysis

from . import RXS_EXTRACTOR_URL, USE_GPT


def get_taskbar_height():
    user32 = ctypes.windll.user32
    rect = wintypes.RECT()

    # Get taskbar handle
    taskbar_hwnd = ctypes.windll.user32.FindWindowW("Shell_TrayWnd", None)
    if taskbar_hwnd:
        ctypes.windll.user32.GetWindowRect(taskbar_hwnd, ctypes.byref(rect))
        screen_height = user32.GetSystemMetrics(1)  # Total screen height
        return screen_height - rect.top  # Taskbar height

    return False


class CollectInboundData:

    def __init__(self, inbound_storage_folder: str, work_storage_folder: str):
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
        self.kr_size = []

    def execute(self):
        try:
            process_start_time = time.time()
            self.logging.info("***** Starting Automation *****")
            # open kroll software - should be accessible as alt+tab
            self.ui_action.alt_hotkey("tab")
            self.ui_action.sleep(0.5)

            # Step 1: Open Kroll software and collect window details
            self.logging.info("Step 1: Open Kroll software and collect window details.")

            retry = 5
            step_status, step_message = self._step1__open_kroll_window(retry)
            if not step_status:
                return self._return_response(step_message, return_type="error")
            self.logging.info(f"Step 1 Completed!")

            # Step 2: Open patient profile
            self.logging.info("Step 2: Load Inbound data.")
            step_status, step_message, inbound_documents = self._step2__load_inbound_docs(retry)
            if not step_status:
                return self._return_response(step_message, return_type="error")
            self.logging.info(f"Step 2 Completed!")
            self.ui_action.alt_hotkey("tab")

            # Step 3: Send documents to AWS and move correct documents into work folder
            self.logging.info("Step 3: Creating work item.")
            step_status, step_message, pres_documents, work_item = self._step3__create_work_item(inbound_documents,
                                                                                                 retry)
            if not step_status:
                return self._return_response(step_message, return_type="error", alt_key=False)
            self.logging.info(f"Step 3 Completed!")
            self.logging.info(f"Number of prescriptions found: {len(pres_documents)}")

            process_end_time = time.time() - process_start_time
            self.logging.info(f"Process completed in {process_end_time} seconds.")

            return self._return_response(work_item, return_type="info", alt_key=False)
        except Exception as e:
            return self._return_response(e, return_type="error")

    def _step1__open_kroll_window(self, retry: int = 2) -> tuple[bool, str]:

        def _update_kroll_coordinates() -> tuple[bool, str]:

            inner_step_status = False

            search_for = ["start screen"]  # "f7 - doctor", "counsel rx"
            search_result = self._find_words_positions(search_for, screen_section="quad_1")

            start_screen_pos = None
            # end_screen_x, end_screen_y = None, None
            for word in search_result:
                if word["word"] == "start screen" and len(word["positions"]):
                    start_screen_pos = word["positions"][0]["pos_details"]["position"]

                # if word["word"] == "f7 - doctor" and len(word["positions"]):
                #     end_screen_x = word["positions"][0]["pos_details"]["position"][0]
                #
                # if word["word"] == "counsel rx" and len(word["positions"]):
                #     end_screen_y = word["positions"][0]["pos_details"]["position"][1]

            if start_screen_pos is None:
                return inner_step_status, "unable to locate starting of kroll window, please contact support."

            screenshot = self.ui_action.full_screenshot()
            win_width, win_height = screenshot.size

            margin_x = 0.05 * win_width
            margin_y = 0.02 * win_height

            kr_x, kr_y = start_screen_pos
            kr_x = int(kr_x - margin_x)
            kr_y = int(kr_y - margin_y)

            end_screen_x = win_width - kr_x
            win_width = int(end_screen_x - kr_x)

            end_screen_y = win_height - kr_y
            taskbar_h = get_taskbar_height()
            if not taskbar_h:
                taskbar_h = 60
            self.logging.info(f"Taskbar height: {taskbar_h}")
            win_height = int(end_screen_y - kr_y - taskbar_h)

            self.kr_size = [win_width, win_height]

            self.ui_action.kr_w = win_width
            self.ui_action.kr_h = win_height

            self.kr_x, self.kr_y = self.ui_action.kr_x, self.ui_action.kr_y = kr_x, kr_y

            self.logging.info(f"Kroll window coordinates: {((self.kr_x, self.kr_y), self.kr_size)}")
            inner_step_status = True

            return inner_step_status, ""

        step_status = False

        for _ in range(retry):
            self.ui_action.alt_hotkey("x")
            self.ui_action.sleep(0.5)
            current_screen = self._on_which_screen()
            if current_screen == "kroll_screen":

                sub_step_status, sub_step_message = _update_kroll_coordinates()
                if not sub_step_status:
                    return step_status, sub_step_message

                step_status = True

                return step_status, ""
            elif current_screen == "alt_drug_profile":
                self.ui_action.action("esc")
                self.ui_action.sleep(0.5)

        return (step_status,
                "not able to open kroll window, please place it next to ui so with alt+tab it can be accessed.")

    def _step2__load_inbound_docs(self, retry: int = 2) -> tuple[bool, str, list]:
        step_status = False
        inbound_documents = []

        # 1. select inbound
        search_for = ["inbound docs"]
        search_result = self._find_words_positions(search_for, screen_section="quad_2")

        inbound_pos = []
        for word in search_result:
            if word["word"] in search_for and len(word["positions"]):
                inbound_pos = word["positions"][0]["pos_details"]["position"]
                break

        if not len(inbound_pos):
            return step_status, "Unable to find upload inbound documents button.", inbound_documents

        self.logging.info(f"Found upload script button @ {inbound_pos}")

        pos_x, pos_y = inbound_pos
        self.ui_action.click_at(pos_x, pos_y)
        self.ui_action.sleep(1)

        # select pending documents only
        self.ui_action.ctrl_hotkey("s")
        self.ui_action.ctrl_hotkey("a")
        self.ui_action.action("backspace")
        for char in "pending":
            self.ui_action.action(char)
        self.ui_action.action("enter")
        self.ui_action.action("tab")
        self.ui_action.action("tab")
        self.ui_action.action("tab")

        number_of_docs = 0
        while True:
            random_doc_name = f"{self._generate_random_name()}.pdf"
            current_doc_path = os.path.join(self.inbound_storage_folder, random_doc_name)

            self.ui_action.ctrl_hotkey("p")
            for char in "micro":
                self.ui_action.action(char)

            for _ in range(retry):
                search_for = ["microsoft print to pdf"]
                search_result = self._find_words_positions(search_for, screen_section="quad_1")

                print_to_pdf = False
                for word in search_result:
                    if word["word"] in search_for and len(word["positions"]):
                        print_to_pdf = True
                        break

                if not print_to_pdf:
                    return step_status, ("Unable to select `Microsoft Print to PDF`, "
                                         "ensure required package ins installed."), inbound_documents

            self.ui_action.action("enter")
            self.ui_action.sleep(1)
            self.ui_action.write_text(text=current_doc_path, action="enter")
            self.ui_action.sleep(1)

            search_for = ["confirm save as"]
            search_result = self._find_words_positions(search_for, screen_section="quad_1")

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

                content_match = self._compare_pdf_images(last_doc_path, current_doc_path)
                self.logging.info(f"Content Result: {content_match}")

                if content_match:
                    os.remove(current_doc_path)
                    self.logging.info(f"Last 2 PDF files are identical. Removed the current PDF: {current_doc_path}")
                    break

            self.logging.info(f"Saved document: {current_doc_path}")
            inbound_documents.append(current_doc_path)
            number_of_docs += 1
            self.ui_action.action("down")
            if number_of_docs == 4:
                break

            search_for = ["inbound docs"]
            search_result = self._find_words_positions(search_for, screen_section="quad_2")
            if len(search_result):
                word = search_result[0]
                if word["word"] in search_for and len(word["positions"]):
                    continue

            self.ui_action.sleep(2)
            search_for = ["inbound docs"]
            search_result = self._find_words_positions(search_for, screen_section="quad_2")
            if len(search_result):
                word = search_result[0]
                if word["word"] in search_for and len(word["positions"]):
                    continue

            return step_status, "Unable to find upload inbound documents button again.", inbound_documents

        step_status = True
        return step_status, "", inbound_documents

    def _step3__create_work_item(self, inbound_documents, retry: int = 2) -> tuple[bool, str, list, str]:
        step_status = False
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

        for document_path in inbound_documents:

            extracted_data = self._extract_document_data(document_path)
            medicines = extracted_data.get("Medicine-Details", [])

            if len(medicines):
                document_full_name = os.path.split(document_path)[-1]
                document_name = document_full_name.split(".")[0]
                document_folder = os.path.join(work_id_path, document_name)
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

                pres_documents.append(sample_path)

            os.remove(document_path)

        if not len(pres_documents):
            shutil.rmtree(work_id_path)
            return step_status, "No prescription found in this inbound batch.", inbound_documents, work_id

        step_status = True
        return step_status, "", pres_documents, work_id

    def _find_words_positions(
            self, search_for: list, screen_section: str = "full", screen_data=0, right_node=0
    ) -> list:
        win_corr = [self.kr_x, self.kr_y]
        rt_params = {"screen_data": screen_data, "right_node": right_node}

        screenshot = self.ui_action.full_screenshot()
        ui_web_agent = UIAnalysis(
            screenshot,
            win_corr=win_corr,
            win_size=self.kr_size,
            screen_section=screen_section,
            logger=self.logging,
        )
        res = ui_web_agent.find_words_positions(search_for, rt_params)

        search_result = []
        for s_word in search_for:
            for word in res["words_positions"]:
                if word["word"] == s_word:
                    search_result.append(word)

        return search_result

    def _on_which_screen(self, screen_section: str = "full") -> bool:
        win_corr = [self.kr_x, self.kr_y]
        rt_params = {}

        screenshot = self.ui_action.full_screenshot()
        ui_web_agent = UIAnalysis(
            screenshot,
            win_corr=win_corr,
            win_size=self.kr_size,
            screen_section=screen_section,
            logger=self.logging,
        )
        res = ui_web_agent.on_which_screen(rt_params)
        screen_name = res.get("screen_name", False)

        return screen_name

    def _return_response(self, message: str | Exception, return_type: str = "error", alt_key=True) -> dict:

        log_function = getattr(self.logging, return_type, None)
        log_function(message)
        self.logging.save_log()

        if alt_key:
            self.ui_action.alt_hotkey("tab")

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

        response = {
            return_type: message,
            "error_details": error_details
        }

        return response

    @staticmethod
    def _generate_random_name(length=5):
        # Generate a random name with a capital first letter
        letters = string.ascii_lowercase
        name = random.choice(string.ascii_uppercase)  # First letter uppercase
        name += ''.join(random.choice(letters) for _ in range(length - 1))
        return name

    def _compare_pdf_images(self, pdf_path1, pdf_path2, matrix=fitz.Matrix(1, 1)):
        """
        Compare two PDF files visually by rendering their pages to images and comparing
        the resulting NumPy arrays. Includes debug print statements for detailed trace.

        Args:
            pdf_path1 (str): Path to the first PDF file.
            pdf_path2 (str): Path to the second PDF file.
            matrix (fitz.Matrix): Transformation matrix to adjust rendering resolution.

        Returns:
            bool: True if all pages are visually identical, False otherwise.
        """
        doc1 = fitz.open(pdf_path1)
        doc2 = fitz.open(pdf_path2)

        # Quick check: if page counts differ, PDFs are not identical.
        if len(doc1) != len(doc2):
            self.logging.info(f"Page count mismatch: PDF1 has {len(doc1)} pages, PDF2 has {len(doc2)} pages.")
            return False

        differences = []
        # Compare each page.
        for i in range(len(doc1)):

            arr1 = self._page_to_array(doc1[i], matrix)
            arr2 = self._page_to_array(doc2[i], matrix)

            if arr1.shape != arr2.shape:
                diff = 100.0  # Consider a shape mismatch as 100% difference.
            else:
                diff_mask = (arr1 != arr2)
                count_diff = np.count_nonzero(diff_mask)
                total_pixels = arr1.size
                diff = (count_diff / total_pixels) * 100

            differences.append(diff)

        avg_diff = sum(differences) / len(differences)
        self.logging.info(f"Average difference: {avg_diff:.2f}%")

        if round(avg_diff) == 0:
            self.logging.info("The PDF files are visually identical.")
            return True
        else:
            self.logging.info("The PDF files are different.")
            return False

    @staticmethod
    def _page_to_array(page, matrix=fitz.Matrix(1, 1)):
        """
        Render a PDF page to a NumPy array.

        Args:
            page (fitz.Page): The PDF page.
            matrix (fitz.Matrix): Transformation matrix for scaling the page.

        Returns:
            np.ndarray: NumPy array representation of the page image.
        """
        pix = page.get_pixmap(matrix=matrix)
        arr = np.frombuffer(pix.samples, dtype=np.uint8)
        if pix.n >= 3:
            arr = arr.reshape(pix.height, pix.width, pix.n)
        else:
            arr = arr.reshape(pix.height, pix.width)
        return arr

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
                data={"use_gpt": USE_GPT},
                files={"prescription_file": file}
            )

        return response.json() if response.status_code == 201 else {}

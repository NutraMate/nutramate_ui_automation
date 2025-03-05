import os
import yaml
import json
import shutil

from pathlib import Path

from .logger import Logger
from .ui_actions import UIAction
from .ui_analysis import UIAnalysis


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_FLOW_CONFIG = os.path.join(
    BASE_DIR, "configs", "patient_prescription_uploader_flow.yml"
)


class KrollUploadPrescription:

    def __init__(self, prescription_folder: Path, start_over: bool = True):
        
        prescription_logs_file = os.path.join(prescription_folder, "logs.log")
        prescription_flow_file = os.path.join(prescription_folder, "automation_flow_config.yml")
        prescription_data_file = os.path.join(prescription_folder, "prescription.json")
        self.prescription_path = os.path.join(prescription_folder, "sample.pdf")

        self.logging = Logger(prescription_logs_file)
        self.logging.info(f"Prescription Folder: {prescription_folder}")
        self.logging.info(f"Logs File: {prescription_logs_file}")

        self.flow_config_path = prescription_flow_file
        self.automation_flow = self._load_flow_from_config(start_over)
        self.logging.info(f"Automation flow: {self.flow_config_path}")
        
        self.pr_data =  self._collect_prescription_data(prescription_data_file)
        self.logging.info(f"Prescription data path: {prescription_data_file}")

        self.ui_action = UIAction(self.logging)

    def _collect_prescription_data(self, prescription_path: Path) -> dict:
        with open(prescription_path, 'r') as json_file:
            data = json.load(json_file)
            self.logging.info(f"Prescription data loaded successfully.")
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
            self.logging.info(f"Configuration updated and saved @ {self.sample_config_path}")

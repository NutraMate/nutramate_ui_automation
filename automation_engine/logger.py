import os
import io
import sys
import base64
import tempfile
import requests
import time

from pathlib import Path
from contextlib import ExitStack
from datetime import datetime

from . import ENCRYPT_ENDPOINT
from .microservices import prescription_extraction

try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    else:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
except Exception:
    # If reconfigure fails for any reason, fall back to safe printing later
    pass


def _safe_print(s: str):
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        print(s)
    except UnicodeEncodeError:
        print(s.encode(enc, "replace").decode(enc, "replace"))


LOCAL_RUN = os.getenv("LOCAL_RUN", None)


class Logger:

    def __init__(self, log_path, data_encrypted):
        self.log_path = log_path
        self.data_encrypted = data_encrypted
        self.log_entries = []

    def save_log(self, pharmacy_id, prescription_id: str = ""):
        """
        Persist log entries *encrypted* at self.log_path.

        • Plaintext is first written to a temp file
        • That file is encrypted via the REST API (AES-256)
        • Ciphertext is saved to self.log_path
        • Temp file is deleted automatically
        """

        if self.data_encrypted:
            log_file_path = self.log_path+".enc"
            with ExitStack() as stack:
                # 1️⃣  Create temp file and dump plaintext log lines
                tmp_fd, tmp_log_path = tempfile.mkstemp(suffix=".log")
                stack.callback(os.unlink, tmp_log_path)  # ensure deletion

                with os.fdopen(tmp_fd, "w", encoding="utf-8") as tmp_log:
                    for entry in self.log_entries:
                        tmp_log.write(entry + "\n")

                if prescription_id:
                    session = prescription_extraction.build_session()
                    response = prescription_extraction.upload_log(session, pharmacy_id, prescription_id, tmp_log_path)
                    self.info(f"LOG SERVER: {response}")

                # 2️⃣  Encrypt via REST API with retry logic
                max_retries = 3
                retry_delay = 30  # seconds
                last_error = None

                for attempt in range(1, max_retries + 1):
                    try:
                        self.info(f"Attempting encryption (attempt {attempt}/{max_retries})...")

                        files_payload = [
                            ("files", ("logs.log", open(tmp_log_path, "rb"), "application/octet-stream"))
                        ]
                        try:
                            resp = requests.post(ENCRYPT_ENDPOINT, files=files_payload, timeout=60)
                        finally:
                            for _, (__, fobj, ___) in files_payload:
                                fobj.close()

                        resp.raise_for_status()
                        resp_data = resp.json()

                        if not resp_data or "encrypted" not in resp_data[0]:
                            raise ValueError("Encryption API did not return expected data.")

                        self.info(f"Encryption successful on attempt {attempt}")
                        break  # Success - exit retry loop

                    except Exception as e:
                        last_error = e
                        if attempt < max_retries:
                            self.warning(f"Encryption failed on attempt {attempt}/{max_retries}: {str(e)}")
                            self.info(f"Waiting {retry_delay} seconds before retry...")
                            time.sleep(retry_delay)
                        else:
                            self.error(f"Encryption failed after {max_retries} attempts: {str(e)}")
                            raise

                # 3️⃣  Decode Base64 and save ciphertext to final path
                final_path = Path(log_file_path).expanduser()
                final_path.parent.mkdir(parents=True, exist_ok=True)
                with open(final_path, "wb") as out_f:
                    out_f.write(base64.b64decode(resp_data[0]["encrypted"]))

            # 4️⃣  Report success
            self.info(f"Encrypted logs saved to {log_file_path}")

        else:
            with open(self.log_path, "w", encoding="utf-8") as log_file:
                for entry in self.log_entries:
                    log_file.write(entry + "\n")

            if prescription_id:
                session = prescription_extraction.build_session()
                response = prescription_extraction.upload_log(session, pharmacy_id, prescription_id, self.log_path)
                self.info(f"LOG SERVER: {response}")

            self.info(f"Logs saved to {self.log_path}")

    def info(self, message):
        entry = self._format_message("INFO", message)
        self.log_entries.append(entry)
        if LOCAL_RUN:
            _safe_print(entry)

    def debug(self, message):
        entry = self._format_message("DEBUG", message)
        self.log_entries.append(entry)
        if LOCAL_RUN:
            _safe_print(entry)

    def warning(self, message):
        entry = self._format_message("WARNING", message)
        self.log_entries.append(entry)
        if LOCAL_RUN:
            _safe_print(entry)

    def error(self, message):
        entry = self._format_message("ERROR", message)
        self.log_entries.append(entry)
        if LOCAL_RUN:
            _safe_print(entry)

    def critical(self, message):
        entry = self._format_message("CRITICAL", message)
        self.log_entries.append(entry)
        if LOCAL_RUN:
            _safe_print(entry)

    def _format_message(self, level, message):
        return f"[{self._get_timestamp()}] [{level}] {message}"

    @staticmethod
    def _get_timestamp():
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

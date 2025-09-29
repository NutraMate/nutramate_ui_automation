#!/usr/bin/env python3
"""
Functional client for NutraMate Prescription Extraction Microservice (no argparse).

Endpoints:
- POST /api/prescriptions/extract/
- POST /api/prescriptions/upload-log/
- DELETE /api/pharmacies/{pharmacy_id}/

Quick start
-----------
from client_prescription_extraction_fn import (
    set_base_url, new_session,
    extract_prescription, upload_log, delete_pharmacy
)

set_base_url("http://3.97.5.225/")  # or via PRESC_API_BASE_URL env var
session = new_session()

# 1) Extract
res = extract_prescription(session, pharmacy_id="PH123", file_path="./sample.pdf", debug=True)
print(res)

# 2) Upload log
res = upload_log(session, pharmacy_id="PH123", prescription_id="abcdef123456", log_file_path="./run.log")
print(res)

# 3) Delete pharmacy data
res = delete_pharmacy(session, pharmacy_id="PH123")
print(res)
"""

from __future__ import annotations

import json
import mimetypes
import os
from typing import Any, Dict, Tuple

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# =========================
# Global configuration
# =========================
base_url: str = os.environ.get("PRESC_API_BASE_URL", "http://3.97.5.225/")
DEFAULT_TIMEOUT: Tuple[int, int] = (10, 300)  # (connect, read) seconds


# =========================
# Public helpers
# =========================
def set_base_url(url: str) -> None:
    """Set the global base_url used by all requests."""
    global base_url
    base_url = url


def get_base_url() -> str:
    """Return the current global base_url."""
    return base_url


def new_session() -> requests.Session:
    """Create a configured requests.Session with retries."""
    sess = requests.Session()
    sess.headers.update({"User-Agent": "NutraMate-Prescription-Client/2.0-fn"})

    retry = Retry(
        total=3,
        connect=3,
        read=3,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET", "POST", "DELETE", "PUT", "PATCH"),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=10, pool_maxsize=20)
    sess.mount("http://", adapter)
    sess.mount("https://", adapter)
    return sess


# =========================
# Internal helpers
# =========================
def _url(path: str) -> str:
    return f"{base_url.rstrip('/')}/{path.lstrip('/')}"


def _guess_mime(path: str) -> str:
    mime, _ = mimetypes.guess_type(path)
    return mime or "application/octet-stream"


def _ensure_file(path: str) -> None:
    if not os.path.isfile(path):
        raise FileNotFoundError(f"File not found: {os.path.abspath(path)}")


def _handle_response(resp: requests.Response, expect_json: bool = True) -> Dict[str, Any]:
    content_type = resp.headers.get("Content-Type", "")
    is_json = "application/json" in content_type or "json" in content_type

    if 200 <= resp.status_code < 300:
        if expect_json:
            if is_json:
                return resp.json()
            try:
                return resp.json()
            except Exception:
                return {"status_code": resp.status_code, "content": resp.text}
        return {"status_code": resp.status_code, "content": resp.text}

    try:
        body = resp.json() if is_json else resp.text
    except Exception:
        body = resp.text

    raise RuntimeError(
        f"HTTP {resp.status_code} Error\n"
        f"URL: {resp.request.method} {resp.url}\n"
        f"Response: {body}"
    )


# =========================
# Functional API calls
# =========================
def extract_prescription(
    session: requests.Session,
    pharmacy_id: str,
    file_path: str,
    debug: bool = True,
    timeout: Tuple[int, int] = DEFAULT_TIMEOUT,
) -> Dict[str, Any]:
    """
    Upload one prescription document and receive extracted payload + IDs.
    """
    _ensure_file(file_path)
    mime = _guess_mime(file_path)
    data = {"pharmacy_id": pharmacy_id, "debug": "true" if debug else "false"}
    files = {"document": (os.path.basename(file_path), open(file_path, "rb"), mime)}
    try:
        resp = session.post(_url("/api/prescriptions/extract/"), data=data, files=files, timeout=timeout)
    finally:
        try:
            files["document"][1].close()
        except Exception:
            pass
    return _handle_response(resp, expect_json=True)


def upload_log(
    session: requests.Session,
    pharmacy_id: str,
    prescription_id: str,
    log_file_path: str,
    timeout: Tuple[int, int] = DEFAULT_TIMEOUT,
) -> Dict[str, Any]:
    """
    Upload a text log for an existing prescription. The server saves it asynchronously.
    """
    _ensure_file(log_file_path)
    mime = _guess_mime(log_file_path)
    data = {"pharmacy_id": pharmacy_id, "prescription_id": prescription_id}
    files = {"log_file": (os.path.basename(log_file_path), open(log_file_path, "rb"), mime)}
    try:
        resp = session.post(_url("/api/prescriptions/upload-log/"), data=data, files=files, timeout=timeout)
    finally:
        try:
            files["log_file"][1].close()
        except Exception:
            pass
    return _handle_response(resp, expect_json=True)


def delete_pharmacy(
    session: requests.Session,
    pharmacy_id: str,
    timeout: Tuple[int, int] = DEFAULT_TIMEOUT,
) -> Dict[str, Any]:
    """
    Delete ALL database records and storage for the given pharmacy_id.
    """
    resp = session.delete(_url(f"/api/pharmacies/{pharmacy_id}/"), timeout=timeout)
    return _handle_response(resp, expect_json=True)


__all__ = [
    "set_base_url", "get_base_url", "new_session",
    "extract_prescription", "upload_log", "delete_pharmacy",
]

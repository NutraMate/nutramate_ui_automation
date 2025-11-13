#!/usr/bin/env python3
"""
Functional client for NutraMate Prescription Extraction Microservice.

Endpoints:
- POST /api/prescriptions/extract/
- POST /api/prescriptions/upload-log/
- DELETE /api/pharmacies/{pharmacy_id}/

Usage examples
--------------
# 1) Extract a prescription (returns JSON with IDs)
python client_prescription_extraction_fn.py extract --pharmacy-id PH123 --file ./sample.pdf --debug true

# 2) Upload a log file for an existing prescription
python client_prescription_extraction_fn.py upload-log --pharmacy-id PH123 --prescription-id abcdef123456 --file ./run.log

# 3) Delete ALL data for a pharmacy
python client_prescription_extraction_fn.py delete-pharmacy --pharmacy-id PH123

Environment
-----------
- Change `base_url` below or pass --base-url, or set PRESC_API_BASE_URL.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
from typing import Any, Dict, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# =========================
# Global configuration
# =========================
# Examples:
#   "http://127.0.0.1:8000"
#   "http://192.168.1.50:8000"
#   "https://api.nutramate.local"
base_url: str = os.environ.get("PRESC_API_BASE_URL", "http://3.97.5.225/")

DEFAULT_TIMEOUT: Tuple[int, int] = (10, 300)  # (connect, read) seconds


# =========================
# HTTP + helpers
# =========================
def build_session() -> requests.Session:
    """Create a session with retries and default headers."""
    sess = requests.Session()
    sess.headers.update({
        "User-Agent": "NutraMate-Prescription-Client/2.0-fn",
        # Add auth headers if required, e.g.:
        # "Authorization": "Bearer <token>"
    })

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


def _url(path: str) -> str:
    """Join global base_url with a path (handles slashes)."""
    return f"{base_url.rstrip('/')}/{path.lstrip('/')}"

def _guess_mime(path: str) -> str:
    mime, _ = mimetypes.guess_type(path)
    return mime or "application/octet-stream"

def _ensure_file(path: str) -> None:
    if not os.path.isfile(path):
        raise FileNotFoundError(f"File not found: {os.path.abspath(path)}")

def _pretty_print(obj: Any) -> None:
    try:
        print(json.dumps(obj, indent=2, ensure_ascii=False))
    except Exception:
        print(obj)

def _handle_response(resp: requests.Response, expect_json: bool = True) -> Dict[str, Any]:
    """Normalize HTTP errors and payload decoding."""
    content_type = resp.headers.get("Content-Type", "")
    is_json = "application/json" in content_type or "json" in content_type

    if 200 <= resp.status_code < 300:
        if expect_json:
            if is_json:
                return resp.json()
            # attempt JSON parse anyway; fallback to text
            try:
                return resp.json()
            except Exception:
                return {"status_code": resp.status_code, "content": resp.text}
        return {"status_code": resp.status_code, "content": resp.text}

    # Error path: include body for debugging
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
    llm_model_version: str,
    file_path: str,
    debug: bool = True,
    timeout: Tuple[int, int] = DEFAULT_TIMEOUT,
) -> Dict[str, Any]:
    """
    Upload one prescription document and receive extracted payload + IDs.
    """
    _ensure_file(file_path)
    mime = _guess_mime(file_path)
    data = {
        "pharmacy_id": pharmacy_id,
        "llm_model_version": llm_model_version,
        "debug": "true" if debug else "false",
    }
    files = {
        "document": (os.path.basename(file_path), open(file_path, "rb"), mime),
    }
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
    data = {
        "pharmacy_id": pharmacy_id,
        "prescription_id": prescription_id,
    }
    files = {
        "log_file": (os.path.basename(log_file_path), open(log_file_path, "rb"), mime),
    }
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


# =========================
# CLI
# =========================
def _parse_bool(v: str) -> bool:
    return v.strip().lower() in {"1", "true", "yes", "y", "on"}

def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Functional client for Prescription Extraction microservice.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument(
        "--base-url",
        default=None,
        help="Service base URL (overrides global base_url; env PRESC_API_BASE_URL also supported)",
    )

    sub = p.add_subparsers(dest="cmd", required=True)

    # extract
    pe = sub.add_parser("extract", help="Extract a prescription document.")
    pe.add_argument("--pharmacy-id", required=True, help="Pharmacy identifier")
    pe.add_argument("--file", required=True, help="Path to PDF/image/TIFF")
    pe.add_argument("--debug", default="true", help="true/false to toggle debug (string accepted)")

    # upload-log
    pl = sub.add_parser("upload-log", help="Upload a log file for a prescription.")
    pl.add_argument("--pharmacy-id", required=True, help="Pharmacy identifier")
    pl.add_argument("--prescription-id", required=True, help="Prescription identifier")
    pl.add_argument("--file", required=True, help="Path to text log file")

    # delete-pharmacy
    dp = sub.add_parser("delete-pharmacy", help="Delete ALL data for a pharmacy.")
    dp.add_argument("--pharmacy-id", required=True, help="Pharmacy identifier to purge")

    return p


def main(argv: Optional[list[str]] = None) -> int:
    global base_url  # allow override from CLI
    args = build_arg_parser().parse_args(argv)

    if args.base_url:
        base_url = args.base_url  # override global
    # else keep env or default already set

    session = build_session()

    try:
        if args.cmd == "extract":
            debug = _parse_bool(args.debug)
            result = extract_prescription(
                session=session,
                pharmacy_id=args.pharmacy_id,
                file_path=args.file,
                debug=debug,
            )
            _pretty_print(result)

        elif args.cmd == "upload-log":
            result = upload_log(
                session=session,
                pharmacy_id=args.pharmacy_id,
                prescription_id=args.prescription_id,
                log_file_path=args.file,
            )
            _pretty_print(result)

        elif args.cmd == "delete-pharmacy":
            result = delete_pharmacy(
                session=session,
                pharmacy_id=args.pharmacy_id,
            )
            _pretty_print(result)

        else:
            raise ValueError(f"Unknown command: {args.cmd}")

        return 0

    except Exception as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

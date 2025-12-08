#!/usr/bin/env python3
from __future__ import annotations

import os
import time
import base64
from typing import Dict, Iterable, List

import requests

AWS = "35.182.121.224"
BASE_URL = f"http://{AWS}/api/cryptographic"
ENCRYPT_URL = f"{BASE_URL}/files-encryption/"

def _payload_for_named_paths(named_paths: Dict[str, str]) -> List[tuple]:
    """Build multipart/form-data payload where the *upload name* is the dict key."""
    files_payload: List[tuple] = []
    for desired_name, path in named_paths.items():
        fobj = open(path, "rb")
        # Important: use desired_name (not basename(path)) so response keys match
        files_payload.append(("files", (desired_name, fobj, "application/octet-stream")))
    return files_payload

def batch_encrypt_to_map(named_paths: Dict[str, str]) -> Dict[str, str]:
    """Encrypt files in one call. Input: {desired_name: path}. Output: {desired_name: b64_encrypted}."""
    if not named_paths:
        return {}

    files_payload = _payload_for_named_paths(named_paths)
    resp = None

    try:
        start = time.perf_counter()
        resp = requests.post(ENCRYPT_URL, files=files_payload, timeout=120)
        _ = time.perf_counter() - start  # available if you want to log
    finally:
        for _, (__, fobj, ___) in files_payload:
            try:
                fobj.close()
            except Exception:
                pass

    if resp is None:
        raise RuntimeError("Encryption request failed before response was created.")

    resp.raise_for_status()
    data = resp.json()  # list of { "filename": "...", "encrypted": "..." }
    return {item["filename"]: item["encrypted"] for item in data}

def save_base64_blob(b64_str: str, out_path: str) -> None:
    """Decode base64 string and save to out_path."""
    blob = base64.b64decode(b64_str)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(blob)

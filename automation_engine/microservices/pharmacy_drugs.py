"""
pharmacy_drug_client.py

A tiny client for the pharmacy_drug microservice.

Base URL format (as requested): ip/api/pharmacy-drug
Update `DRUG_API_URL` below, or override per call.

Endpoints wrapped:
1) POST  /upload/         -> upload_csv()
2) GET   /by-din/         -> get_by_din()
3) GET   /search-brand/   -> search_by_brand()
4) GET   /search-drug/    -> search_by_drug()
5) GET   /count/          -> count_by_pharmacy()

Swagger docs live at /swagger/ on your server (not used here).
"""

from __future__ import annotations

import os
import typing as t
import requests

# --------------------------------------------------------------------------------------
# Global configuration
# --------------------------------------------------------------------------------------

# Replace `ip` with your host, keep the path as-is.
# Examples:
#   "http://127.0.0.1:8000/api/pharmacy-drug"
#   "https://api.mycompany.com/api/pharmacy-drug"
DRUG_API_URL: str = "http://16.52.85.151/api/pharmacy-drug"

DEFAULT_TIMEOUT = 30  # seconds


# --------------------------------------------------------------------------------------
# Internal helpers
# --------------------------------------------------------------------------------------

class APIError(Exception):
    """Raised for non-2xx responses with useful context."""
    def __init__(self, status_code: int, message: str, response_text: str = ""):
        super().__init__(f"[{status_code}] {message}\n{response_text[:500]}")
        self.status_code = status_code
        self.response_text = response_text


def _join(*parts: str) -> str:
    return "/".join(p.strip("/").rstrip("/") for p in parts if p is not None)


def _headers(extra: t.Optional[dict] = None, token: t.Optional[str] = None) -> dict:
    h = {"Accept": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    if extra:
        h.update(extra)
    return h


def _handle(resp: requests.Response) -> t.Any:
    """Raise on error; return JSON (if possible) else text."""
    if not (200 <= resp.status_code < 300):
        # Try to parse message from JSON error
        msg = ""
        try:
            payload = resp.json()
            msg = payload.get("message") or payload.get("detail") or str(payload)
        except Exception:
            msg = resp.reason or "Request failed"
        raise APIError(resp.status_code, msg, resp.text)
    try:
        return resp.json()
    except Exception:
        return resp.text


# --------------------------------------------------------------------------------------
# Public API functions
# --------------------------------------------------------------------------------------

def upload_csv(
    pharmacy_id: str,
    csv_path: str | None = None,
    csv_bytes: bytes | None = None,
    *,
    base: str | None = None,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """
    Upload a CSV of drug rows for one pharmacy.

    Endpoint: POST {base}/upload/
    Form fields:
      - pharmacy_id (string, required)
      - file (csv, required)

    CSV columns (case-insensitive): DIN, Generic Name, Brand Name, Drug, Pack Size

    Pass either `csv_path` or `csv_bytes`.
    Returns:
      {
        "pharmacy_id": "...",
        "inserted": int,
        "skipped_duplicates": int,
        "skipped_incomplete": int,
        "total_rows": int,
        "message": "Upload processed successfully"
      }
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")
    if not csv_path and not csv_bytes:
        raise ValueError("Provide csv_path or csv_bytes")

    url = _join(base or DRUG_API_URL, "upload")
    data = {"pharmacy_id": pharmacy_id}

    file_tuple = None
    fh = None
    try:
        if csv_path:
            if not os.path.exists(csv_path):
                raise FileNotFoundError(csv_path)
            fh = open(csv_path, "rb")
            file_tuple = ("drugs.csv", fh, "text/csv")
        else:
            file_tuple = ("drugs.csv", csv_bytes, "text/csv")

        resp = requests.post(
            url,
            headers=_headers(token=token),
            data=data,
            files={"file": file_tuple},
            timeout=timeout,
        )
        return _handle(resp)
    finally:
        if fh:
            fh.close()


def get_by_din(
    pharmacy_id: str,
    din: str,
    *,
    base: str | None = None,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> t.List[dict]:
    """
    Exact match by pharmacy_id and DIN.

    Endpoint: GET {base}/by-din/?pharmacy_id=...&din=...
    Returns: list of matching rows.
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")
    if not din:
        raise ValueError("din is required")

    url = _join(base or DRUG_API_URL, "by-din")
    params = {"pharmacy_id": pharmacy_id, "din": din}
    resp = requests.get(url, headers=_headers(token=token), params=params, timeout=timeout)
    return _handle(resp)


def search_by_brand(
    pharmacy_id: str,
    brand: str,
    limit: int | None = 10,
    *,
    base: str | None = None,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> t.List[dict]:
    """
    Trigram similarity search on brand_name for a given pharmacy.

    Endpoint: GET {base}/search-brand/?pharmacy_id=...&brand=...&limit=10
    Returns: list[ { ..., "similarity": float } ] sorted by similarity desc.
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")
    if not brand:
        raise ValueError("brand is required")

    url = _join(base or DRUG_API_URL, "search-brand")
    params = {"pharmacy_id": pharmacy_id, "brand": brand}
    if limit is not None:
        params["limit"] = int(limit)
    resp = requests.get(url, headers=_headers(token=token), params=params, timeout=timeout)
    return _handle(resp)


def search_by_drug(
    pharmacy_id: str,
    drug: str,
    limit: int | None = 10,
    *,
    base: str | None = None,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> t.List[dict]:
    """
    Trigram similarity search on drug for a given pharmacy.

    Endpoint: GET {base}/search-drug/?pharmacy_id=...&drug=...&limit=10
    Returns: list[ { ..., "similarity": float } ] sorted by similarity desc.
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")
    if not drug:
        raise ValueError("drug is required")

    url = _join(base or DRUG_API_URL, "search-drug")
    params = {"pharmacy_id": pharmacy_id, "drug": drug}
    if limit is not None:
        params["limit"] = int(limit)
    resp = requests.get(url, headers=_headers(token=token), params=params, timeout=timeout)
    return _handle(resp)


def count_by_pharmacy(
    pharmacy_id: str,
    *,
    base: str | None = None,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """
    Count total drug records for a pharmacy.

    Endpoint: GET {base}/count/?pharmacy_id=...
    Returns: { "pharmacy_id": "...", "count": int }
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")

    url = _join(base or DRUG_API_URL, "count")
    params = {"pharmacy_id": pharmacy_id}
    resp = requests.get(url, headers=_headers(token=token), params=params, timeout=timeout)
    return _handle(resp)


# --------------------------------------------------------------------------------------
# Tiny demo (safe to delete)
# --------------------------------------------------------------------------------------

if __name__ == "__main__":
    # Example: set once for all calls
    DRUG_API_URL = "http://127.0.0.1:8000/api/pharmacy-drug"

    try:
        # 1) Upload CSV
        if os.path.exists("sample_drugs.csv"):
            print("Uploading CSV...")
            print(upload_csv("P1", csv_path="sample_drugs.csv"))

        # 2) Get by DIN
        print("By DIN:", get_by_din("P1", "11111"))

        # 3) Search brand
        print("Search brand:", search_by_brand("P1", "BrandA", limit=5))

        # 4) Search drug
        print("Search drug:", search_by_drug("P1", "Paracetamol", limit=5))

        # 5) Count
        print("Count:", count_by_pharmacy("P1"))

    except APIError as e:
        print("APIError:", e)
    except Exception as e:
        print("Error:", e)

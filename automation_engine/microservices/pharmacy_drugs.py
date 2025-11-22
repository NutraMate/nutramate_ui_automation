"""
pharmacy_drug_client.py — updated for latest backend

Base URL format: ip/api/pharmacy-drug
Endpoints wrapped:
1) POST  /upload/            -> upload_csv()
2) GET   /by-din/            -> get_by_din()
3) GET   /search-brand/      -> search_by_brand()
4) GET   /search-drug/       -> search_by_drug()
5) GET   /count/             -> count_by_pharmacy()
6) POST  /update-details/    -> update_details()
7) GET   /search-generic/    -> search_by_generic()

Swagger UI usually at: {base_origin}/swagger/
"""

from __future__ import annotations
import os
import re
import typing as t
import requests

# --------------------------------------------------------------------------------------
# Global configuration
# --------------------------------------------------------------------------------------

# Replace `ip` with your host, keep the path as-is.
# e.g. "http://127.0.0.1:8000/api/pharmacy-drug"
DRUG_API_URL: str = "http://3.99.110.242/api/pharmacy-drug"
DEFAULT_TIMEOUT = 120  # seconds

# Path fragments (change only if your urls.py uses different names)
UPLOAD_PATH = "upload"
BY_DIN_PATH = "by-din"
SEARCH_GENERIC_PATH = "search-generic"
SEARCH_BRAND_PATH = "search-brand"
SEARCH_DRUG_PATH = "search-drug"
COUNT_PATH = "count"
UPDATE_DETAILS_PATH = "update-details"
LIST_PHARMACIES_PATH = "list-pharmacies"
ALL_BY_PHARMACY_PATH = "all-by-pharmacy"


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
    return "/".join(str(p).strip("/").rstrip("/") for p in parts if p is not None)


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
# Public API
# --------------------------------------------------------------------------------------

def set_base_url(url: str) -> None:
    """Convenience to update DRUG_API_URL globally."""
    global DRUG_API_URL
    DRUG_API_URL = url.rstrip("/")


def upload_csv(
    pharmacy_id: str,
    csv_path: str | None = None,
    csv_bytes: bytes | None = None,
    *,
    is_active: bool | None = True,
    base: str | None = None,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """
    Upload a CSV of drug rows for one pharmacy.
    Server upserts by (pharmacy_id, DIN, Pack Size) and applies the optional is_active flag.

    Endpoint: POST {base}/upload/
    Form fields:
      - pharmacy_id (string, required)
      - is_active (boolean-like, optional; default True server-side if omitted)
      - file (csv, required)

    CSV columns (case-insensitive): DIN, Generic Name, Brand Name, Drug, Pack Size
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")
    if not csv_path and not csv_bytes:
        raise ValueError("Provide csv_path or csv_bytes")

    url = _join(base or DRUG_API_URL, UPLOAD_PATH)
    data = {"pharmacy_id": pharmacy_id}
    if is_active is not None:
        # backend accepts common boolean-ish strings
        data["is_active"] = "true" if bool(is_active) else "false"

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
    is_active: bool | None = None,
    base: str | None = None,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> t.List[dict]:
    """
    Exact match by pharmacy_id and DIN.

    Endpoint: GET {base}/by-din/?pharmacy_id=...&din=...[&is_active=true|false]
    Omit is_active to include both active and inactive.
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")
    if not din:
        raise ValueError("din is required")

    url = _join(base or DRUG_API_URL, BY_DIN_PATH)
    params: dict[str, t.Any] = {"pharmacy_id": pharmacy_id, "din": din}
    if is_active is not None:
        params["is_active"] = "true" if bool(is_active) else "false"
    resp = requests.get(url, headers=_headers(token=token), params=params, timeout=timeout)
    return _handle(resp)


def search_by_generic(
    pharmacy_id: str,
    generic: str,
    limit: int | None = 10,
    *,
    strength: str | None = None,          # <-- NEW
    is_active: bool | None = None,
    base: str | None = None,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> list[dict]:
    """
    Trigram similarity search on generic_name for a given pharmacy.

    Endpoint: GET {base}/search-generic/?pharmacy_id=...&generic=...&limit=10[&strength=...][&is_active=true|false]
    Returns: list[{..., "similarity": float}] sorted by similarity desc.
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")
    if not generic:
        raise ValueError("generic is required")

    url = _join(base or DRUG_API_URL, SEARCH_GENERIC_PATH)
    params: dict[str, t.Any] = {"pharmacy_id": pharmacy_id, "generic": generic}
    if limit is not None:
        params["limit"] = int(limit)
    if strength:                               # <-- NEW
        params["strength"] = strength
    if is_active is not None:
        params["is_active"] = "true" if bool(is_active) else "false"

    resp = requests.get(url, headers=_headers(token=token), params=params, timeout=timeout)
    return _handle(resp)


def search_by_brand(
    pharmacy_id: str,
    brand: str,
    limit: int | None = 10,
    *,
    strength: str | None = None,          # <-- NEW
    is_active: bool | None = None,
    base: str | None = None,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> list[dict]:
    """
    Trigram similarity search on brand_name for a given pharmacy.

    Endpoint: GET {base}/search-brand/?pharmacy_id=...&brand=...&limit=10[&strength=...][&is_active=true|false]
    Returns: list[{..., "similarity": float}] sorted by similarity desc.
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")
    if not brand:
        raise ValueError("brand is required")

    url = _join(base or DRUG_API_URL, SEARCH_BRAND_PATH)
    params: dict[str, t.Any] = {"pharmacy_id": pharmacy_id, "brand": brand}
    if limit is not None:
        params["limit"] = int(limit)
    if strength:                               # <-- NEW
        params["strength"] = strength
    if is_active is not None:
        params["is_active"] = "true" if bool(is_active) else "false"

    resp = requests.get(url, headers=_headers(token=token), params=params, timeout=timeout)
    return _handle(resp)


def search_by_drug(
    pharmacy_id: str,
    drug: str,
    limit: int | None = 10,
    *,
    is_active: bool | None = None,
    base: str | None = None,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> t.List[dict]:
    """
    Trigram similarity search on drug for a given pharmacy.

    Endpoint: GET {base}/search-drug/?pharmacy_id=...&drug=...&limit=10[&is_active=true|false]
    Returns: list[{..., "similarity": float}] sorted by similarity desc.
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")
    if not drug:
        raise ValueError("drug is required")

    url = _join(base or DRUG_API_URL, SEARCH_DRUG_PATH)
    params: dict[str, t.Any] = {"pharmacy_id": pharmacy_id, "drug": drug}
    if limit is not None:
        params["limit"] = int(limit)
    if is_active is not None:
        params["is_active"] = "true" if bool(is_active) else "false"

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
    Count total, active, and inactive drug records for a pharmacy.

    Endpoint: GET {base}/count/?pharmacy_id=...
    Returns: { "pharmacy_id": "...", "total": int, "active": int, "inactive": int }
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")

    url = _join(base or DRUG_API_URL, COUNT_PATH)
    params = {"pharmacy_id": pharmacy_id}
    resp = requests.get(url, headers=_headers(token=token), params=params, timeout=timeout)
    return _handle(resp)


def update_details(
    pharmacy_id: str,
    din: str,
    *,
    description: str | None = None,
    form: str | None = None,
    strength: str | None = None,
    route: str | None = None,
    base: str | None = None,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """
    Bulk update details for all rows matching (pharmacy_id, DIN), preserving pack_size.

    Endpoint: POST {base}/update-details/
    JSON body: { "pharmacy_id": "...", "din": "...", ["description"], ["form"], ["strength"], ["route"] }
    Returns: { pharmacy_id, din, updated_count, updated_fields, items: [PharmacyDrug...] }
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")
    if not din:
        raise ValueError("din is required")

    payload: dict[str, t.Any] = {"pharmacy_id": pharmacy_id, "din": din}
    if description is not None:
        payload["description"] = description
    if form is not None:
        payload["form"] = form
    if strength is not None:
        payload["strength"] = strength
    if route is not None:
        payload["route"] = route

    if len(payload) == 2:
        raise ValueError("Provide at least one of: description, form, strength, route")

    url = _join(base or DRUG_API_URL, UPDATE_DETAILS_PATH)
    url = url.rstrip("/") + "/"
    resp = requests.post(url, headers=_headers({"Content-Type": "application/json"}, token), json=payload, timeout=timeout)
    return _handle(resp)


def list_pharmacies(
    *,
    base: str | None = None,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """
    List all unique pharmacy IDs.

    Endpoint: GET {base}/list-pharmacies/

    Returns:
        {
            "pharmacy_ids": ["P1", "P2", ...]
        }
    """
    url = _join(base or DRUG_API_URL, LIST_PHARMACIES_PATH)
    resp = requests.get(url, headers=_headers(token=token), timeout=timeout)
    return _handle(resp)


def get_all_by_pharmacy(
    pharmacy_id: str,
    *,
    limit: int | None = 100,
    offset: int | None = 0,
    is_active: bool | None = None,
    base: str | None = None,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """
    Get all PharmacyDrug records for a given pharmacy_id with limit & offset.

    Endpoint: GET {base}/all-by-pharmacy/?pharmacy_id=...&limit=...&offset=...[&is_active=true|false]

    Returns a dict matching the API response:
      {
        "pharmacy_id": "...",
        "total": int,
        "offset": int,
        "limit": int,
        "count": int,
        "items": [ {PharmacyDrug}, ... ]
      }
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")

    url = _join(base or DRUG_API_URL, ALL_BY_PHARMACY_PATH)
    params: dict[str, t.Any] = {"pharmacy_id": pharmacy_id}

    # normalize & validate pagination
    try:
        if limit is not None:
            params["limit"] = max(1, int(limit))
    except Exception:
        params["limit"] = 100

    try:
        if offset is not None:
            o = int(offset)
            params["offset"] = o if o >= 0 else 0
    except Exception:
        params["offset"] = 0

    if is_active is not None:
        params["is_active"] = "true" if bool(is_active) else "false"

    resp = requests.get(url, headers=_headers(token=token), params=params, timeout=timeout)
    return _handle(resp)


# --------------------------------------------------------------------------------------
# Tiny demo (safe to delete)
# --------------------------------------------------------------------------------------
if __name__ == "__main__":
    # Example local dev
    DRUG_API_URL = "http://127.0.0.1:8000/api/pharmacy-drug"

    try:
        # 1) Upload CSV (set is_active for all rows)
        if os.path.exists("sample_drugs.csv"):
            print("Uploading CSV...")
            print(upload_csv("P1", csv_path="sample_drugs.csv", is_active=True))

        # 2) Get by DIN (only active)
        print("By DIN (active only):", get_by_din("P1", "11111", is_active=True))

        # 3) Search brand (include inactive too)
        print("Search brand (both):", search_by_brand("P1", "BrandA", limit=5, is_active=None))

        # 4) Search drug (inactive only)
        print("Search drug (inactive):", search_by_drug("P1", "Paracetamol", limit=5, is_active=False))

        # 5) Count
        print("Count:", count_by_pharmacy("P1"))

        # 6) Bulk update details across all pack sizes of the DIN
        print(
            "Update details:",
            update_details(
                "P1",
                "11111",
                description="Analgesic/antipyretic",
                form="Tablet",
                strength="500 mg",
                route="Oral",
            ),
        )

    except APIError as e:
        print("APIError:", e)
    except Exception as e:
        print("Error:", e)

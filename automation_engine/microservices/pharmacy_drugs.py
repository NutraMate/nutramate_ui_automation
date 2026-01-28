"""
Pharmacy Drug API Client

Base URL format: {host}/api/pharmacy-drug
Endpoints wrapped:
  - POST  /upload/              -> upload_csv()
  - GET   /by-din/              -> get_by_din()
  - GET   /search-generic/      -> search_by_generic()
  - GET   /search-brand/        -> search_by_brand()
  - GET   /search-drug/         -> search_by_drug()
  - GET   /count/               -> count_by_pharmacy()
  - DELETE /delete-by-pharmacy/ -> delete_by_pharmacy()
  - GET   /list-pharmacies/     -> list_pharmacies()
  - GET   /all-by-pharmacy/     -> get_all_by_pharmacy()
  - POST  /update-details/      -> update_details()

Swagger UI: {base_origin}/swagger/
"""

from __future__ import annotations

import os
from typing import Any, List, Optional

import requests

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DRUG_API_URL: str = "http://3.99.110.242/api/pharmacy-drug"
DEFAULT_TIMEOUT: int = 120

# Endpoint paths
UPLOAD_PATH = "upload"
BY_DIN_PATH = "by-din"
SEARCH_GENERIC_PATH = "search-generic"
SEARCH_BRAND_PATH = "search-brand"
SEARCH_DRUG_PATH = "search-drug"
COUNT_PATH = "count"
DELETE_BY_PHARMACY_PATH = "delete-by-pharmacy"
LIST_PHARMACIES_PATH = "list-pharmacies"
ALL_BY_PHARMACY_PATH = "all-by-pharmacy"
UPDATE_DETAILS_PATH = "update-details"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class APIError(Exception):
    """Raised for non-2xx responses."""

    def __init__(self, status_code: int, message: str, response_text: str = ""):
        super().__init__(f"[{status_code}] {message}\n{response_text[:500]}")
        self.status_code = status_code
        self.response_text = response_text


def _join(*parts: str) -> str:
    """Join URL path segments."""
    return "/".join(p.strip("/") for p in parts if p)


def _bool_param(value: bool) -> str:
    """Convert bool to API string parameter."""
    return "true" if value else "false"


def _headers(extra: Optional[dict] = None, token: Optional[str] = None) -> dict:
    """Build request headers."""
    h = {"Accept": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    if extra:
        h.update(extra)
    return h


def _handle(resp: requests.Response) -> Any:
    """Handle response: raise on error, return JSON or text."""
    if not resp.ok:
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


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def set_base_url(url: str) -> None:
    """Update the global base URL."""
    global DRUG_API_URL
    DRUG_API_URL = url.rstrip("/")


def upload_csv(
    pharmacy_id: str,
    csv_path: Optional[str] = None,
    csv_bytes: Optional[bytes] = None,
    *,
    is_active: Optional[bool] = True,
    base: Optional[str] = None,
    token: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """
    Upload a CSV of drug rows for a pharmacy.

    Server upserts by (pharmacy_id, DIN, Pack Size).

    Args:
        pharmacy_id: Pharmacy identifier (required)
        csv_path: Path to CSV file
        csv_bytes: CSV content as bytes
        is_active: Applied to all rows (default: True)
        base: Override base URL
        token: Bearer token for auth
        timeout: Request timeout in seconds

    Returns:
        {
            "pharmacy_id": str,
            "encoding_used": str,
            "delimiter_used": str,
            "inserted": int,
            "updated": int,
            "skipped_duplicates": int,
            "skipped_incomplete": int,
            "total_rows": int,
            "is_active_applied": bool,
            "message": str
        }

    CSV columns: DIN, Generic Name, Brand Name, Drug, Pack Size
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")
    if not csv_path and not csv_bytes:
        raise ValueError("Provide csv_path or csv_bytes")

    url = _join(base or DRUG_API_URL, UPLOAD_PATH)
    data: dict[str, Any] = {"pharmacy_id": pharmacy_id}
    if is_active is not None:
        data["is_active"] = _bool_param(is_active)

    fh = None
    try:
        if csv_path:
            if not os.path.exists(csv_path):
                raise FileNotFoundError(csv_path)
            fh = open(csv_path, "rb")
            files = {"file": ("drugs.csv", fh, "text/csv")}
        else:
            files = {"file": ("drugs.csv", csv_bytes, "text/csv")}

        resp = requests.post(
            url,
            headers=_headers(token=token),
            data=data,
            files=files,  # type: ignore[arg-type]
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
    is_active: Optional[bool] = None,
    base: Optional[str] = None,
    token: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> List[dict]:
    """
    Get drugs by exact pharmacy_id and DIN match.

    Args:
        pharmacy_id: Pharmacy identifier (required)
        din: Drug Identification Number (required)
        is_active: Filter by active status (optional)
        base: Override base URL
        token: Bearer token for auth
        timeout: Request timeout in seconds

    Returns:
        List of drug records with fields:
        pharmacy_id, din, generic_name, brand_name, drug, pack_size,
        form, strength, route, is_active, controlled_drug
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")
    if not din:
        raise ValueError("din is required")

    url = _join(base or DRUG_API_URL, BY_DIN_PATH)
    params: dict[str, Any] = {"pharmacy_id": pharmacy_id, "din": din}
    if is_active is not None:
        params["is_active"] = _bool_param(is_active)

    resp = requests.get(url, headers=_headers(token=token), params=params, timeout=timeout)
    return _handle(resp)


def search_by_generic(
    pharmacy_id: str,
    generic: str,
    limit: Optional[int] = 10,
    *,
    strength: Optional[str] = None,
    is_active: Optional[bool] = None,
    exact_match: Optional[bool] = None,
    base: Optional[str] = None,
    token: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> List[dict]:
    """
    Fuzzy search by generic name using trigram similarity.

    Args:
        pharmacy_id: Pharmacy identifier (required)
        generic: Generic name to search (required)
        limit: Max results (default: 10)
        strength: Strength to weight results (70/30 name/strength)
        is_active: Filter by active status
        exact_match: Use exact match instead of fuzzy (default: False)
        base: Override base URL
        token: Bearer token for auth
        timeout: Request timeout in seconds

    Returns:
        List of drug records sorted by similarity, each with a "similarity" field.
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")
    if not generic:
        raise ValueError("generic is required")

    url = _join(base or DRUG_API_URL, SEARCH_GENERIC_PATH)
    params: dict[str, Any] = {"pharmacy_id": pharmacy_id, "generic": generic}
    if limit is not None:
        params["limit"] = int(limit)
    if strength:
        params["strength"] = strength
    if is_active is not None:
        params["is_active"] = _bool_param(is_active)
    if exact_match is not None:
        params["exact_match"] = _bool_param(exact_match)

    resp = requests.get(url, headers=_headers(token=token), params=params, timeout=timeout)
    return _handle(resp)


def search_by_brand(
    pharmacy_id: str,
    brand: str,
    limit: Optional[int] = 10,
    *,
    strength: Optional[str] = None,
    is_active: Optional[bool] = None,
    exact_match: Optional[bool] = None,
    base: Optional[str] = None,
    token: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> List[dict]:
    """
    Fuzzy search by brand name using trigram similarity.

    Args:
        pharmacy_id: Pharmacy identifier (required)
        brand: Brand name to search (required)
        limit: Max results (default: 10)
        strength: Strength to weight results (70/30 name/strength)
        is_active: Filter by active status
        exact_match: Use exact match instead of fuzzy (default: False)
        base: Override base URL
        token: Bearer token for auth
        timeout: Request timeout in seconds

    Returns:
        List of drug records sorted by similarity, each with a "similarity" field.
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")
    if not brand:
        raise ValueError("brand is required")

    url = _join(base or DRUG_API_URL, SEARCH_BRAND_PATH)
    params: dict[str, Any] = {"pharmacy_id": pharmacy_id, "brand": brand}
    if limit is not None:
        params["limit"] = int(limit)
    if strength:
        params["strength"] = strength
    if is_active is not None:
        params["is_active"] = _bool_param(is_active)
    if exact_match is not None:
        params["exact_match"] = _bool_param(exact_match)

    resp = requests.get(url, headers=_headers(token=token), params=params, timeout=timeout)
    return _handle(resp)


def search_by_drug(
    pharmacy_id: str,
    drug: str,
    limit: Optional[int] = 10,
    *,
    is_active: Optional[bool] = None,
    exact_match: Optional[bool] = None,
    base: Optional[str] = None,
    token: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> List[dict]:
    """
    Fuzzy search by drug field using trigram similarity.

    Args:
        pharmacy_id: Pharmacy identifier (required)
        drug: Drug description to search (required)
        limit: Max results (default: 10)
        is_active: Filter by active status
        exact_match: Use exact match instead of fuzzy (default: False)
        base: Override base URL
        token: Bearer token for auth
        timeout: Request timeout in seconds

    Returns:
        List of drug records sorted by similarity, each with a "similarity" field.
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")
    if not drug:
        raise ValueError("drug is required")

    url = _join(base or DRUG_API_URL, SEARCH_DRUG_PATH)
    params: dict[str, Any] = {"pharmacy_id": pharmacy_id, "drug": drug}
    if limit is not None:
        params["limit"] = int(limit)
    if is_active is not None:
        params["is_active"] = _bool_param(is_active)
    if exact_match is not None:
        params["exact_match"] = _bool_param(exact_match)

    resp = requests.get(url, headers=_headers(token=token), params=params, timeout=timeout)
    return _handle(resp)


def count_by_pharmacy(
    pharmacy_id: str,
    *,
    base: Optional[str] = None,
    token: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """
    Count drug records for a pharmacy.

    Args:
        pharmacy_id: Pharmacy identifier (required)
        base: Override base URL
        token: Bearer token for auth
        timeout: Request timeout in seconds

    Returns:
        {"pharmacy_id": str, "total": int, "active": int, "inactive": int}
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")

    url = _join(base or DRUG_API_URL, COUNT_PATH)
    params = {"pharmacy_id": pharmacy_id}
    resp = requests.get(url, headers=_headers(token=token), params=params, timeout=timeout)
    return _handle(resp)


def delete_by_pharmacy(
    pharmacy_id: str,
    *,
    base: Optional[str] = None,
    token: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """
    Delete all drugs for a pharmacy.

    Args:
        pharmacy_id: Pharmacy identifier (required)
        base: Override base URL
        token: Bearer token for auth
        timeout: Request timeout in seconds

    Returns:
        {"pharmacy_id": str, "deleted_count": int, "message": str}
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")

    url = _join(base or DRUG_API_URL, DELETE_BY_PHARMACY_PATH)
    params = {"pharmacy_id": pharmacy_id}
    resp = requests.delete(url, headers=_headers(token=token), params=params, timeout=timeout)
    return _handle(resp)


def list_pharmacies(
    *,
    base: Optional[str] = None,
    token: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """
    List all unique pharmacy IDs in the database.

    Args:
        base: Override base URL
        token: Bearer token for auth
        timeout: Request timeout in seconds

    Returns:
        {"pharmacy_ids": List[str]}
    """
    url = _join(base or DRUG_API_URL, LIST_PHARMACIES_PATH)
    resp = requests.get(url, headers=_headers(token=token), timeout=timeout)
    return _handle(resp)


def get_all_by_pharmacy(
    pharmacy_id: str,
    *,
    is_active: Optional[bool] = None,
    limit: Optional[int] = 100,
    offset: Optional[int] = 0,
    base: Optional[str] = None,
    token: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """
    Get all drugs for a pharmacy with pagination.

    Args:
        pharmacy_id: Pharmacy identifier (required)
        is_active: Filter by active status
        limit: Max records (default: 100)
        offset: Records to skip (default: 0)
        base: Override base URL
        token: Bearer token for auth
        timeout: Request timeout in seconds

    Returns:
        {
            "pharmacy_id": str,
            "total": int,
            "offset": int,
            "limit": int,
            "count": int,
            "items": List[dict]
        }
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")

    url = _join(base or DRUG_API_URL, ALL_BY_PHARMACY_PATH)
    params: dict[str, Any] = {"pharmacy_id": pharmacy_id}

    if limit is not None:
        params["limit"] = max(1, int(limit))
    if offset is not None:
        params["offset"] = max(0, int(offset))
    if is_active is not None:
        params["is_active"] = _bool_param(is_active)

    resp = requests.get(url, headers=_headers(token=token), params=params, timeout=timeout)
    return _handle(resp)


def update_details(
    pharmacy_id: str,
    din: str,
    *,
    description: Optional[str] = None,
    form: Optional[str] = None,
    strength: Optional[str] = None,
    route: Optional[str] = None,
    base: Optional[str] = None,
    token: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """
    Bulk update details for all rows matching (pharmacy_id, DIN).

    Args:
        pharmacy_id: Pharmacy identifier (required)
        din: Drug Identification Number (required)
        description: New description value
        form: New form value
        strength: New strength value
        route: New route value
        base: Override base URL
        token: Bearer token for auth
        timeout: Request timeout in seconds

    Returns:
        {
            "pharmacy_id": str,
            "din": str,
            "updated_count": int,
            "updated_fields": List[str],
            "items": List[dict]
        }

    Raises:
        ValueError: If no update fields provided
    """
    if not pharmacy_id:
        raise ValueError("pharmacy_id is required")
    if not din:
        raise ValueError("din is required")

    payload: dict[str, Any] = {"pharmacy_id": pharmacy_id, "din": din}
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

    url = _join(base or DRUG_API_URL, UPDATE_DETAILS_PATH) + "/"
    resp = requests.post(
        url,
        headers=_headers({"Content-Type": "application/json"}, token),
        json=payload,
        timeout=timeout,
    )
    return _handle(resp)


# ---------------------------------------------------------------------------
# Demo
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    DRUG_API_URL = "http://127.0.0.1:8000/api/pharmacy-drug"

    try:
        if os.path.exists("sample_drugs.csv"):
            print("Uploading CSV...")
            print(upload_csv("P1", csv_path="sample_drugs.csv", is_active=True))

        print("By DIN (active):", get_by_din("P1", "11111", is_active=True))
        print("Search brand:", search_by_brand("P1", "BrandA", limit=5))
        print("Search drug:", search_by_drug("P1", "Paracetamol", limit=5, is_active=False))
        print("Count:", count_by_pharmacy("P1"))
        print("List pharmacies:", list_pharmacies())
        print(
            "Update details:",
            update_details("P1", "11111", form="Tablet", strength="500 mg"),
        )

    except APIError as e:
        print("APIError:", e)
    except Exception as e:
        print("Error:", e)

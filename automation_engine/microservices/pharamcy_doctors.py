#!/usr/bin/env python3
"""
Doctor API Client (Pharmacy-Doctor)

This lightweight client wraps all available endpoints in the Doctor service:
- GET /count/
- POST /upload/         (multipart CSV upload)
- POST /search/
- POST /fix-names/

Usage:
    - Import and call functions directly from your application, OR
    - Run this file as a script to see quick examples.

Requirements:
    pip install requests

Environment:
    Optionally set DOCTOR_API_BASE_URL to override the default base URL.
    Otherwise it uses the `base_url` global defined below.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import requests


# ---------------------------------------------------------------------------
# Global base URL (override via env DOCTOR_API_BASE_URL if desired)
# ---------------------------------------------------------------------------
base_url: str = os.environ.get("DOCTOR_API_BASE_URL", "http://localhost:8000/doctor")


def _url(path: str) -> str:
    """
    Join `base_url` with a relative path, guaranteeing a single slash.
    """
    return f"{base_url.rstrip('/')}/{path.lstrip('/')}"


def _request(
    method: str,
    path: str,
    *,
    expected_status: Union[int, Tuple[int, ...]] = (200, 201),
    timeout: int = 30,
    **kwargs: Any,
) -> requests.Response:
    """
    Internal helper to perform HTTP requests and raise informative errors.

    Args:
        method: HTTP method, e.g. 'GET', 'POST'.
        path: Relative API path (e.g. 'count/').
        expected_status: Int or tuple of acceptable HTTP status codes.
        timeout: Requests timeout in seconds.
        **kwargs: Passed through to `requests.request`.

    Raises:
        requests.HTTPError: If the response status is not in `expected_status`.
    """
    url = _url(path)
    resp = requests.request(method, url, timeout=timeout, **kwargs)
    ok_statuses = (expected_status,) if isinstance(expected_status, int) else expected_status
    if resp.status_code not in ok_statuses:
        # Attempt to extract JSON error; fall back to text
        try:
            detail = resp.json()
        except ValueError:
            detail = resp.text
        raise requests.HTTPError(
            f"Unexpected {resp.status_code} from {url}.\nDetails: {detail}",
            response=resp,
        )
    return resp


# ---------------------------------------------------------------------------
# Public API functions
# ---------------------------------------------------------------------------
def get_doctor_count(pharmacy_id: Optional[str] = None) -> int:
    """
    Count doctors in the database.

    Endpoint: GET /count/
    Query Params:
        pharmacy_id (str | None): If provided, filters count to this pharmacy.
            - Pass '' (empty string) to *not* filter (same as omitting).
            - Pass None to omit the parameter entirely.
    Returns:
        int: Total count (possibly filtered).

    Raises:
        requests.HTTPError if the request fails.

    Example:
        >>> get_doctor_count()                 # total across all
        >>> get_doctor_count('pharmacy_1')     # only pharmacy_1
    """
    params: Dict[str, Optional[str]] = {}
    if pharmacy_id is not None:
        params["pharmacy_id"] = pharmacy_id
    resp = _request("GET", "count/", params=params, expected_status=200)
    data = resp.json()
    return int(data.get("count", 0))


def upload_doctors_csv(file_path: Union[str, Path], pharmacy_id: Optional[str] = None) -> Dict[str, Any]:
    """
    Bulk upload doctors via CSV (multipart).

    Endpoint: POST /upload/
    Body (multipart/form-data):
        - file (required): CSV file with headers: DoctorName, City, Phone
        - pharmacy_id (optional): Associates imported rows with a pharmacy

    CSV Requirements:
        Header row must include exactly these headers (case-sensitive):
            DoctorName, City, Phone
        Each subsequent row provides values for those columns.
        The server is tolerant to UTF‑8 or Latin‑1 encodings and strips embedded NULs.

    Returns:
        dict: {"created": <int>} count of newly created rows.

    Raises:
        requests.HTTPError on non-201 status (e.g., missing headers or file).

    Example:
        >>> upload_doctors_csv('doctors.csv', pharmacy_id='ph1')
        {'created': 42}
    """
    file_path = Path(file_path)
    if not file_path.exists():
        raise FileNotFoundError(f"CSV not found: {file_path}")

    files = {"file": (file_path.name, file_path.read_bytes())}
    data: Dict[str, Optional[str]] = {}
    if pharmacy_id is not None:
        data["pharmacy_id"] = pharmacy_id

    resp = _request("POST", "upload/", files=files, data=data, expected_status=201)
    return resp.json()


def search_doctors(
    *,
    pharmacy_id: Optional[str] = None,
    doctor_name: str = "",
    list_count: int = 10,
) -> List[Dict[str, Any]]:
    """
    Search doctors with trigram similarity, optionally filtered by pharmacy.

    Endpoint: POST /search/
    JSON Body:
        pharmacy_id (str | null | omitted):
            - Provide a concrete value (e.g., "ph1") to limit results to that pharmacy.
            - Provide an empty string "" to search only records with NULL/blank pharmacy_id.
            - Omit or pass null to NOT filter by pharmacy_id (server treats null/omitted
              as searching unassigned entries).
        doctor_name (str): Name or partial to score with trigram similarity.
        list_count (int): Max number of results (>=1).

    Returns:
        List[dict]: Each dict includes:
            id, pharmacy_id, name, first_name, last_name, aliases, phone, city, similarity

    Raises:
        requests.HTTPError on non-200 status.

    Example:
        >>> search_doctors(pharmacy_id='ph1', doctor_name='Alice', list_count=5)
        >>> search_doctors(pharmacy_id='', doctor_name='Ali')  # only NULL/blank pharmacy_id
    """
    payload: Dict[str, Any] = {
        "doctor_name": doctor_name or "",
        "list_count": int(list_count),
    }
    # Only include pharmacy_id if caller explicitly set it; keep behavior transparent.
    if pharmacy_id is not None:
        payload["pharmacy_id"] = pharmacy_id

    headers = {"Content-Type": "application/json"}
    resp = _request("POST", "search/", headers=headers, data=json.dumps(payload), expected_status=200)
    return list(resp.json())


def fix_doctor_names(
    *,
    pharmacy_id: Optional[str],
    name: str,
    city: Optional[str],
    phone: Optional[str],
    first_name: Optional[str] = None,
    last_name: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Update first/last name for a specific record identified by a composite key.

    Endpoint: POST /fix-names/
    Identity (all required to match ONE existing record):
        - pharmacy_id (str | '' | null):
            Use '' or null to target records where pharmacy_id is NULL.
        - name (str): The exact stored `name` value.
        - city (str | '' | null): ''/null target NULL.
        - phone (str | '' | null): ''/null target NULL.

    Update fields (optional):
        - first_name (str | '' | omitted): Provide to set ('' clears it).
        - last_name  (str | '' | omitted): Provide to set ('' clears it).

    Returns:
        dict: The full doctor record after update.

    Raises:
        - HTTP 404 if no matching record exists.
        - HTTP 400 for bad payloads.
        - requests.HTTPError on any non-200 response.

    Example:
        >>> fix_doctor_names(
        ...     pharmacy_id='ph1',
        ...     name='Bob, B.',
        ...     city='CityY',
        ...     phone='222',
        ...     first_name='Robert'  # last_name omitted => remains unchanged
        ... )
    """
    payload: Dict[str, Any] = {
        "pharmacy_id": pharmacy_id,
        "name": name,
        "city": city,
        "phone": phone,
    }
    # Only include fields to update if explicitly provided by the caller
    if first_name is not None:
        payload["first_name"] = first_name
    if last_name is not None:
        payload["last_name"] = last_name

    headers = {"Content-Type": "application/json"}
    resp = _request("POST", "fix-names/", headers=headers, data=json.dumps(payload), expected_status=200)
    return resp.json()


# ---------------------------------------------------------------------------
# CLI demo (optional)
# ---------------------------------------------------------------------------
def _demo() -> None:
    """
    Quick demo when running this file directly.
    Adjust `base_url` and uncomment examples to try them.
    """
    print(f"Using base_url = {base_url!r}")

    # 1) Count
    # print("Total doctors:", get_doctor_count())
    # print("Doctors in 'ph1':", get_doctor_count("ph1"))

    # 2) Upload CSV
    # print(upload_doctors_csv("sample_doctors.csv", pharmacy_id="ph1"))

    # 3) Search
    # results = search_doctors(pharmacy_id="", doctor_name="Alice", list_count=5)
    # print(json.dumps(results, indent=2))

    # 4) Fix names
    # updated = fix_doctor_names(
    #     pharmacy_id="ph1",
    #     name="Bob, B.",
    #     city="CityY",
    #     phone="222",
    #     first_name="Robert",
    # )
    # print(json.dumps(updated, indent=2))


if __name__ == "__main__":
    _demo()

"""
Formulary Drug API client.

This module provides convenience functions to call your server's Formulary endpoints
using a `base_url` (e.g., "https://api.example.com"). Each function performs a **real HTTP call**
and includes complete docstrings with input formats and examples.

Dependencies
------------
- requests

Common Parameters
-----------------
- base_url: str
    Base URL to your service (no trailing slash required). Example: "https://api.example.com"
- timeout: float | tuple | None
    Optional `requests` timeout. Defaults to 15 seconds.
- headers: dict | None
    Optional headers (for auth etc.). Example: {"Authorization": "Bearer <token>"}

Error Handling
--------------
All functions raise `APIError` on non-2xx responses with details from the server.
"""

from __future__ import annotations

from typing import Any, Dict, Optional
import json
import requests


# -----------------------------
# Global config (set this!)
# -----------------------------
base_url: str = "http://16.52.90.224/api/drug/"   # e.g., "http://10.0.0.5/api/" or "https://example.com/api/"


class APIError(RuntimeError):
    """Raised when the API returns a non-2xx response."""
    def __init__(self, status_code: int, message: str, *, url: str, payload: Dict[str, Any] | None = None):
        super().__init__(f"{status_code}: {message}")
        self.status_code = status_code
        self.message = message
        self.url = url
        self.payload = payload or {}


def _join(path: str) -> str:
    base = base_url[:-1] if base_url.endswith('/') else base_url
    return f"{base}{path}"


def _post(
        path: str, data: Dict[str, Any], *,
        timeout: Optional[float] = 15, headers: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    url = _join(path)
    h = {"Content-Type": "application/json"}
    if headers:
        h.update(headers)
    resp = requests.post(url, data=json.dumps(data), headers=h, timeout=timeout)
    if 200 <= resp.status_code < 300:
        try:
            return resp.json()
        except ValueError:
            raise APIError(resp.status_code, "Invalid JSON in response", url=url, payload=data)
    else:
        try:
            body = resp.json()
            msg = body.get("error") or body.get("detail") or body.get("message") or resp.text
        except ValueError:
            msg = resp.text
        raise APIError(resp.status_code, msg, url=url, payload=data)


# ------------------------------
# Formulary endpoints
# ------------------------------

def f_get_by_din(
        *, din: str,
        limit: Optional[int] = None, timeout: Optional[float] = 15, headers: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    """
    Formulary | Search by DIN.

    Endpoint
    --------
    POST {base_url}/formulary/din

    Request JSON
    ------------
    {
      "din": "8-digit DIN string or number",
      "limit": 10            # optional
    }

    Parameters
    ----------
    din : str
        Drug Identification Number to query (exact match).
    limit : int, optional
        Max number of matches to return.
    timeout : float, optional
        Requests timeout (seconds). Defaults to 15.
    headers : dict, optional
        Extra HTTP headers (e.g. Authorization).

    Returns
    -------
    dict
        JSON object with key "matches": list[FormularyRecord-like] from your API.

    Raises
    ------
    APIError
        If the server returns a non-2xx response.

    Example
    -------
    >>> f_get_by_din("https://api.example.com", din="02345678", limit=5)
    {'matches': [ ... ]}
    """
    payload = {"din": din}
    if limit is not None:
        payload["limit"] = limit
    return _post("/formulary/din", payload, timeout=timeout, headers=headers)


def f_get_by_din_strength_form(
        *, din: str, strength: str, form: str,
        limit: Optional[int] = None, timeout: Optional[float] = 15, headers: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    """
    Formulary | DIN + Strength + Form (similarity).

    Endpoint
    --------
    POST {base_url}/formulary/din-strength-form

    Request JSON
    ------------
    {
      "din": "8-digit DIN string or number (exact filter)",
      "strength": "strength to fuzzy match (e.g., '500 mg')",
      "form": "dosage form to fuzzy match (e.g., 'tablet')",
      "limit": 10            # optional
    }

    Parameters
    ----------
    din : str
        Exact DIN to filter.
    strength : str
        Strength string to similarity match.
    form : str
        Dosage form string to similarity match.
    limit : int, optional
        Max number of results.
    timeout : float, optional
        Requests timeout (seconds). Defaults to 15.
    headers : dict, optional
        Extra HTTP headers (e.g. Authorization).

    Returns
    -------
    dict
        {'matches': [{'match': {...record...}, 'similarity': float}, ...]}

    Raises
    ------
    APIError
        If the server returns a non-2xx response.
    """
    payload = {"din": din, "strength": strength, "form": form}
    if limit is not None:
        payload["limit"] = limit
    return _post("/formulary/din-strength-form", payload, timeout=timeout, headers=headers)


def f_get_by_generic_strength_form(
        *, generic_name: str, strength: str, form: str,
        limit: Optional[int] = None, timeout: Optional[float] = 15, headers: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    """
    Formulary | Generic + Strength + Form (similarity).

    Endpoint
    --------
    POST {base_url}/formulary/generic-strength-form

    Request JSON
    ------------
    {
      "generic_name": "exact generic name filter (e.g., 'acetaminophen')",
      "strength": "strength to fuzzy match (e.g., '500 mg')",
      "form": "dosage form to fuzzy match (e.g., 'tablet')",
      "limit": 10            # optional
    }

    Parameters
    ----------
    generic_name : str
        Exact generic name to filter.
    strength : str
        Strength string to similarity match.
    form : str
        Dosage form string to similarity match.
    limit : int, optional
        Max number of results.
    timeout : float, optional
        Requests timeout (seconds). Defaults to 15.
    headers : dict, optional
        Extra HTTP headers (e.g. Authorization).

    Returns
    -------
    dict
        {'matches': [{'match': {...record...}, 'similarity': float}, ...]}

    Raises
    ------
    APIError
        If the server returns a non-2xx response.
    """
    payload = {"generic_name": generic_name, "strength": strength, "form": form}
    if limit is not None:
        payload["limit"] = limit
    return _post("/formulary/generic-strength-form", payload, timeout=timeout, headers=headers)


def f_search_by_drug_strength_form(
        *, drug_name: str, strength: str, form: str,
        limit: Optional[int] = None, timeout: Optional[float] = 15, headers: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    """
    Formulary | Drug + Strength + Form (similarity on all).

    Endpoint
    --------
    POST {base_url}/formulary/drug-strength-form

    Request JSON
    ------------
    {
      "drug_name": "free-text drug/brand string to fuzzy match",
      "strength": "strength to fuzzy match (e.g., '10 mg/ml')",
      "form": "dosage form to fuzzy match (e.g., 'solution')",
      "limit": 10            # optional
    }

    Parameters
    ----------
    drug_name : str
        Drug/brand name to similarity match.
    strength : str
        Strength string to similarity match.
    form : str
        Dosage form string to similarity match.
    limit : int, optional
        Max number of ranked results.
    timeout : float, optional
        Requests timeout (seconds). Defaults to 15.
    headers : dict, optional
        Extra HTTP headers (e.g. Authorization).

    Returns
    -------
    dict
        {'matches': [{'match': {...record...}, 'similarity': float}, ...]}

    Raises
    ------
    APIError
        If the server returns a non-2xx response.

    Example
    -------
    >>> f_search_by_drug_strength_form(
    ...     "https://api.example.com",
    ...     drug_name="metformin",
    ...     strength="500 mg",
    ...     form="tablet",
    ...     limit=10
    ... )
    {'matches': [ ... ]}
    """
    payload = {"drug_name": drug_name, "strength": strength, "form": form}
    if limit is not None:
        payload["limit"] = limit
    return _post("/formulary/drug-strength-form", payload, timeout=timeout, headers=headers)


__all__ = [
    "APIError",
    "f_get_by_din",
    "f_get_by_din_strength_form",
    "f_get_by_generic_strength_form",
    "f_search_by_drug_strength_form",
]

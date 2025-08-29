"""
Health Canada Drug API client.

This module provides convenience functions to call your server's Health Canada endpoints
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
base_url: str = "http://16.52.90.224/api/drug/"  # e.g., "http://10.0.0.5/api/" or "https://example.com/api/"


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
# Health Canada endpoints
# ------------------------------

def hc_get_by_din(
        *, din: str,
        limit: Optional[int] = None, timeout: Optional[float] = 15, headers: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    """
    HealthCanada | Search by DIN.

    Endpoint
    --------
    POST {base_url}/healthcanada/din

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
        JSON object with key "matches": list[FlatDrugRecord-like] from your API.

    Raises
    ------
    APIError
        If the server returns a non-2xx response.

    Example
    -------
    >>> hc_get_by_din("https://api.example.com", din="02345678", limit=5)
    {'matches': [ ... ]}
    """
    payload = {"din": din}
    if limit is not None:
        payload["limit"] = limit

    return _post("/healthcanada/din", payload, timeout=timeout, headers=headers)


def hc_search_by_product(
        *, product: str, limit: Optional[int] = None,
        timeout: Optional[float] = 15, headers: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    """
    HealthCanada | Product (similarity).

    Endpoint
    --------
    POST {base_url}/healthcanada/product

    Request JSON
    ------------
    {
      "product": "brand or product name to match (fuzzy)",
      "limit": 10            # optional
    }

    Parameters
    ----------
    product : str
        Product/brand string to fuzzy match.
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
    """
    payload = {"product": product}
    if limit is not None:
        payload["limit"] = limit
    return _post("/healthcanada/product", payload, timeout=timeout, headers=headers)


def hc_search_by_product_strength(
        *, product: str, strength: str,
        limit: Optional[int] = None, timeout: Optional[float] = 15, headers: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    """
    HealthCanada | Product + Strength (similarity).

    Endpoint
    --------
    POST {base_url}/healthcanada/product-strength

    Request JSON
    ------------
    {
      "product": "exact product name to filter",
      "strength": "strength to fuzzy match (e.g., '500 mg')",
      "limit": 10            # optional
    }

    Parameters
    ----------
    product : str
        Exact product filter (server-side exact match).
    strength : str
        Strength to similarity match against.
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
    payload = {"product": product, "strength": strength}
    if limit is not None:
        payload["limit"] = limit
    return _post("/healthcanada/product-strength", payload, timeout=timeout, headers=headers)


def hc_search_by_company_product_strength(
        *, company: str, product: str, strength: str,
        limit: Optional[int] = None, timeout: Optional[float] = 15, headers: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    """
    HealthCanada | Company + Product + Strength (similarity).

    Endpoint
    --------
    POST {base_url}/healthcanada/company-product-strength

    Request JSON
    ------------
    {
      "company": "exact company/manufacturer name",
      "product": "exact product name",
      "strength": "strength to fuzzy match (e.g., '10 mg/ml')",
      "limit": 10            # optional
    }

    Parameters
    ----------
    company : str
        Exact manufacturer/company filter.
    product : str
        Exact product filter.
    strength : str
        Strength string to similarity match.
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
    payload = {"company": company, "product": product, "strength": strength}
    if limit is not None:
        payload["limit"] = limit
    return _post("/healthcanada/company-product-strength", payload, timeout=timeout, headers=headers)


__all__ = [
    "APIError",
    "hc_get_by_din",
    "hc_search_by_product",
    "hc_search_by_product_strength",
    "hc_search_by_company_product_strength",
]

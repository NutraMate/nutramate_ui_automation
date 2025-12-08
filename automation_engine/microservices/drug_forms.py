# drug_form_client.py
# Minimal client for:
#   1) POST /api/drug-form/resolve/        -> resolve_drug_form()
#   2) POST /api/similarity/group-score/   -> group_similarity()
#
# Usage:
#   from drug_form_client import base_url, resolve_drug_form, group_similarity
#   base_url = "http://<ip-or-host>/api/"   # set once
#   print(resolve_drug_form("Inj Ceftriaxone 1 g IV"))
#   print(group_similarity({"key1": ["kv_1", "kv_2"], "key2": ["vk_2", "vk_1", "vk3"]}))
#
# Requires: requests (pip install requests)

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Tuple
import requests

# -----------------------------
# Global config (set this!)
# -----------------------------
base_url: str = "http://3.99.110.242/api/"   # e.g., "http://10.0.0.5/api/" or "https://example.com/api/"

# Optional: add an auth token if your server needs it
API_TOKEN: Optional[str] = None  # e.g., "Bearer eyJhbGciOi..."


# -----------------------------
# Exceptions
# -----------------------------
class APIError(RuntimeError):
    """Raised when the API returns a non-2xx response."""
    def __init__(self, status_code: int, message: str, payload: Any = None):
        super().__init__(f"APIError {status_code}: {message}")
        self.status_code = status_code
        self.payload = payload


# -----------------------------
# Models (lightweight)
# -----------------------------
@dataclass(frozen=True)
class ResolveResult:
    """Response model for /drug-form/resolve/"""
    standard_form: Optional[str]
    score: float


@dataclass(frozen=True)
class GroupSimilarityResult:
    """Response model for /similarity/group-score/"""
    scores: Dict[str, float]


# -----------------------------
# Internal helpers
# -----------------------------
def _join_url(*parts: str) -> str:
    # Joins base_url + path pieces cleanly regardless of trailing slashes
    s = base_url.rstrip("/")
    for p in parts:
        s += "/" + p.strip("/")
    s += "/"  # ensure trailing slash (Django friendly)
    return s


def _headers(extra: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    h = {"Content-Type": "application/json"}
    if API_TOKEN:
        h["Authorization"] = API_TOKEN
    if extra:
        h.update(extra)
    return h


def _post_json(path: str, payload: Any, timeout: float = 120.0) -> Dict[str, Any]:
    url = _join_url(path)
    resp = requests.post(url, headers=_headers(), data=json.dumps(payload), timeout=timeout)
    if not (200 <= resp.status_code < 300):
        # try to extract server message
        try:
            msg = resp.json()
        except Exception:
            msg = resp.text
        raise APIError(resp.status_code, f"POST {url} failed", payload=msg)
    try:
        return resp.json()
    except Exception as e:
        raise APIError(resp.status_code, f"Invalid JSON from {url}: {e}", payload=resp.text)


# -----------------------------
# Public API functions
# -----------------------------
def resolve_drug_form(drug_form: str, *, timeout: float = 10.0) -> ResolveResult:
    """
    Calls POST /drug-form/resolve/

    Request body:
      { "drug_form": "<raw form text>" }

    Successful response JSON:
      { "standard_form": "<STRING|null>", "score": <FLOAT> }
    """
    if not isinstance(drug_form, str):
        raise ValueError("drug_form must be a string")

    body = {"drug_form": drug_form}
    data = _post_json("drug-form/resolve/", body, timeout=timeout)
    return ResolveResult(
        standard_form=data.get("standard_form"),
        score=float(data.get("score", 0.0)),
    )


def group_similarity(groups: Mapping[str, List[str]], *, timeout: float = 10.0) -> GroupSimilarityResult:
    """
    Calls POST /similarity/group-score/

    Request body:
      { "groups": { "<key>": ["value1", "value2", ...], ... } }

    Successful response JSON:
      { "scores": { "<key>": <FLOAT 0..1>, ... } }

    Notes:
      - Each score is the mean of pairwise cosine similarities within that list.
      - Lists with fewer than 2 valid strings return 0.0.
    """
    # shallow validation to catch obvious mistakes client-side
    if not isinstance(groups, Mapping):
        raise ValueError("groups must be a mapping/dict of key -> list[str]")
    for k, v in groups.items():
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            raise ValueError(f"groups['{k}'] must be a list[str]")

    body = {"groups": dict(groups)}
    data = _post_json("similarity/group-score/", body, timeout=timeout)
    scores = data.get("scores", {})
    # cast to float
    return GroupSimilarityResult(scores={k: float(v) for k, v in scores.items()})


# -----------------------------
# Simple CLI test (optional)
# -----------------------------
if __name__ == "__main__":
    # Set your base URL once (uncomment & edit):
    # base_url = "http://10.0.0.5/api/"
    # API_TOKEN = "Bearer <token>"  # if your server requires it

    try:
        print("Testing resolve_drug_form...")
        r = resolve_drug_form("Inj Ceftriaxone 1 g IV")
        print("Result:", r)

        print("\nTesting group_similarity...")
        g = group_similarity({
            "key1": ["kv_1", "kv_2"],
            "key2": ["vk_2", "vk_1", "vk3"]
        })
        print("Scores:", g)
    except APIError as e:
        print("APIError:", e.status_code, e)

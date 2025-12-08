"""
Simple Python client for the PaddleOCR v3 microservice.

• All endpoints share a global BASE_URL and API_PREFIX.
• Each endpoint has two helper functions:
    - *_from_path(path, debug=False, storage=None, **kwargs)
    - *_from_image(image, debug=False, storage=None, **kwargs)

`image` may be a NumPy (cv2) array or a PIL.Image.Image. The client always uploads
multipart/form-data under the `images` field, which matches the server.

Endpoints implemented (as per urls.py):
  /api/paddleocr/orientation/
  /api/paddleocr/detect/
  /api/paddleocr/recognize/
  /api/paddleocr/ocr/
  /api/paddleocr/tables/   (requires table_of)

All four image endpoints above now accept either a single image or **multiple images**.
You can pass a single path / cv2 / PIL image, or a Python list/tuple of them.

Usage example:
    from paddleocr_v3_client import (
        set_base_url, orientation_from_path, ocr_from_image, tables_from_path
    )

    set_base_url("http://15.157.138.81")  # or your domain
    print(orientation_from_path("/path/to/img.jpg"))

    import cv2
    img = cv2.imread("/path/to/img.jpg")
    print(ocr_from_image(img))

    print(tables_from_path("/path/to/table.png", table_of="cell"))
"""
from __future__ import annotations

import io
import json
import mimetypes
import os
from typing import Any, Dict, Optional, Tuple, Union, List

import requests

try:
    import numpy as np  # type: ignore
except Exception:  # pragma: no cover
    np = None  # type: ignore

try:
    import cv2  # type: ignore
except Exception:  # pragma: no cover
    cv2 = None  # type: ignore

try:
    from PIL import Image  # type: ignore
except Exception:  # pragma: no cover
    Image = None  # type: ignore

# -----------------------------
# Global configuration
# -----------------------------
BASE_URL: str = "http://15.157.138.81"  # /15.157.138.81

API_PREFIX: str = "/api/paddleocr"  # no trailing slash in prefix
TIMEOUT: int = 60  # seconds

ENDPOINTS = {
    "orientation": f"{API_PREFIX}/orientation/",
    "detect": f"{API_PREFIX}/detect/",
    "recognize": f"{API_PREFIX}/recognize/",
    "ocr": f"{API_PREFIX}/ocr/",
    "tables": f"{API_PREFIX}/tables/",
    "pdf_compare": f"{API_PREFIX}/pdf/compare/",
}

_session: Optional[requests.Session] = None


def _session_get() -> requests.Session:
    global _session
    if _session is None:
        _session = requests.Session()
    return _session


def set_base_url(url: str) -> None:
    """Set the global BASE_URL used for all API calls.

    Example: set_base_url("http://15.157.138.81")
    """
    global BASE_URL
    BASE_URL = url.rstrip("/")


# ------------------------------------
# Image preparation helpers
# ------------------------------------
ImageLike = Union["np.ndarray", "Image.Image"]  # type: ignore[name-defined]

# ------------------------------------
# Helpers to accept single or multiple images
# ------------------------------------
def _ensure_list(obj: Union[str, ImageLike, List[Union[str, ImageLike]]]) -> List[Union[str, ImageLike]]:
    if isinstance(obj, (list, tuple)):
        return list(obj)
    return [obj]  # single -> list of one


def _is_cv2_image(obj: Any) -> bool:
    return (np is not None and isinstance(obj, np.ndarray))


def _is_pil_image(obj: Any) -> bool:
    return (Image is not None and isinstance(obj, Image.Image))


def _encode_cv2_to_jpeg(img: "np.ndarray") -> bytes:  # type: ignore[name-defined]
    if cv2 is None:
        raise RuntimeError("OpenCV (cv2) is required to encode NumPy images.")
    ok, buf = cv2.imencode(".jpg", img)
    if not ok:
        raise ValueError("Failed to encode image with cv2.imencode")
    return buf.tobytes()


def _encode_pil_to_jpeg(img: "Image.Image") -> bytes:  # type: ignore[name-defined]
    bio = io.BytesIO()
    # Ensure 3-channel RGB (server reads color via cv2)
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    elif img.mode == "RGBA":
        img = img.convert("RGB")
    img.save(bio, format="JPEG", quality=95)
    return bio.getvalue()


def _guess_mimetype(path: str) -> str:
    mt, _ = mimetypes.guess_type(path)
    return mt or "application/octet-stream"


def _file_field_from_path(path: str, as_name: Optional[str] = None) -> Tuple[str, bytes, str]:
    """Read file from path -> (filename, data, mimetype)."""
    real = os.path.abspath(path)
    if not os.path.exists(real):
        raise FileNotFoundError(real)
    with open(real, "rb") as f:
        data = f.read()
    fname = as_name or os.path.basename(real) or "upload.jpg"
    return (fname, data, _guess_mimetype(fname))


def _file_field_from_image(image: ImageLike, as_name: Optional[str] = None) -> Tuple[str, bytes, str]:
    """Encode cv2 or PIL image -> (filename, data, mimetype)."""
    if _is_cv2_image(image):
        data = _encode_cv2_to_jpeg(image)  # BGR -> JPEG
    elif _is_pil_image(image):
        data = _encode_pil_to_jpeg(image)
    else:
        raise TypeError("image must be a cv2/numpy array or a PIL.Image.Image")
    fname = as_name or "upload.jpg"
    return (fname, data, "image/jpeg")


# ------------------------------------
# Low-level request helper
# ------------------------------------

def _post(endpoint_key: str, file_field: Tuple[str, bytes, str], *, debug: bool = False,
          storage: Optional[str] = None, extra_form: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """POST a single image to the given endpoint (multipart/form-data)."""
    sess = _session_get()

    url = f"{BASE_URL}{ENDPOINTS[endpoint_key]}"
    files = [("images", file_field)]

    data: Dict[str, Any] = {"debug": json.dumps(bool(debug))}
    if storage:
        data["storage"] = storage
    if extra_form:
        data.update(extra_form)

    resp = sess.post(url, files=files, data=data, timeout=TIMEOUT)
    resp.raise_for_status()
    return resp.json()


# ------------------------------------
# Public API: Orientation
# ------------------------------------

def orientation_from_path(path: Union[str, List[str]], *, debug: bool = False, storage: Optional[str] = None) -> Dict[str, Any]:
    """Call /orientation/ with one or many image paths."""
    if isinstance(path, (list, tuple)):
        return post_many("orientation", list(path), debug=debug, storage=storage)
    return _post("orientation", _file_field_from_path(path), debug=debug, storage=storage)


def orientation_from_image(image: Union[ImageLike, List[ImageLike]], *, debug: bool = False, storage: Optional[str] = None) -> Dict[str, Any]:
    """Call /orientation/ with one or many cv2/PIL images."""
    if isinstance(image, (list, tuple)):
        return post_many("orientation", list(image), debug=debug, storage=storage)
    return _post("orientation", _file_field_from_image(image), debug=debug, storage=storage)


# ------------------------------------
# Public API: Text Detection
# ------------------------------------

def detect_from_path(path: Union[str, List[str]], *, debug: bool = False, storage: Optional[str] = None) -> Dict[str, Any]:
    """Call /detect/ with one or many image paths."""
    if isinstance(path, (list, tuple)):
        return post_many("detect", list(path), debug=debug, storage=storage)
    return _post("detect", _file_field_from_path(path), debug=debug, storage=storage)


def detect_from_image(image: Union[ImageLike, List[ImageLike]], *, debug: bool = False, storage: Optional[str] = None) -> Dict[str, Any]:
    """Call /detect/ with one or many cv2/PIL images."""
    if isinstance(image, (list, tuple)):
        return post_many("detect", list(image), debug=debug, storage=storage)
    return _post("detect", _file_field_from_image(image), debug=debug, storage=storage)


# ------------------------------------
# Public API: Text Recognition
# ------------------------------------

def recognize_from_path(path: Union[str, List[str]], *, debug: bool = False, storage: Optional[str] = None) -> Dict[str, Any]:
    """Call /recognize/ with one or many image paths."""
    if isinstance(path, (list, tuple)):
        return post_many("recognize", list(path), debug=debug, storage=storage)
    return _post("recognize", _file_field_from_path(path), debug=debug, storage=storage)


def recognize_from_image(image: Union[ImageLike, List[ImageLike]], *, debug: bool = False, storage: Optional[str] = None) -> Dict[str, Any]:
    """Call /recognize/ with one or many cv2/PIL images."""
    if isinstance(image, (list, tuple)):
        return post_many("recognize", list(image), debug=debug, storage=storage)
    return _post("recognize", _file_field_from_image(image), debug=debug, storage=storage)


# ------------------------------------
# Public API: OCR (detect + recognize)
# ------------------------------------

def ocr_from_path(path: Union[str, List[str]], *, debug: bool = False, storage: Optional[str] = None) -> Dict[str, Any]:
    """Call /ocr/ with one or many image paths."""
    if isinstance(path, (list, tuple)):
        return post_many("ocr", list(path), debug=debug, storage=storage)
    return _post("ocr", _file_field_from_path(path), debug=debug, storage=storage)


def ocr_from_image(image: Union[ImageLike, List[ImageLike]], *, debug: bool = False, storage: Optional[str] = None) -> Dict[str, Any]:
    """Call /ocr/ with one or many cv2/PIL images."""
    if isinstance(image, (list, tuple)):
        return post_many("ocr", list(image), debug=debug, storage=storage)
    return _post("ocr", _file_field_from_image(image), debug=debug, storage=storage)


# ------------------------------------
# Public API: Table Detection (requires table_of)
# ------------------------------------
_VALID_TABLE_OF = {'table','row','column','cell','patient','patient_drug','doctor','drug','generic_equivalent'}


def tables_from_path(path: str, *, table_of: str, debug: bool = False, storage: Optional[str] = None) -> Dict[str, Any]:
    """Call /tables/ with an image path.

    Args:
        path: image file path
        table_of: one of {'table','row','column','cell'}
        debug: default False
        storage: optional server-side directory (if enabled) to store artifacts
    """
    if table_of not in _VALID_TABLE_OF:
        raise ValueError(f"table_of must be one of {_VALID_TABLE_OF}")
    return _post(
        "tables",
        _file_field_from_path(path),
        debug=debug,
        storage=storage,
        extra_form={"table_of": table_of},
    )


def tables_from_image(image: ImageLike, *, table_of: str, debug: bool = False, storage: Optional[str] = None) -> Dict[str, Any]:
    """Call /tables/ with a cv2/PIL image."""
    if table_of not in _VALID_TABLE_OF:
        raise ValueError(f"table_of must be one of {_VALID_TABLE_OF}")
    return _post(
        "tables",
        _file_field_from_image(image),
        debug=debug,
        storage=storage,
        extra_form={"table_of": table_of},
    )


# ------------------------------------
# Optional: convenience batch helpers
# (kept tiny; server supports multiple files under the same 'images' key)
# ------------------------------------

def _file_field_from_any(obj: Union[str, ImageLike]) -> Tuple[str, bytes, str]:
    if isinstance(obj, str):
        return _file_field_from_path(obj)
    return _file_field_from_image(obj)


def post_many(endpoint_key: str, images: list[Union[str, ImageLike]], *, debug: bool = False,
              storage: Optional[str] = None, extra_form: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    sess = _session_get()
    url = f"{BASE_URL}{ENDPOINTS[endpoint_key]}"

    # prepare a list of (fieldname, (filename, bytes, mimetype)) tuples
    files = [("images", _file_field_from_any(obj)) for obj in images]

    data: Dict[str, Any] = {"debug": json.dumps(bool(debug))}
    if storage:
        data["storage"] = storage
    if extra_form:
        data.update(extra_form)

    resp = sess.post(url, files=files, data=data, timeout=TIMEOUT)
    resp.raise_for_status()
    return resp.json()


# --- 2) PDF helper(s) next to other file helpers ---
def _file_field_from_pdf_path(path: str, as_name: Optional[str] = None) -> Tuple[str, bytes, str]:
    """Read a PDF from path -> (filename, data, mimetype='application/pdf')."""
    real = os.path.abspath(path)
    if not os.path.exists(real):
        raise FileNotFoundError(real)
    with open(real, "rb") as f:
        data = f.read()
    fname = as_name or os.path.basename(real) or "upload.pdf"
    # Force application/pdf because guess_type can sometimes return None
    return (fname, data, "application/pdf")


def _file_field_from_pdf_bytes(data: bytes, as_name: Optional[str] = None) -> Tuple[str, bytes, str]:
    """Wrap raw PDF bytes -> (filename, data, mimetype='application/pdf')."""
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("pdf bytes must be bytes or bytearray")
    fname = as_name or "upload.pdf"
    return (fname, bytes(data), "application/pdf")


# --- 3) Low-level request just for PDF compare (2 files, different field names) ---
def _post_pdf_compare(file1: Tuple[str, bytes, str],
                      file2: Tuple[str, bytes, str],
                      *,
                      debug: bool = False,
                      storage: Optional[str] = None) -> Dict[str, Any]:
    """POST two PDFs to /pdf/compare/ (multipart/form-data with fields pdf1, pdf2)."""
    sess = _session_get()
    url = f"{BASE_URL}{ENDPOINTS['pdf_compare']}"

    files = [
        ("pdf1", file1),  # (filename, bytes, mimetype)
        ("pdf2", file2),
    ]

    data: Dict[str, Any] = {"debug": json.dumps(bool(debug))}
    if storage:
        data["storage"] = storage

    resp = sess.post(url, files=files, data=data, timeout=TIMEOUT)
    resp.raise_for_status()
    return resp.json()


# --- 4) Public API: PDF Compare ---
def pdf_compare_from_paths(pdf1_path: str,
                           pdf2_path: str,
                           *,
                           debug: bool = False,
                           storage: Optional[str] = None) -> Dict[str, Any]:
    """Call /pdf/compare/ with two local PDF file paths."""
    f1 = _file_field_from_pdf_path(pdf1_path)
    f2 = _file_field_from_pdf_path(pdf2_path)
    return _post_pdf_compare(f1, f2, debug=debug, storage=storage)


def pdf_compare_from_bytes(pdf1_bytes: bytes,
                           pdf2_bytes: bytes,
                           *,
                           pdf1_name: str = "pdf1.pdf",
                           pdf2_name: str = "pdf2.pdf",
                           debug: bool = False,
                           storage: Optional[str] = None) -> Dict[str, Any]:
    """Call /pdf/compare/ with in-memory PDF bytes (useful when files are already loaded)."""
    f1 = _file_field_from_pdf_bytes(pdf1_bytes, pdf1_name)
    f2 = _file_field_from_pdf_bytes(pdf2_bytes, pdf2_name)
    return _post_pdf_compare(f1, f2, debug=debug, storage=storage)



if __name__ == "__main__":
    # Quick smoke test (won't run without a live server)
    set_base_url(os.environ.get("PADDLEOCR_API_BASE", BASE_URL))
    print("Configured BASE_URL:", BASE_URL)

    p1 = r"C:\Users\parag\Downloads\b11.pdf"
    p2 = r"C:\Users\parag\Downloads\b11.pdf"

    result = pdf_compare_from_paths(p1, p2)
    print(result)
    exit()

    from PIL import Image
    image_path = r"C:\Users\parag\Downloads\0_original_image.png"
    rs = tables_from_image(Image.open(image_path), table_of="patient")
    print(rs)

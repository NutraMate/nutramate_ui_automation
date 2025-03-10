"""UI analysis API."""

import io
import json
import time
from typing import Any, override

import requests

from . import SCREEN_ANALYSIS_URL as URL




def call_ui_analysis(screenshot, details: dict[str, Any]) -> dict[str, Any]:
    """Call UI analysis API with screenshot and details.
    
    Args:
        screenshot: PIL Image object
        details: Dictionary with analysis parameters
        
    Returns:
        JSON response from API or error dict
    """
    if not screenshot:
        return {"error": "No screenshot provided"}
        
    try:
        # Use context manager for automatic cleanup
        screenshot = screenshot.convert("L")
        with io.BytesIO() as image_io:
            screenshot.save(image_io, format="JPEG", optimize=True)
            screenshot.save("screenshot.jpg")
            image_io.seek(0)
            
            files = {"screenshot": ("screenshot.jpg", image_io, "image/jpeg")}
            data = {"details": json.dumps(details)}
            
            response = requests.post(URL, files=files, data=data, timeout=30)
            response.raise_for_status()
            
            return response.json()
            
    except requests.exceptions.RequestException as e:
        return {"error": f"API request failed: {str(e)}"}
    except (ValueError, AttributeError) as e:
        return {"error": f"Invalid screenshot or details: {str(e)}"}


class UIAnalysis:
    @override
    def __init__(
        self, image, win_corr=None, win_size=None, screen_section="full", logger=None
    ) -> None:
        self.image = image
        self.win_corr = [0, 0] if win_corr is None else win_corr
        self.win_size = [] if win_size is None else win_size
        self.screen_section = screen_section

        self.logging = logger

    def request_format(
        self,
        operation=None,
        search_words=None,
        column_keys=None,
        record_keys=None,
        return_params=None,
    ) -> dict[str, Any]:
        return {
            "screen_section": self.screen_section,
            "operation": operation if operation is not None else "",
            "window_pixel": self.win_corr,
            "windows_size": self.win_size,
            "search_words": search_words if search_words is not None else [],
            "column_keys": column_keys if column_keys is not None else [],
            "record_keys": record_keys if record_keys is not None else [],
            "return_params": return_params if return_params is not None else {},
        }

    def find_words_positions(self, search_words, return_params):
        st_time = time.time()
        request = self.request_format(
            operation="find_words_positions",
            search_words=search_words,
            return_params=return_params,
        )
        response = call_ui_analysis(self.image, request)
        et_time = format(time.time() - st_time, ".2f")
        self.logging.info(f"find_words_positions ({et_time} sec): {response}")

        return response

    def on_which_screen(self, return_params):
        st_time = time.time()
        request = self.request_format(
            operation="on_which_screen",
            return_params=return_params,
        )
        response = call_ui_analysis(self.image, request)
        et_time = format(time.time() - st_time, ".2f")
        self.logging.info(f"on_which_screen ({et_time} sec): {response}")

        return response

    def extract_table_data(self, column_keys, return_params):
        st_time = time.time()
        request = self.request_format(
            operation="extract_table_data",
            column_keys=column_keys,
            return_params=return_params,
        )
        response = call_ui_analysis(self.image, request)
        et_time = format(time.time() - st_time, ".2f")
        self.logging.info(f"extract_table_data ({et_time} sec): {response}")

        return response

    def record_from_table_data(self, column_keys, record_keys, return_params):
        st_time = time.time()
        request = self.request_format(
            operation="record_from_table_data",
            column_keys=column_keys,
            record_keys=record_keys,
            return_params=return_params,
        )
        response = call_ui_analysis(self.image, request)
        et_time = format(time.time() - st_time, ".2f")
        self.logging.info(f"record_from_table_data ({et_time} sec): {response}")

        return response


__all__ = [
    "UIAnalysis",
]

import os
from furl import furl

AWS_GPU = furl("http://34.239.174.192")
AWS_UI_ANALYSIS = furl("http://98.84.24.255")

RXS_EXTRACTOR_URL = f"{AWS_GPU}/rxs_extractor/upload-prescription"
ENCRYPT_ENDPOINT = f"{AWS_GPU}/crypto/encrypt/"
DECRYPT_ENDPOINT = f"{AWS_GPU}/crypto/decrypt/"
SCREEN_ANALYSIS_URL = f"{AWS_UI_ANALYSIS}/process_screenshot/"
COMPARE_PDF_URL = f"{AWS_UI_ANALYSIS}/pdf/compare/"
DRUG_SEARCH_ENDPOINT = f"{AWS_GPU}/drugs/search/"


LOCAL_RUN = os.getenv("LOCAL_RUN", None)
if LOCAL_RUN:
    SCRIPT_TITLE = "run.py"
else:
    SCRIPT_TITLE = "NutraMate AI"

# Export the constant
__all__ = [SCREEN_ANALYSIS_URL]

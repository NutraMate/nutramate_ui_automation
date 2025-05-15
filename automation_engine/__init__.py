from furl import furl

AWS_GPU = furl("http://34.239.174.192")
AWS_UI_ANALYSIS = furl("http://98.84.24.255")

RXS_EXTRACTOR_URL = f"{AWS_GPU}/rxs_extractor/upload-prescription"
SCREEN_ANALYSIS_URL = f"{AWS_UI_ANALYSIS}/process_screenshot/"

USE_LLM = True
KROLL_TITLE = "1-"
SCRIPT_TITLE = "NutraMate AI"
# SCRIPT_TITLE = "run.py"

# Export the constant
__all__ = [SCREEN_ANALYSIS_URL]

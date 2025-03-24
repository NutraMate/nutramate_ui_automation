from furl import furl

AWS_GPU = furl("http://34.239.174.192")
AWS_GPT = furl("http://44.200.24.23")
AWS_UI_ANALYSIS = furl("http://98.84.24.255")

RXS_EXTRACTOR_URL = AWS_GPU / "rxs_extractor/upload-prescription"
SCREEN_ANALYSIS_URL = AWS_UI_ANALYSIS / "process_screenshot/"

USE_GPT = True
KROLL_TITLE = "1-"
# SCRIPT_TITLE = "NutraMate AI"
SCRIPT_TITLE = "run.py"

# Export the constant
__all__ = [SCREEN_ANALYSIS_URL]

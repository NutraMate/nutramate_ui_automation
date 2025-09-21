import os
from furl import furl


AWS_GPU = furl("http://44.211.30.114")
RXS_EXTRACTOR_URL = AWS_GPU.copy().add(path="rxs_extractor/upload-prescription").url
DRUG_SEARCH_ENDPOINT = AWS_GPU.copy().add(path="drugs/search/").url


AWS_CRYPTOGRAPHIC = furl("http://35.182.121.224/api/cryptographic")
ENCRYPT_ENDPOINT = AWS_CRYPTOGRAPHIC.copy().add(path='files-encryption/').url
DECRYPT_ENDPOINT = AWS_CRYPTOGRAPHIC.copy().add(path='files-decryption/').url


LOCAL_RUN = os.getenv("LOCAL_RUN", None)
if LOCAL_RUN:
    SCRIPT_TITLE = "run.py"
else:
    SCRIPT_TITLE = "NutraMate AI"

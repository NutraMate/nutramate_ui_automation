import os
from furl import furl

AWS_CRYPTOGRAPHIC = furl("http://35.182.121.224/api/cryptographic")
ENCRYPT_ENDPOINT = AWS_CRYPTOGRAPHIC.copy().add(path='files-encryption/').url
DECRYPT_ENDPOINT = AWS_CRYPTOGRAPHIC.copy().add(path='files-decryption/').url


LOCAL_RUN = os.getenv("LOCAL_RUN", None)
if LOCAL_RUN:
    SCRIPT_TITLE = "run.py"
else:
    SCRIPT_TITLE = "NutraMate AI"

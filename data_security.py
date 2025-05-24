import os.path

import requests

API_BASE = "http://34.239.174.192/crypto/"

SAMPLE_LOC = (r"C:\Users\kroll.KFP\AppData\Roaming\NedAI\NutramateUIAgent\storage\Scanned_20250515170053"
              r"\scanned_d4f49.jpg")
SAMPLE_NAME = "sample.pdf"
SAMPLE_PATH = os.path.join(SAMPLE_LOC, SAMPLE_NAME)
SAMPLE_ENC_PATH = os.path.join(SAMPLE_LOC, f"{SAMPLE_NAME}.enc")


# Encrypt
with open(SAMPLE_PATH, "rb") as f:
    resp = requests.post(API_BASE + "encrypt/", files={"file": f})
    resp.raise_for_status()
    with open(SAMPLE_ENC_PATH, "wb") as out:
        out.write(resp.content)
        print("Encrypted File:", SAMPLE_ENC_PATH)

# Decrypt
with open(SAMPLE_ENC_PATH, "rb") as f:
    resp = requests.post(API_BASE + "decrypt/", files={"file": f})
    resp.raise_for_status()
    with open(SAMPLE_NAME, "wb") as out:
        out.write(resp.content)
        print("Decrypted File:", SAMPLE_PATH)

import os.path
import time
import requests

API_BASE = "http://localhost:8000/crypto/"
API_BASE = "http://34.239.174.192/crypto/"

SAMPLE_LOC = r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg"
SAMPLE_NAME = "extraction.json"
SAMPLE_PATH = os.path.join(SAMPLE_LOC, SAMPLE_NAME)
SAMPLE_ENC_PATH = os.path.join(SAMPLE_LOC, f"{SAMPLE_NAME}.enc")


# Encrypt
# st_time = time.time()
# with open(SAMPLE_PATH, "rb") as f:
#     resp = requests.post(API_BASE + "encrypt/", files={"file": f})
#     resp.raise_for_status()
#     with open(SAMPLE_ENC_PATH, "wb") as out:
#         out.write(resp.content)
#         print("Encrypted File:", SAMPLE_ENC_PATH)
# print(f"Encryption Time: {time.time() - st_time}")


# Decrypt
st_time = time.time()
with open(r"I:\NutraMateAI\UIAutomation\WorkItem_2025-06-21_05-36\Oaesv.pdf.enc\Oaesv.pdf.enc", "rb") as f:
    resp = requests.post(API_BASE + "decrypt/", files={"file": f})
    resp.raise_for_status()
    with open("Oaesv.pdf", "wb") as out:
        out.write(resp.content)
        print("Decrypted File:", SAMPLE_PATH)
print(f"Decryption Time: {time.time() - st_time}")

"""
crypto_smoke_test.py
Quick manual test for the NutraMate-AI crypto service.

• Saves single-file encrypt/decrypt outputs beside the source file.
• Saves bulk encrypt outputs as <name>.enc (binary) and bulk decrypt
  outputs as roundtrip_<name> (original content) to prove integrity.
"""

import os
import time
import base64
import requests

API_BASE = "http://localhost:8000/crypto/"   # trailing slash required
API_BASE = "http://34.239.174.192/crypto/"

# ---------------------------------------------------------------------------
# 1️⃣  Files you want to test
# ---------------------------------------------------------------------------
FILES = [
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\1.jpg",  # sample 1
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2
    r"C:\Users\parag\AppData\Roaming\NedAI\NutramateUIAgent\storage\WID\1.jpg\sample.pdf",         # sample 2        # sample 2
]

print(f"Number of Files: {len(FILES)}")

# ---------------------------------------------------------------------------
# 3️⃣  Bulk encrypt
# ---------------------------------------------------------------------------
print("\n----- bulk encrypt -----")
st_time = time.time()
multipart = [("files", (os.path.basename(p), open(p, "rb"))) for p in FILES]
bulk_enc = requests.post(API_BASE + "encrypt/bulk/", files=multipart)
bulk_enc.raise_for_status()

enc_manifest = []
for item in bulk_enc.json():
    enc_file_path = os.path.join(os.path.dirname(FILES[0]), item["file"] + ".enc")
    with open(enc_file_path, "wb") as fh:
        fh.write(base64.b64decode(item["encrypted"]))
    print(f"{item['file']}  →  {enc_file_path}")
    enc_manifest.append(enc_file_path)
print(f"Encryption Time: {time.time() - st_time}")

# ---------------------------------------------------------------------------
# 4️⃣  Bulk decrypt
# ---------------------------------------------------------------------------
print("\n----- bulk decrypt -----")
st_time = time.time()
multipart_dec = [
    ("files", (os.path.basename(p), open(p, "rb"))) for p in enc_manifest
]
bulk_dec = requests.post(API_BASE + "decrypt/bulk/", files=multipart_dec)
bulk_dec.raise_for_status()

for item in bulk_dec.json():
    if "decrypted" in item:
        out_path = os.path.join(os.path.dirname(FILES[0]), "roundtrip_" + item["file"])
        with open(out_path, "wb") as fh:
            fh.write(base64.b64decode(item["decrypted"]))
        print(f"{item['file']}  →  {out_path}")
    else:
        print(f"ERROR  {item['file']}  →  {item.get('error')}")
print(f"Decryption Time: {time.time() - st_time}")

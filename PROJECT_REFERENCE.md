# NutraMate Pharmacy Prescription Automation System

A Windows-based UI automation tool that automates prescription data collection, extraction, and upload to Kroll pharmacy management software.

## Project Structure

```
UIAutomation/
├── automation_engine/           # Core automation logic
│   ├── __init__.py             # AWS encryption endpoints, script config
│   ├── kroll_upload_prescription.py  # Main prescription upload orchestrator
│   ├── load_inbound_data.py    # Inbound prescription collection
│   ├── logger.py               # Custom logging with encryption
│   ├── ui_actions.py           # UI interaction primitives
│   ├── ui_analysis.py          # OCR-based UI element detection
│   ├── win_software_controller.py  # Windows API management
│   ├── loader.py               # On-screen progress loader (Tkinter)
│   ├── constants.py            # Pop-up window definitions
│   ├── configs/                # Configuration files
│   │   ├── pharmacy_config.toml
│   │   ├── patient_prescription_uploader_flow.yml
│   │   └── which_screen_checks.yml
│   └── microservices/          # External API clients
│       ├── prescription_extraction.py
│       ├── pharmacy_drugs.py
│       ├── paddleocr_v3.py
│       ├── drug_forms.py
│       └── pharamcy_doctors.py
├── scripts/                    # Utility scripts
│   ├── create_work_crypto.py
│   └── microservices/
├── local_run.py               # CLI entry point
├── run.py                     # Process runner wrapper
└── requirements.txt           # Python dependencies
```

## Core Components

### Entry Points

| File | Purpose |
|------|---------|
| `run.py` | Process runner that executes scripts with config arguments |
| `local_run.py` | CLI dispatcher with subcommands: `upload`, `batch`, `collect` |

### Main Classes

**KrollUploadPrescription** (`kroll_upload_prescription.py`)
- Orchestrates end-to-end prescription upload workflow
- 5-step process: Open Kroll → Patient profile → Doctor selection → Upload PDF → Select drugs

**CollectInboundData** (`load_inbound_data.py`)
- Collects inbound prescriptions from file system
- Creates work items with extracted metadata

**UIAction** (`ui_actions.py`)
- Low-level UI automation: screenshot, click, type, keyboard shortcuts
- Uses PyAutoGUI library

**UIAnalysis** (`ui_analysis.py`)
- OCR-based UI element detection using PaddleOCR
- Fuzzy-matches text to UI elements

**WinSoftwareManager** (`win_software_controller.py`)
- Windows API wrapper for window management
- Enumerates windows, sets positions, handles focus

**Logger** (`logger.py`)
- Custom logging with optional AES-256 encryption
- Supports remote log upload

## Microservices (REST APIs)

| Service | Purpose |
|---------|---------|
| PaddleOCR | OCR on prescription/UI images |
| Prescription Extraction | LLM-based prescription data extraction |
| Pharmacy Drug API | Drug database queries (DIN, brand, generic) |
| Drug Forms API | Drug form resolution |
| Cryptographic Service | File encryption/decryption |

## Configuration Files

- `pharmacy_config.toml` - Pharmacy settings, extraction model, workflow parameters
- `patient_prescription_uploader_flow.yml` - Multi-step automation workflow definition
- `which_screen_checks.yml` - Screen element detection patterns for OCR

## Key Dependencies

- PyAutoGUI - UI automation
- Pillow - Image manipulation
- pandas/NumPy - Data processing
- pywin32 - Windows API
- requests - HTTP calls
- rapidfuzz - Fuzzy string matching
- PyYAML/tomllib - Config parsing
- PyMuPDF (fitz) - PDF manipulation

## Workflow

### Upload Prescription
```
local_run.py upload → KrollUploadPrescription.execute()
  ├─ Step 1: Open Kroll window
  ├─ Step 2: Patient profile lookup/creation
  ├─ Step 3: Doctor selection
  ├─ Step 4: Upload prescription PDF
  └─ Step 5: Drug selection (for each drug)
```

### Collect Inbound
```
local_run.py collect → CollectInboundData.execute()
  ├─ Step 1: Open Kroll window
  ├─ Step 2: Load inbound prescriptions (via extraction API)
  └─ Step 3: Create work items with extracted data
```

## Usage

```bash
# Single prescription upload
python local_run.py upload --folder "C:\path\to\prescription" --config "pharmacy_config.toml"

# Batch processing
python local_run.py batch --folders "C:\rx1" "C:\rx2" --config "pharmacy_config.toml"

# Collect inbound prescriptions
python local_run.py collect --config "pharmacy_config.toml" --work-id "Batch-001"
```

## Platform

- Windows only (requires pywin32, Windows-specific UI automation)
- Python 3.10+
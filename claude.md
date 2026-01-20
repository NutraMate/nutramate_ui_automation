# Claude Code Reference

## Project Overview

NutraMate Pharmacy Prescription Automation - A Windows UI automation tool for uploading prescriptions to Kroll pharmacy software.

## Key Files to Know

| File | Lines | Purpose |
|------|-------|---------|
| `automation_engine/kroll_upload_prescription.py` | ~3300 | Main upload orchestrator - most complex file |
| `automation_engine/load_inbound_data.py` | ~800 | Inbound prescription collection |
| `automation_engine/ui_actions.py` | - | UI automation primitives (PyAutoGUI wrapper) |
| `automation_engine/ui_analysis.py` | - | OCR-based UI element detection |
| `automation_engine/win_software_controller.py` | ~800 | Windows API window management |
| `local_run.py` | - | CLI entry point with subcommands |
| `run.py` | - | Process runner wrapper |

## Architecture

```
Entry Points (run.py, local_run.py)
        ↓
Orchestrators (KrollUploadPrescription, CollectInboundData)
        ↓
UI Layer (UIAction, UIAnalysis, WinSoftwareManager)
        ↓
Microservices (OCR, Drug API, Prescription Extraction)
```

## Configuration

- `automation_engine/configs/pharmacy_config.toml` - Main pharmacy settings
- `automation_engine/configs/patient_prescription_uploader_flow.yml` - Workflow steps
- `automation_engine/configs/which_screen_checks.yml` - Screen detection patterns

## Common Modification Areas

### Adding/Modifying UI Interactions
- Edit `automation_engine/ui_actions.py` for new automation primitives
- Edit `automation_engine/ui_analysis.py` for OCR/element detection changes

### Workflow Changes
- Main logic in `automation_engine/kroll_upload_prescription.py`
- Step methods: `_step1__open_kroll_window()`, `_step2__open_patient_profile()`, etc.
- Drug selection logic is in `_step5__select_rx()` (very long method)

### Adding New Screens/Pop-ups
- Add patterns to `automation_engine/configs/which_screen_checks.yml`
- Add handling in `automation_engine/constants.py`

### API Client Changes
- Microservice clients in `automation_engine/microservices/`
- Each has retry logic and timeout handling

## Important Patterns

1. **Screen Detection**: Uses OCR + fuzzy matching via `which_screen_checks.yml`
2. **Retry Logic**: Most operations have configurable retry counts
3. **Encryption**: Optional AES-256 encryption for sensitive data
4. **Logging**: Custom logger with optional encryption in `logger.py`

## Testing Changes

Run via CLI:
```bash
python local_run.py upload --folder "path/to/test/prescription" --config "pharmacy_config.toml"
```

## Dependencies

Core: PyAutoGUI, pywin32, requests, rapidfuzz, pandas, PyYAML, Pillow, PyMuPDF

## Notes

- Windows-only project
- Interacts with Kroll pharmacy software via UI automation
- Uses external microservices for OCR, drug lookup, prescription extraction
- Sensitive data can be encrypted via remote cryptographic service
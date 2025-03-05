try:
    from .automation_engine.kroll_upload_prescription import KrollUploadPrescription
except (ImportError, ModuleNotFoundError):
    from automation_engine.kroll_upload_prescription import KrollUploadPrescription


if __name__ == "__main__":
    
    prescription_folder = r"I:\NutraMateAI\UIAgent\storage\1"
    kroll = KrollUploadPrescription(prescription_folder, start_over=False)
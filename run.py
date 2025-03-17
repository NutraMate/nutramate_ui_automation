try:
    from .automation_engine.kroll_upload_prescription import KrollUploadPrescription
except (ImportError, ModuleNotFoundError):
    from automation_engine.kroll_upload_prescription import KrollUploadPrescription


def upload(prescription_folder, start_over=True):

    process_instance = KrollUploadPrescription(prescription_folder, start_over)
    result = process_instance.execute()

    return result


if __name__ == "__main__":





    print(f"Taskbar Height: {get_taskbar_height()} pixels")

    exit()
    # prescription_folder = r"I:\NutraMateAI\UIAgent\storage\1"
    prescription_folder = r"C:\Users\Rx\AppData\Roaming\NedAI\NutramateUIAgent\storage\13Mar2025\sample1.pdf"
    kroll = KrollUploadPrescription(prescription_folder, start_over=True)
    ui_response = kroll.execute()
    print(ui_response)

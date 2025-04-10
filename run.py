import os

try:
    from .automation_engine.kroll_upload_prescription import KrollUploadPrescription
    from .automation_engine.load_inbound_data import CollectInboundData
except (ImportError, ModuleNotFoundError):
    from automation_engine.kroll_upload_prescription import KrollUploadPrescription
    from automation_engine.load_inbound_data import CollectInboundData


def upload(prescription_folder, start_over=True):

    process_instance = KrollUploadPrescription(prescription_folder, start_over)
    result = process_instance.execute()

    return result


def main(execute_action="upload_prescription"):
    if execute_action:
        # prescription_folder = r"I:\NutraMateAI\UIAgent\storage\1"
        # pres_folder = r"C:\Users\Rx\AppData\Roaming\NedAI\NutramateUIAgent\storage\13Mar2025\sample1.pdf"
        # pres_folder = r"C:\Users\kroll.KFP\AppData\Roaming\NedAI\NutramateUIAgent\storage\Test 2\sample5.pdf"
        pres_folder = r"C:\Users\kroll.KFP\AppData\Roaming\NedAI\NutramateUIAgent\storage\WorkItem_03_Mar\page_8.png"

        if os.path.exists(os.path.join(pres_folder, "sample.pdf")):
            kroll = KrollUploadPrescription(pres_folder, start_over=True)
            response = kroll.execute()
            print(response)

        # ix = 0
        # for pres in os.listdir(samples_folder):
        #     pres_folder = os.path.join(samples_folder, pres)
        #     if os.path.exists(os.path.join(pres_folder, "sample.pdf")):
        #         kroll = KrollUploadPrescription(pres_folder, start_over=True)
        #         response = kroll.execute()
        #         print(response)
        #
        #         ix += 1
        #         # if ix == 2:
        #         #     break
    else:

        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        inbound_storage = os.path.join(base_dir, "inbound_storage")
        work_storage = os.path.join(base_dir, "storage")

        inbound = CollectInboundData(inbound_storage, work_storage)
        response = inbound.execute()
        print(response)


if __name__ == "__main__":
    main(execute_action="upload_prescription")

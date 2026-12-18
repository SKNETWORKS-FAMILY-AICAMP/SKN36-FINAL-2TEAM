from medical_utils import run_inspection


def main():
    print("약국 데이터 품질 검사 시작")

    run_inspection(
        folder_name="pharmacies",
        facility_name="약국"
    )


if __name__ == "__main__":
    main()
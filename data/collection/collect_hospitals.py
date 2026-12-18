from medical_utils import run_inspection


def main():
    print("병원 데이터 품질 검사 시작")

    run_inspection(
        folder_name="hospitals",
        facility_name="병원"
    )


if __name__ == "__main__":
    main()
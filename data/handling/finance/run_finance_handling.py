from data.handling.finance import (
    handle_base_rate,
    handle_rent_conversion,
    handle_brokerage_fee,
)

HANDLERS = (
    handle_base_rate,
    handle_rent_conversion,
    handle_brokerage_fee,
)


def main():
    for handler in HANDLERS:
        print(f"\n=== {handler.__name__} ===")
        handler.main()

        if not handler.OUTPUT.is_file():
            raise FileNotFoundError(handler.OUTPUT)

    print("\nFINANCE HANDLING: PASS")
    print("OUTPUT FILES: 3")
    print("SERVICE ELIGIBILITY: PENDING")


if __name__ == "__main__":
    main()
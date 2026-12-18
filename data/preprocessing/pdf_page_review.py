import json
from pathlib import Path
from functools import lru_cache

CONFIG = Path(__file__).with_name("pdf_page_reviews.json")


@lru_cache(maxsize=1)
def load_reviews():
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def get_page_review(filename, source_version, page_number):
    default = {
        "page_type": None,
        "ocr_required": None,
        "supplement_required": None,
        "visual_review_status": "UNVERIFIED",
        "visual_review_reason": None,
    }

    document = load_reviews().get(filename)

    if not document:
        return default

    if document["source_version"] != source_version:
        return {
            **default,
            "visual_review_status": "UNVERIFIED",
            "visual_review_reason": "SOURCE_VERSION_CHANGED",
        }

    return {
        **default,
        **document["pages"].get(str(page_number), {}),
    }
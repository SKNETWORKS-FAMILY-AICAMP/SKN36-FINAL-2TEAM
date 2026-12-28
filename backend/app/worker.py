from argparse import ArgumentParser
from logging import basicConfig, getLogger
from time import sleep

import httpx
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from .config import Settings
from .db.session import build_engine
from .integrations.kakao import KakaoClient
from .modules.account.deletion import process_next_deletion
from .modules.recommendations.service import process_next_recommendation
from .modules.reports.worker import process_next_report


logger = getLogger(__name__)


def main(*, fail_next_recommendation: bool = False) -> None:
    basicConfig(level="INFO")
    settings = Settings.from_env()
    engine = build_engine(settings.database_url)
    sessions = sessionmaker(engine)
    try:
        with httpx.Client(timeout=5.0) as client:
            kakao = KakaoClient(settings, client)
            while True:
                try:
                    with sessions() as db:
                        processed = process_next_deletion(db, kakao)
                except SQLAlchemyError:
                    logger.warning("Account deletion worker could not process the queue. Retrying.")
                    processed = False
                try:
                    with sessions() as db:
                        recommended = process_next_recommendation(db, fail_once=fail_next_recommendation)
                    if recommended:
                        fail_next_recommendation = False
                except SQLAlchemyError:
                    logger.warning("Recommendation worker could not process the queue. Retrying.")
                    recommended = False
                try:
                    with sessions() as db:
                        reported = process_next_report(db)
                except SQLAlchemyError:
                    logger.warning("Report worker could not process the queue. Retrying.")
                    reported = False
                if not processed and not recommended and not reported:
                    sleep(2)
    except KeyboardInterrupt:
        return
    finally:
        engine.dispose()


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--fail-next-recommendation", action="store_true",
                        help="Fail one api_design_v3 recommendation so its retry can be tested.")
    main(fail_next_recommendation=parser.parse_args().fail_next_recommendation)

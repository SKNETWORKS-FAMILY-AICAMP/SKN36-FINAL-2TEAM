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
from .modules.contracts.processor import LocalContractProcessor, local_processor_base
from .modules.contracts.review_worker import ContractReviewer, process_next_analysis
from .modules.notifications.sources import load_sources
from .modules.notifications.worker import PushGateway, process_delivery, process_schedule
from .modules.contracts.worker import process_next_document
from .modules.recommendations.lease import recover_expired_development_jobs
from .modules.recommendations.runtime import (
    build_development_executor, load_development_profile,
)
from .modules.recommendations.service import process_next_recommendation
from .modules.reports.worker import process_next_report

logger = getLogger(__name__)


def main(*, fail_next_recommendation: bool = False) -> None:
    basicConfig(level="INFO")
    settings = Settings.from_env()
    profile = load_development_profile(settings)
    engine = build_engine(settings.database_url)
    sessions = sessionmaker(engine)

    try:
        with (
            httpx.Client(timeout=5.0) as client,
            httpx.Client(timeout=settings.model_timeout_seconds, trust_env=False) as model_client,
        ):
            kakao = KakaoClient(settings, client)
            executor = build_development_executor(settings, model_client, profile)
            contract_base = local_processor_base(settings)
            contract_processor = LocalContractProcessor(model_client, settings, contract_base) if contract_base else None
            contract_reviewer = ContractReviewer(model_client, settings, contract_base) if contract_base else None
            push_gateway = None
            if settings.notification_push_gateway_url.startswith("https://") and settings.notification_push_gateway_token:
                push_gateway = PushGateway(model_client, settings.notification_push_gateway_url,
                                           settings.notification_push_gateway_token)
            logger.info("Recommendation worker mode: %s", settings.recommendation_job_mode)

            while True:
                # 회원 탈퇴 작업
                try:
                    with sessions() as db:
                        processed = process_next_deletion(db, kakao)
                except SQLAlchemyError:
                    logger.warning("Account deletion worker could not process the queue. Retrying.")
                    processed = False

                # 추천 작업 및 만료된 Lease 복구
                try:
                    with sessions() as db:
                        if settings.recommendation_job_mode == "DEVELOPMENT":
                            recovered = recover_expired_development_jobs(db)
                            if recovered:
                                logger.warning("Expired recommendation jobs: %s", recovered)

                        recommended = process_next_recommendation(
                            db,
                            fail_once=fail_next_recommendation,
                            executor=executor,
                            job_mode=settings.recommendation_job_mode,
                            session_factory=sessions,
                        )

                    if recommended:
                        fail_next_recommendation = False
                except SQLAlchemyError:
                    logger.warning("Recommendation worker could not process the queue. Retrying.")
                    recommended = False

                # 보고서 생성 작업
                try:
                    with sessions() as db:
                        reported = process_next_report(db)
                except SQLAlchemyError:
                    logger.warning("Report worker could not process the queue. Retrying.")
                    reported = False

                contract_processed = False
                if settings.contract_quarantine_dir:
                    try:
                        with sessions() as db:
                            contract_processed = process_next_document(
                                db, settings.contract_quarantine_dir, contract_processor,
                            )
                    except SQLAlchemyError:
                        logger.warning("Contract document worker could not process its queue. Retrying.")

                analyzed = False
                if contract_reviewer is not None:
                    try:
                        with sessions() as db:
                            analyzed = process_next_analysis(db, contract_reviewer)
                    except SQLAlchemyError:
                        logger.warning("Contract analysis worker could not process its queue. Retrying.")

                scheduled = delivered = False
                try:
                    with sessions() as db:
                        scheduled = process_schedule(db, load_sources(settings.notification_sources_file))
                    if push_gateway is not None:
                        with sessions() as db:
                            delivered = process_delivery(db, push_gateway)
                except SQLAlchemyError:
                    logger.warning("Notification worker could not process its queue. Retrying.")

                if not any((processed, recommended, reported, contract_processed, analyzed, scheduled, delivered)):
                    sleep(2)

    except KeyboardInterrupt:
        return
    finally:
        engine.dispose()


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument(
        "--fail-next-recommendation", action="store_true",
        help="Fail one recommendation so its retry can be tested.",
    )
    main(fail_next_recommendation=parser.parse_args().fail_next_recommendation)

from io import BytesIO

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from ...db.v08 import ensure_service_role
from .schemas import ReportContent


def render_pdf(content: ReportContent) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen.canvas import Canvas

    buffer = BytesIO()
    canvas = Canvas(buffer, pagesize=A4, pageCompression=1)
    font = "HYSMyeongJo-Medium"
    pdfmetrics.registerFont(UnicodeCIDFont(font))
    canvas.setTitle("독립생활 보고서")
    y = 790

    def put(message: str, size: int = 12) -> None:
        nonlocal y
        if y < 55:
            canvas.showPage()
            y = 790
        canvas.setFont(font, size)
        canvas.drawString(50, y, message)
        y -= 22

    def won(value: int | None) -> str:
        return "확인되지 않음" if value is None else f"{value:,}원"

    put(f"독립생활 보고서 · 버전 {content.version}", 20)
    put(f"월세 상한  {won(content.calculation.available_monthly_rent)}")
    put(f"보증금 상한  {won(content.calculation.max_deposit)}")
    put(f"초기 비용  {won(content.calculation.initial_cost)}")
    put(f"데이터 판본  {content.data_version[:52]}", 10)
    put(f"산식 판본  {content.formula_version[:52]}", 10)
    for listing in content.recommendations or []:
        put(f"{listing.region_scope} / {listing.list_type}", 10)
        for item in listing.items:
            put(f"{item.total_rank}위  {item.dong_name[:38]} · {item.score:g}점")
    for warning in content.warnings:
        put(warning.message[:48], 10)
    canvas.save()
    return buffer.getvalue()


def process_next_pdf(db: Session) -> bool:
    with db.begin():
        ensure_service_role(db, "eh_r3_worker")
        row = db.execute(text("""
            SELECT p.report_id,r.content FROM ops.api_report_pdfs p JOIN ops.api_report_jobs r USING(report_id)
            WHERE p.status='QUEUED' ORDER BY p.created_at,p.job_id LIMIT 1 FOR UPDATE OF p SKIP LOCKED
        """)).one_or_none()
        if row is None:
            return False
        try:
            pdf = render_pdf(ReportContent.model_validate(row.content))
        except (ValidationError, ImportError, ValueError):
            pdf, status, error = None, "FAILED", "PDF_RENDER_FAILED"
        else:
            status, error = "SUCCEEDED", None
        db.execute(text("""
            UPDATE ops.api_report_pdfs SET pdf=:pdf,status=:status,error_code=:error,finished_at=clock_timestamp()
            WHERE report_id=:report
        """), {"report": row.report_id, "pdf": pdf, "status": status, "error": error})
        return True

"""Export a weekly Word report from the bundled fictional daily PDFs."""

import argparse
import json
from pathlib import Path

from sqlalchemy import JSON, create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Session

from app.application.aggregation_service import (
    AggregationService,
    build_word_export_context,
)
from app.domain.models.document import Document
from app.domain.models.extraction_job import (
    ExtractionJob,
    ExtractionJobStatus,
    ExtractionTemplate,
)
from app.domain.models.tenant import Tenant
from app.domain.models.user import User
from app.domain.templates.template_loader import load_template
from app.engines.extraction.block_pipeline import BlockExtractionPipeline
from app.infrastructure.db.base import Base
from app.utils.word_export import render_word_template
from app.utils.word_scanner import scan_word_template

SAMPLES = Path(__file__).resolve().parent / "samples"
EXTRACTION_TEMPLATE_ID = "pccc"
EXPECTED_TOTALS = {
    "approved_reports": 2,
    "fire_incidents": 3,
    "explosions": 0,
    "rescue_calls": 2,
    "inspections": 17,
    "scheduled_inspections": 14,
    "unannounced_inspections": 3,
}


def export_demo(output_dir: Path) -> dict:
    sample_paths = sorted(SAMPLES.glob("daily-*.pdf"))
    if len(sample_paths) != 2:
        raise RuntimeError("Expected the two bundled daily PDFs in demo/samples.")

    rules = load_template(EXTRACTION_TEMPLATE_ID)
    pipeline = BlockExtractionPipeline(template=rules)
    word_template = (SAMPLES / "weekly-template.docx").read_bytes()
    scanned = scan_word_template(word_template, use_llm=False)
    jobs = []
    source_references = []
    source_reports = []
    tenant = Tenant(name="Fictional demo workspace")
    reviewer = User(email="reviewer@example.test", password_hash="offline-demo")
    template = ExtractionTemplate(
        tenant=tenant,
        name=rules.template_name,
        schema_definition=scanned["schema_definition"],
        aggregation_rules=scanned["aggregation_rules"],
    )
    for path in sample_paths:
        result = pipeline.run_stage1_from_bytes(path.read_bytes(), path.name)
        if result.status != "ok" or result.output is None:
            raise RuntimeError(f"Extraction failed for {path.name}: {result.errors}")
        validation_errors = result.business_data.get("errors", [])
        if validation_errors:
            raise RuntimeError(
                f"PCCC validation failed for {path.name}: {validation_errors}"
            )
        header = result.output.header
        source_references.append(f"{header.so_bao_cao} ({header.ngay_bao_cao})")
        source_reports.append(
            {
                "report_number": header.so_bao_cao,
                "report_date": header.ngay_bao_cao,
                "staff_on_duty": result.output.phan_I_va_II_chi_tiet_nghiep_vu.quan_so_truc,
            }
        )
        # Mark the fictional records as approved to exercise the export path.
        jobs.append(
            ExtractionJob(
                tenant=tenant,
                document=Document(
                    tenant=tenant, file_name=path.name, mime_type="application/pdf"
                ),
                template=template,
                reviewer=reviewer,
                status=ExtractionJobStatus.APPROVED,
                extracted_data=result.output.model_dump(mode="json"),
            )
        )

    # Bind the real aggregation service to a private, in-memory demo database.
    # SQLite stores the PostgreSQL JSONB and array columns as JSON in this process.
    sqlite_columns = [
        (column, column.type)
        for table in Base.metadata.tables.values()
        for column in table.columns
        if isinstance(column.type, (ARRAY, JSONB))
    ]
    database = create_engine("sqlite:///:memory:")
    try:
        for column, original_type in sqlite_columns:
            column.type = original_type.with_variant(JSON(), "sqlite")
        Base.metadata.create_all(database)
        with Session(database) as session:
            session.add_all(jobs)
            session.flush()
            report = AggregationService(session).aggregate(
                template_id=template.id,
                job_ids=[job.id for job in jobs],
                tenant_id=tenant.id,
                report_name="Báo cáo tổng hợp tuần",
                user_id=reviewer.id,
                description="Hồ sơ nguồn gồm " + " và ".join(source_references) + ".",
            )
            context = build_word_export_context(
                report.aggregated_data,
                extra_context={
                    "approved_jobs": report.approved_jobs,
                    "report_description": report.description,
                },
            )
            summary = {
                "extraction_template": rules.template_id,
                "source_files": [path.name for path in sample_paths],
                "source_reports": source_reports,
                "approved_reports": report.approved_jobs,
                "fire_incidents": context["stt_02_tong_chay"],
                "explosions": context["stt_08_tong_no"],
                "rescue_calls": context["stt_14_tong_cnch"],
                "inspections": context["stt_31_kiem_tra_tong"],
                "scheduled_inspections": context["stt_32_kiem_tra_dinh_ky"],
                "unannounced_inspections": context["stt_33_kiem_tra_dot_xuat"],
            }
            totals = {name: summary[name] for name in EXPECTED_TOTALS}
            if totals != EXPECTED_TOTALS:
                raise RuntimeError(f"Unexpected demo totals: {totals}")

            word_report = render_word_template(word_template, context)
    finally:
        database.dispose()
        for column, original_type in sqlite_columns:
            column.type = original_type

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "weekly-report.docx").write_bytes(word_report)
    (output_dir / "weekly-summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("demo-output"))
    args = parser.parse_args()
    print(json.dumps(export_demo(args.output_dir), indent=2))
    print(f"Word report: {args.output_dir / 'weekly-report.docx'}")


if __name__ == "__main__":
    main()

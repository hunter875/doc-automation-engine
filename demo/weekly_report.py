"""Export a weekly Word report from the bundled fictional daily PDFs."""

import argparse
import json
from collections import Counter
from datetime import datetime
from operator import itemgetter
from pathlib import Path

from sqlalchemy import JSON, create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Session

from app.application.aggregation_service import (
    AggregationService,
    WORD_STT_MAP,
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
DETAIL_LISTS = (
    "danh_sach_cnch",
    "danh_sach_phuong_tien_hu_hong",
    "danh_sach_cong_van_tham_muu",
    "danh_sach_cong_tac_khac",
)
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
    aggregations = scanned["aggregation_rules"] or {"rules": []}
    aggregate_methods = {
        rule["output_field"]: rule["method"] for rule in aggregations["rules"]
    }
    if any(aggregate_methods.get(field) != "SUM" for field in WORD_STT_MAP.values()):
        raise RuntimeError(
            "The Word template must sum every STT field mapped by the engine."
        )
    if any(aggregate_methods.get(field) != "CONCAT" for field in DETAIL_LISTS):
        raise RuntimeError("The Word template must include all four detail lists.")
    jobs = []
    source_references = []
    source_reports = []
    expected_statistics = Counter()
    tenant = Tenant(name="Fictional demo workspace")
    reviewer = User(email="reviewer@example.test", password_hash="offline-demo")
    template = ExtractionTemplate(
        tenant=tenant,
        name=rules.template_name,
        schema_definition=scanned["schema_definition"],
        aggregation_rules=aggregations,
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
        statistics = {
            int(row.stt): row.ket_qua
            for row in result.output.bang_thong_ke
            if row.stt.isdigit()
        }
        missing = WORD_STT_MAP.keys() - statistics.keys()
        if missing:
            raise RuntimeError(f"Missing STT rows in {path.name}: {sorted(missing)}")
        expected_statistics.update({code: statistics[code] for code in WORD_STT_MAP})
        if any(len(getattr(result.output, field)) != 1 for field in DETAIL_LISTS):
            raise RuntimeError(f"Expected one entry per detail list in {path.name}.")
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
            # Keep the sample report reproducible across database row orders.
            context["danh_sach_cnch"].sort(
                key=lambda case: datetime.strptime(
                    case["thoi_gian"], "%H:%M ngày %d/%m/%Y"
                )
            )
            context["danh_sach_phuong_tien_hu_hong"].sort(key=itemgetter("bien_so"))
            context["danh_sach_cong_van_tham_muu"].sort(key=itemgetter("so_ky_hieu"))
            context["danh_sach_cong_tac_khac"].sort()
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
                "statistics_by_stt": {
                    f"{code:02d}": context[field]
                    for code, field in WORD_STT_MAP.items()
                },
                "details": {name: context[name] for name in DETAIL_LISTS},
            }
            totals = {name: summary[name] for name in EXPECTED_TOTALS}
            if totals != EXPECTED_TOTALS:
                raise RuntimeError(f"Unexpected demo totals: {totals}")
            if summary["statistics_by_stt"] != {
                f"{code:02d}": expected_statistics[code] for code in WORD_STT_MAP
            }:
                raise RuntimeError(
                    "The Word context does not match the totals from the daily STT rows."
                )
            if any(
                len(items) != len(sample_paths) for items in summary["details"].values()
            ):
                raise RuntimeError(
                    "The Word context is missing an entry from a daily detail list."
                )

            word_report = render_word_template(word_template, context)
    finally:
        database.dispose()
        for column, original_type in sqlite_columns:
            column.type = original_type

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "weekly-report.docx").write_bytes(word_report)
    (output_dir / "weekly-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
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

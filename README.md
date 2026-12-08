# Document Automation Engine

Turn daily Vietnamese fire safety and rescue reports into a reviewed weekly Word report. The engine extracts text and tables from PDFs, gives reviewers a chance to correct the results, and combines approved records into a `.docx` using a Word template.

[Run the demo](#run-the-demo) · [PCCC YAML](app/domain/templates/pccc.yaml) · [Full stack](#run-the-full-stack) · [Hướng dẫn sử dụng](docs/huongdansudung.md)

## PDF-to-Word demo

The demo loads [the PCCC YAML rules](app/domain/templates/pccc.yaml) to identify the report header, daily narrative, and statistics table in two fictional PDFs. It validates each extraction before aggregation.

The three-page Word template covers all 50 indicators in the [engine's STT mapping](app/application/aggregation_service.py), from incident response and public outreach to inspections, response plans, and training. It also includes four detail tables from the [extraction schema](app/engines/extraction/schemas.py) for rescue cases, vehicle condition, advisory documents, and other work.

[![Page 1 of the generated weekly PCCC report showing source references, incident totals, and outreach indicators](demo/example/weekly-report.png)](demo/example/weekly-report.docx?raw=true)

<details>
<summary>View the inspection, training, and case detail pages</summary>

![Page 2 with inspections, enforcement, response plans, and training totals](demo/example/weekly-report-page-2.png)

![Page 3 with rescue cases, vehicles, advisory documents, and other work](demo/example/weekly-report-page-3.png)

</details>

**Inputs** [18 May PDF](demo/samples/daily-2026-05-18.pdf) · [21 May PDF](demo/samples/daily-2026-05-21.pdf) · [Editable Word template](demo/samples/weekly-template.docx?raw=true)\
**Output** [Download the Word report](demo/example/weekly-report.docx?raw=true) · [View the JSON summary](demo/example/weekly-summary.json)

## Run the demo

Use Python 3.10 or newer. The demo calls the same PDF extraction, aggregation, and Word rendering code as the app. It pre-approves the sample records and runs the aggregation in an in-memory SQLite database. Docker, API keys, and Ollama are unnecessary for this path.

```bash
git clone https://github.com/hunter875/doc-automation-engine.git
cd doc-automation-engine
```

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m demo.weekly_report
```

**macOS or Linux**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m demo.weekly_report
```

Open `demo-output/weekly-report.docx` to see the report. The same directory contains `weekly-summary.json` with source references, totals by STT, and the extracted detail records.

## Workflow

```mermaid
flowchart TD
    PDF[Daily reports in PDF] --> Extract[Extract and validate fields]
    Extract --> Review[Review and approve]
    Extract -.-> Enrich[Optional rescue incident enrichment]
    Enrich -.-> Review
    Review --> Aggregate[Combine approved reports]
    Aggregate --> Word[Export the weekly Word report]
```

1. **Extract.** A Celery worker uses `pdfplumber` and [PCCC extraction rules](app/domain/templates/pccc.yaml) to parse the PDF and validate the result. Use text-based PDFs in the supported report layout.
2. **Enrich.** A separate worker can use Ollama to structure search-and-rescue incident details. When enrichment is skipped or fails, the deterministic extraction remains available for review.
3. **Review.** An operator verifies, edits, and approves the extracted record. Reviewed values take precedence over automated suggestions.
4. **Aggregate and export.** The engine applies template rules to approved records and fills a Word template. Each aggregated report records which data source contributed to the result.

## Run the full stack

Install Docker with the Compose plugin. Clone the repository and start the stack.

```bash
git clone https://github.com/hunter875/doc-automation-engine.git
cd doc-automation-engine
cp .env.example .env
docker compose up -d --build
docker compose ps
```

In PowerShell, use `Copy-Item .env.example .env` for the copy step.

| Service | Local address |
| --- | --- |
| Next.js workspace | [localhost:3000](http://localhost:3000) |
| FastAPI / Swagger | [localhost:8000/docs](http://localhost:8000/docs) |
| API readiness | [localhost:8000/health/ready](http://localhost:8000/health/ready) |
| MinIO console | [localhost:9001](http://localhost:9001) |

The readiness response should show `checks.database` as `connected`. The Compose stack runs extraction, enrichment, and shared Celery workers alongside PostgreSQL, Redis, and MinIO.

### Process your first report

1. Open the workspace, register with **Đăng ký**, and sign in. Create and select an organization using **Tạo tổ chức mới** in the sidebar.
2. In **Mẫu**, scan a compatible `.docx` template and save an extraction template.
3. In **Hồ sơ**, upload a supported daily PDF. Open **Duyệt** when the job is ready, check the extracted fields, and approve the record.
4. Repeat for the dates you want to include. In **Báo cáo**, select the approved records, create the report, and export it as Word.

Ollama runs on the host when you use incident enrichment. The Compose stack connects to `host.docker.internal:11434` and uses the model configured in `OLLAMA_MODEL`.

## Architecture

| Layer | Implementation |
| --- | --- |
| Workspace and API | Next.js frontend and FastAPI endpoints with tenant-scoped access |
| Background jobs | Celery and Redis, with separate queues for extraction and enrichment |
| Extraction and reporting | `pdfplumber` and YAML rules for extraction, pandas for aggregation, and `docxtpl` for Word export |
| Storage | PostgreSQL for job state and structured data, MinIO for source PDFs and Word templates |

For unattended intake, a scheduled worker scans the MinIO inbox and routes matching PDFs to an extraction template. See the [operations guide](docs/OPERATIONS.md) for inbox layout, queues, and recovery.

## API workflow

Tenant-scoped routes take an `Authorization: Bearer <token>` header and `X-Tenant-ID`. See the [API reference](docs/API_REFERENCE.md) for request bodies and examples.

| Step | Endpoint |
| --- | --- |
| Upload a PDF and queue extraction | `POST /api/v1/extraction/jobs` |
| Check job status | `GET /api/v1/extraction/jobs/{job_id}` |
| Approve or submit corrections | `POST /api/v1/extraction/review/{job_id}/approve` |
| Build a report from approved jobs | `POST /api/v1/extraction/aggregate` |
| Export with the saved Word template | `GET /api/v1/extraction/aggregate/{report_id}/export-word-auto` |

## Tests and documentation

Run the Python test suite in the API container.

```bash
docker compose exec api python -m pytest
```

- [System overview](docs/SYSTEM_OVERVIEW.md) explains the service boundaries.
- [Data contract](docs/DATA_CONTRACT.md) describes the stored payloads and data precedence.
- [Extraction engine spec](docs/engine2_technical_spec.md) covers job states and enrichment.
- [Operations guide](docs/OPERATIONS.md) covers worker management and troubleshooting.

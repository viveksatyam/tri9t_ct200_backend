# Tri9T CT-200 Versioned QA Backend

A FastAPI backend that ingests a technical PDF into a browsable hierarchy, preserves document versions, creates version-pinned selections, generates structured QA test-case ideas, and reports when earlier generations have become stale after a manual changes.

## Important input note

The assignment references `ct200_manual_v1.pdf` and `ct200_manual_v2.pdf`, but those source manuals were not available while this repository was built. The repository therefore includes two small **demo** CT-200 PDFs so the complete flow can run immediately. Before submitting the internship assignment, place the official files in `data/`, ingest them, inspect the extraction report/tree, and update the PDF-specific observations in `docs/APPROACH.md`.

## Implemented requirements

- Hybrid PDF extraction with OCR fallback
- Heading, hierarchy, paragraph/list, table-row, caption, and parent/child preservation
- Repeated header/footer filtering and explicit extraction warnings
- Stable logical nodes across document versions
- Content hashes and lightweight diffs
- Browse, search, node-change, and extraction-report APIs
- Version-pinned named selections with immutable text/hash snapshots
- OpenAI-compatible LLM provider plus deterministic mock provider
- Pydantic structured-output validation, retries, JSON recovery, and failure records
- Idempotent generation policy for the same exact selection/input/model
- Immutable JSON generation store linked to exact source snapshots
- Retrieval-time staleness checks by selection or source node
- Explicit parser irregularity tests and an end-to-end versioning/staleness test
- Postman collection and runnable demo script

## Project structure

```text
app/
  api/routes.py                 API endpoints
  core/config.py                Environment configuration
  core/database.py              SQLAlchemy engine/session setup
  models.py                     Relational data model
  schemas.py                    Request/response and LLM schemas
  services/parser.py            PDF text + OCR extraction and tree reconstruction
  services/versioning.py        Logical-node matching and version persistence
  services/selections.py        Version-pinned selections
  services/llm.py               Prompting, provider calls, validation, retries
  services/generation_store.py  Immutable JSON output store and indexes
  services/staleness.py         Latest-version impact checks and diffs
data/                            Demo PDFs; replace/add official assignment PDFs
docs/APPROACH.md                Design, validation process, limits, decision log
postman/                         End-to-end Postman collection
scripts/                         Demo, inspection, and validation utilities
tests/                           Parser, schema, and end-to-end tests
```

## Setup

Python 3.11 or newer is required.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[test,ocr]"
cp .env.example .env
```

OCR requires the Tesseract executable in addition to the Python packages:

```bash
# macOS
brew install tesseract

# Ubuntu/Debian
sudo apt-get install tesseract-ocr
```

The parser first uses positioned PDF text because font and bounding-box information improves hierarchy recovery. It falls back to Tesseract OCR when a page has too little extractable text. If OCR is needed but unavailable, the ingestion report exposes that failure rather than silently dropping the page.

## Run

```bash
uvicorn app.main:app --reload
```

Open Swagger UI at `http://127.0.0.1:8000/docs`.

## Environment variables

| Variable | Purpose | Default |
|---|---|---|
| `DATABASE_URL` | SQLAlchemy URL | `sqlite:///./ct200.db` |
| `GENERATED_STORE_DIR` | JSON generation store | `./generated_output` |
| `LLM_PROVIDER` | `mock` or any non-mock value for OpenAI-compatible mode | `mock` |
| `LLM_BASE_URL` | Provider API base URL | Groq OpenAI-compatible URL |
| `LLM_API_KEY` | Provider API key | empty |
| `LLM_MODEL` | Provider model | `llama-3.3-70b-versatile` |
| `LLM_MAX_RETRIES` | Extra structured-output retries | `2` |
| `OCR_ENABLED` | Enable OCR fallback | `true` |
| `OCR_MIN_TEXT_CHARS` | Page text threshold before OCR | `80` |

For Groq, set:

```env
LLM_PROVIDER=groq
LLM_BASE_URL=https://api.groq.com/openai/v1
LLM_API_KEY=your_key
LLM_MODEL=llama-3.3-70b-versatile
```

The default `mock` provider exists for deterministic local tests and demonstrations. A real submission should demonstrate at least one call with a real provider.

## Test

```bash
pytest -q
```

The end-to-end test proves this sequence:

1. Ingest v1.
2. Find a pressure-safety node.
3. Create a version-pinned selection.
4. Generate test cases.
5. Submit the same selection and receive the same generation by policy.
6. Ingest v2.
7. Confirm the old selection still resolves to the v1 snapshot.
8. Retrieve the earlier generation and see it marked stale with a `300` to `280` diff.

## Run the complete demo without starting a server

```bash
python scripts/demo_flow.py
```

This creates a temporary database/store and prints IDs, matching counts, generated test cases, and the post-v2 staleness result.

## Official v1 to v2 ingestion flow

Place the supplied manuals in `data/` and run the API. Then:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/documents/ingest \
  -F 'document_name=CardioTrack CT-200 Manual' \
  -F 'version_label=v1' \
  -F 'file=@data/ct200_manual_v1.pdf;type=application/pdf'
```

Record the returned document ID. Browse/search v1, create a selection, and generate test cases. Then ingest v2 as the same document name:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/documents/ingest \
  -F 'document_name=CardioTrack CT-200 Manual' \
  -F 'version_label=v2' \
  -F 'file=@data/ct200_manual_v2.pdf;type=application/pdf'
```

Retrieve the original generation:

```bash
curl http://127.0.0.1:8000/api/v1/generations/GENERATION_ID
```

The response includes `stale` plus one status per source: `unchanged`, `changed`, or `missing`, with hashes and a lightweight diff.

## Main endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/api/v1/documents/ingest` | Ingest a PDF version |
| `GET` | `/api/v1/documents/{id}/versions` | List versions |
| `GET` | `/api/v1/documents/{id}/sections?version=latest` | Top-level tree nodes |
| `GET` | `/api/v1/nodes/{node_id}` | Node, text, hash, and children |
| `GET` | `/api/v1/documents/{id}/search?q=pressure` | Search heading/body |
| `GET` | `/api/v1/nodes/{node_id}/changes?compare_to=v2` | Cross-version change and diff |
| `POST` | `/api/v1/selections` | Create pinned selection |
| `POST` | `/api/v1/selections/{id}/generate` | Generate 3-5 validated test cases |
| `GET` | `/api/v1/selections/{id}/generations` | Retrieve by selection |
| `GET` | `/api/v1/nodes/{id}/generations` | Retrieve by source/logical node |
| `GET` | `/api/v1/generations/{id}` | Retrieve with current staleness |
| `GET` | `/api/v1/documents/{id}/extraction-report` | Warnings and extraction diagnostics |

## Generation duplicate policy

A fingerprint covers the selection ID, exact source node/version/hash snapshots, provider, model, and prompt version. Repeating the same request returns the prior successful generation. Set `force_regenerate=true` to create a new record. This avoids accidental cost and duplicate output while preserving an explicit way to request variation.

## Push the included Git history

This folder is initialized as a Git repository with incremental commits. After reviewing and replacing the demo manuals:

```bash
git remote add origin YOUR_GITHUB_REPOSITORY_URL
git push -u origin main
```

Do not squash the history before submission if the evaluator expects incremental development evidence.

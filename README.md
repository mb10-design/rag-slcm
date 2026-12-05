# RAG-SLCM backend

**Live app** · [Open NotesEra](https://rag-slcm.onrender.com/)

A single-user FastAPI backend for local PDF ingestion, retrieval, question answering, practice quizzes, and question papers. Interactive API schemas are at `/docs` (OpenAPI JSON at `/openapi.json`). FastAPI serves the NotesEra web interface. The app has no authentication.

## Install and run

Requires Python 3.10+ (tested with 3.12). From the repository root:

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
test -e .env || cp .env.example .env
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

The sample configuration supports text-based PDF uploads with the base dependencies. If your existing `.env` enables `sentence-transformers` and you only installed `requirements.txt`, set `EMBEDDING_PROVIDER=hash` and restart the server. For local mock generation, set `LLM_PROVIDER=mock`.

Run `python -m pytest -q` from the same activated environment. Keep the server bound to loopback for local use. Data is stored in `DATA_DIR` (default `./data`) and is ignored by Git. Original PDFs are not retained; extracted text, embeddings, metadata, generated quizzes and attempts are persisted in SQLite.

## Configuration

`.env.example` lists all settings. The default `EMBEDDING_PROVIDER=hash` uses deterministic local word hashing (512 dimensions), requires no model download, and is useful for development but does not provide semantic understanding. For semantic embeddings install `pip install sentence-transformers`, then set `EMBEDDING_PROVIDER=sentence-transformers` and optionally `EMBEDDING_MODEL`. The default model `sentence-transformers/all-MiniLM-L6-v2` is downloaded on first use and requires network access, disk space and PyTorch; CPU is supported. Model downloads may be several hundred MB including dependencies. When changing embedding provider or model, delete and re-upload existing documents; the API rejects mismatched indexes. Chunk size and overlap are measured in characters. The retrieval score threshold is heuristic and needs tuning against your own material.

The default `LLM_PROVIDER=mock` is deterministic and produces placeholder exercises, not reliable teaching content. For real generation set `LLM_PROVIDER=openai`, `LLM_API_KEY`, `LLM_MODEL` and optionally `LLM_BASE_URL` to an OpenAI-compatible API root (default `https://api.openai.com/v1`). The provider must support chat completions and JSON object response format. Requests have a 90-second timeout. Usage may incur charges depending on provider and model. No real key is needed for tests. Do not commit `.env`.

## API

All requests and responses are JSON except the multipart upload. Errors have the form `{"error":{"code":"...","message":"...","details":null}}`. Upload processes files synchronously and returns an individual `ready` or `error` result for each; a 201 response does not mean every file succeeded. Only text PDFs are supported; blank pages are flagged as potentially requiring OCR. Files are checked by extension, PDF header, parser, size, and extractable text. Duplicates are detected by exact file SHA-256, not semantic content.

- `POST /documents`: multipart field `files`, repeated for multiple PDFs.
- `GET /documents`, `DELETE /documents/{id}`: list and delete metadata and chunks atomically.
- `POST /ask`: question, optional document_ids, and style (`simple`, `detailed`, `exam-oriented`).
- `POST /quizzes`: topic and/or document_ids, count and difficulty. Quiz responses exclude the answer key.
- `POST /quizzes/{id}/attempts`: submit an `answers` object mapping every question ID to A, B, C or D. Returns score, explanations, and sources.
- `GET /attempts`, `GET /topics/performance`: persisted attempts and topic statistics.
- `POST /quizzes/follow-up`: topics currently flagged weak, optional document_ids, count and difficulty.
- `POST /papers`: exam specifications; returns sections and a separate AI-generated answer key.
- `GET /health`: service liveness.

Examples (replace IDs with values returned by the service):

```sh
curl -F 'files=@lecture.pdf' http://127.0.0.1:8000/documents
curl -H 'Content-Type: application/json' -d '{"question":"What is photosynthesis?","document_ids":["DOCUMENT_ID"],"style":"simple"}' http://127.0.0.1:8000/ask
curl -H 'Content-Type: application/json' -d '{"topic":"photosynthesis","document_ids":["DOCUMENT_ID"],"count":3,"difficulty":"medium"}' http://127.0.0.1:8000/quizzes
curl -H 'Content-Type: application/json' -d '{"answers":{"QUESTION_ID":"A"}}' http://127.0.0.1:8000/quizzes/QUIZ_ID/attempts
curl -H 'Content-Type: application/json' -d '{"topics":["photosynthesis"],"document_ids":["DOCUMENT_ID"],"count":3,"difficulty":"easy"}' http://127.0.0.1:8000/quizzes/follow-up
curl -H 'Content-Type: application/json' -d '{"exam_type":"mid-semester","document_ids":["DOCUMENT_ID"],"topics":["photosynthesis"],"duration_minutes":60,"total_marks":6,"sections":[{"title":"A","question_type":"mcq","count":2,"marks_per_question":1},{"title":"B","question_type":"short","count":1,"marks_per_question":4}],"difficulty_distribution":{"easy":2,"medium":1}}' http://127.0.0.1:8000/papers
```

Difficulty distribution values are question counts and must sum to the number of questions. Sections must sum exactly to total marks. Structured model output, question counts, types, marks, options, difficulty distribution, duplicate question text, and source IDs are validated; invalid output yields 502 rather than a partial assessment. Sources contain chunk IDs, document IDs, names, 1-based pages, excerpts and similarity scores. Source IDs are checked against retrieved passages; this does not prove a passage supports a claim. Prompting and citations cannot guarantee factual accuracy. Review generated answers and answer keys.

Topics are labels generated by the model (or the requested topic in mock mode), not an authoritative taxonomy. Weak topics are those below 60% correct across saved answers, even if sample sizes are small; this is a practice suggestion, not a definitive measure of ability. Repeated attempts affect these totals. The follow-up endpoint accepts currently weak labels; selection is joined as the generation topic.

## Retrieval evaluation

Upload representative documents, copy `eval/sample.json`, replace IDs and questions with your own expected source pages, then run `python -m eval.retrieval_eval path/to/fixture.json --top-k 5`. It reports whether at least one expected page appears in the results for each question and aggregate hit rate. This is a small diagnostic, not an accuracy claim. Choose held-out questions and tune the threshold against your corpus.

## Design and limitations

PyMuPDF extracts each page, overlapping text chunks are embedded and stored alongside metadata in SQLite; cosine similarity is computed in-process. SQLite is used as a small local vector store instead of Qdrant to avoid a second database and ensure document/chunk writes and deletes are transactional. This linear scan is unsuitable for large collections or concurrency. Processing is synchronous; failed uploads are returned immediately and are not retained as document records. Generated quiz and attempt history retains excerpts even if a document is subsequently deleted. Protect or delete the data directory accordingly. OCR, background processing, hybrid retrieval, reranking, document ownership, and cross-document coverage guarantees are not implemented. Topic-only retrieval may fail when the query does not resemble the indexed text, particularly with hash embeddings.

The server sends the question or assessment request and retrieved excerpts to the configured external LLM provider, along with source metadata; uploads and local embeddings remain local. Check the provider's policies before using sensitive material. This application has no authentication, authorization, tenant isolation, CSRF protection, or rate limiting. Before multi-user deployment, add identity, per-user document and attempt ownership, access controls throughout retrieval and deletion, data separation, transport security, audit and retention controls, and production infrastructure. A future UI can call the documented HTTP endpoints and use returned chunk IDs for citation display; configure explicit CORS origins and authentication when hosting the UI separately.

## Gemini configuration

Gemini is supported through Google's OpenAI-compatible chat completions endpoint. Set these values in your cloud environment settings (or a private local `.env`):

```text
LLM_PROVIDER=gemini
LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
LLM_MODEL=gemini-2.5-flash
LLM_API_KEY=<your Gemini API key>
EMBEDDING_PROVIDER=sentence-transformers
EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
```

Enter `LLM_API_KEY` as a secret in cloud environment settings, never in chat or source control. The cloud proxy secret is scoped to `generativelanguage.googleapis.com`. Review and publish configuration changes, then restart the service so new values are available. A Gemini key can incur charges according to your Google account and model. The Gemini endpoint receives the question or assessment instructions and retrieved passages. Gemini's OpenAI compatibility requires JSON response-format support; invalid or blocked responses are reported as provider errors. Consult Google's current Gemini API documentation for available models and quotas.

If setting these variables in a shell, real environment variables take precedence over `.env`. Changing embeddings requires re-uploading documents because old vector dimensions and semantics may differ. Install the optional embedding dependencies with `pip install -r requirements-semantic.txt`; PyTorch and a model download are required. Network access to Hugging Face and its model download hosts is needed on first use.

For a CPU-only Python 3.12 Linux installation, use `pip install torch==2.7.1+cpu --index-url https://download.pytorch.org/whl/cpu` before installing `requirements-semantic.txt`.

## Student interface

The student frontend is served by FastAPI at the root URL. Activate the virtual environment and run `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`, then open `http://127.0.0.1:8000/` on the same computer. It shares the backend origin; no API key is sent to frontend code. The interface shows a mock-mode banner when the backend uses the mock provider. Selecting no documents means all uploaded documents. Chat history and an in-progress paper or quiz live in the browser only until the page is refreshed; submitted quiz attempts persist in the backend. Printing uses the browser print dialog and leaves the answer key hidden. For shared deployments add proper authentication and access controls before exposing the server.

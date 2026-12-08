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

Run `python -m pytest -q` from the same activated environment. Keep the server bound to loopback for local use. Data is stored in `DATA_DIR` (default `./data`) and is ignored by Git. Original PDFs, extracted text, embeddings, metadata, generated quizzes and attempts are persisted in SQLite.

## Configuration

`.env.example` lists all settings. The default `EMBEDDING_PROVIDER=hash` uses deterministic local word hashing (512 dimensions), requires no model download, and is useful for development but does not provide semantic understanding. For semantic embeddings install `pip install sentence-transformers`, then set `EMBEDDING_PROVIDER=sentence-transformers` and optionally `EMBEDDING_MODEL`. The default model `sentence-transformers/all-MiniLM-L6-v2` is downloaded on first use and requires network access, disk space and PyTorch; CPU is supported. Model downloads may be several hundred MB including dependencies. When changing embedding provider or model, delete and re-upload existing documents; the API rejects mismatched indexes. Chunk size and overlap are measured in characters. The retrieval score threshold is heuristic and needs tuning against your own material.

The default `LLM_PROVIDER=mock` is deterministic and produces placeholder exercises, not reliable teaching content. For real generation set `LLM_PROVIDER=openai`, `LLM_API_KEY`, `LLM_MODEL` and optionally `LLM_BASE_URL` to an OpenAI-compatible API root (default `https://api.openai.com/v1`). The provider must support chat completions and JSON object response format. The chat and assessment request timeout is controlled by `CHAT_TIMEOUT_SECONDS`. Usage may incur charges depending on provider and model. No real key is needed for tests. Do not commit `.env`.

## API

The multipart upload accepts files, and `POST /ask/stream` returns server-sent events. The other API responses are JSON. Errors have the form `{"error":{"code":"...","message":"...","details":null}}`. Upload processes files synchronously and returns an individual `ready` or `error` result for each; a 201 response does not mean every file succeeded. The base configuration supports text PDFs. Gemini native PDF mode can also accept image-only scans. Uploads flag pages without extractable text. Files are checked by extension, PDF header, parser, size, and extractable text. Duplicates are detected by exact file SHA-256, not semantic content.

- `POST /documents`: multipart field `files`, repeated for multiple PDFs.
- `GET /documents`, `DELETE /documents/{id}`: list and delete metadata and chunks atomically.
- `POST /ask` returns a complete JSON answer. Inputs include `question`, optional `history`, `document_ids`, `style` (`simple`, `detailed`, `exam-oriented`), and `full_document` (default `false`).
- `POST /ask/stream` accepts the same input. It sends `delta` events with `{"text":"..."}` as Gemini generates, then a `done` event with the complete answer and validated source pages. Clients should use the final answer to display formatted citation labels. An `error` event reports an error after the stream has opened. Non-Gemini providers produce one delta with the completed answer.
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

PyMuPDF extracts each page, overlapping text chunks are embedded and stored alongside metadata in SQLite; cosine similarity is computed in-process. SQLite is used as a small local vector store instead of Qdrant to avoid a second database and ensure document/chunk writes and deletes are transactional. This linear scan is unsuitable for large collections or concurrency. Processing is synchronous; failed uploads are returned immediately and are not retained as document records. Generated quiz and attempt history retains excerpts even if a document is subsequently deleted. Protect or delete the data directory accordingly. Chat ranks chunks with BM25 and embeddings. The application has no separate OCR worker, background ingestion, or document ownership. Topic-only retrieval may fail when the query does not resemble the indexed text, particularly with hash embeddings.

The server sends prompts, source metadata and selected excerpts to the configured external provider. Gemini also receives selected PDF pages for visual questions and can receive original PDFs for full-document requests or broad assessments. Embeddings stay local. Check the provider's policies before using sensitive material. This application has no authentication, authorization, tenant isolation, CSRF protection, or rate limiting. Before multi-user deployment, add identity, per-user document and attempt ownership, access controls throughout retrieval and deletion, data separation, transport security, audit and retention controls, and production infrastructure. A future UI can call the documented HTTP endpoints and use returned chunk IDs for citation display; configure explicit CORS origins and authentication when hosting the UI separately.

## Gemini configuration

Gemini chat uses Google's native `streamGenerateContent` API. The synchronous chat compatibility route and quizzes use native `generateContent`. Question papers also read from `streamGenerateContent` and return JSON once the full paper passes validation. Existing `LLM_BASE_URL` values ending in `/openai/` are accepted for Render deployments. Set these values in your cloud environment settings (or a private local `.env`):

```text
LLM_PROVIDER=gemini
LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
LLM_MODEL=gemini-2.5-flash
LLM_API_KEY=<your Gemini API key>
EMBEDDING_PROVIDER=sentence-transformers
EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
```

Enter `LLM_API_KEY` as a secret in cloud environment settings, never in chat or source control. The cloud proxy secret is scoped to `generativelanguage.googleapis.com`. Review and publish configuration changes, then restart the service so new values are available. A Gemini key can incur charges according to your Google account and model. The Gemini endpoint receives the question or assessment instructions and retrieved passages. Structured assessments request a JSON response. Provider errors after the first visible token end the stream and the browser retains the partial reply. Consult Google's current Gemini API documentation for available models and quotas.

If setting these variables in a shell, real environment variables take precedence over `.env`. Changing embeddings requires re-uploading documents because old vector dimensions and semantics may differ. Install the optional embedding dependencies with `pip install -r requirements-semantic.txt`; PyTorch and a model download are required. Network access to Hugging Face and its model download hosts is needed on first use.

For a CPU-only Python 3.12 Linux installation, use `pip install torch==2.7.1+cpu --index-url https://download.pytorch.org/whl/cpu` before installing `requirements-semantic.txt`.

## Chat retrieval and latency checks

Ordinary questions use a bounded set of ranked excerpts, with recent conversation turns used as evidence for follow-ups. A page reference selects that original page directly. Gemini can receive a small PDF containing the relevant visual pages for diagrams, scanned pages, tables and equations. To request document-wide coverage, ask for the entire PDF or set `full_document: true` in the API. Full-document native attachments respect `CHAT_NATIVE_PDF_MAX_BYTES`, with extracted text used for other files. Turn off attachments with `CHAT_NATIVE_PDF=false`.

Ranked chat context respects `RETRIEVAL_TOP_K`, `RETRIEVAL_MIN_SCORE`, `CHAT_MAX_PAGES` and `CHAT_CONTEXT_CHARS`. For ordinary questions, chat caps extracted excerpts at 12,000 characters and selected native attachments at four pages. A scan without searchable text can be targeted by its page number. Quiz generation keeps its existing coverage behavior. Paper generation ranks evidence for the requested topics and samples across the selected documents. Gemini sends the paper as a stream to the server, which returns the validated paper and answer key as JSON. If a section fails validation, a repair request keeps accepted sections and regenerates the affected sections. Document and query caches are local to each worker. Each request checks the current document IDs and fingerprints, so uploads change the corpus cache key and deleted materials are excluded. The worker handling a deletion also clears its local cache.

The `chat_latency` server log records retrieval, context preparation, Gemini time to first visible token, total generation, attempts and outcome. Check streaming through the Render service with `curl -N` after deployment.

```sh
curl -N -H 'Content-Type: application/json' -d '{"question":"What is an eigenvector?"}' http://127.0.0.1:8000/ask/stream
python -m pytest -q
python -m eval.chat_benchmark --baseline 910f2e6
python -m eval.chat_benchmark --baseline 910f2e6 --text-only
```

The benchmark uploads the same 36-page fixture to each app version. It verifies that each request reaches the expected evidence page and that the returned citation matches. It measures request size and delivery timing against a simulated Gemini provider with fixed delays, so production latency and answer quality need separate measurement. Use Python 3.12 for the benchmark.

For Render, run the app with the existing Python build and start it with `uvicorn app.main:app --host 0.0.0.0 --port "$PORT"`. The same service serves the frontend, JSON API, and unbuffered SSE route. SQLite creates the additional page-metadata table during startup.

## Student interface

The student frontend is served by FastAPI at the root URL. Activate the virtual environment and run `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`, then open `http://127.0.0.1:8000/` on the same computer. It shares the backend origin; no API key is sent to frontend code. The interface shows a mock-mode banner when the backend uses the mock provider. Selecting no documents means all uploaded documents. Chat history and an in-progress paper or quiz live in the browser only until the page is refreshed; submitted quiz attempts persist in the backend. Printing uses the browser print dialog and leaves the answer key hidden. For shared deployments add proper authentication and access controls before exposing the server.

### Custom paper patterns

Paper marks accept decimals. Use Add subpart and + Subpart to build a recursive marks tree; child marks must sum to the parent. Each section repeats the same question template, so use separate sections for distinct templates. Reference paper upload accepts PNG, JPEG, WebP or PDF (8 MB maximum) with Gemini configured. Extract the pattern, review/edit the resulting settings, then generate using your selected study material or topics. Optional-choice rules are simplified to a required set; review the warning. The reference is not stored as study material.

## Hybrid deployment

Set these variables in your local `.env` or in the Render service’s **Environment** tab. Use API keys from your provider accounts and enter them directly in Render.

| Variable | Value |
| --- | --- |
| `LLM_PROVIDER` | `hybrid` |
| `GROQ_API_KEY` | Your Groq API key |
| `GROQ_MODEL` | `openai/gpt-oss-120b` |
| `GEMINI_API_KEY` | Your Gemini API key |
| `GEMINI_MODEL` | `gemini-2.5-flash` |

Use model IDs available to your accounts. If `GEMINI_API_KEY` or `GEMINI_MODEL` is absent, the app reads the corresponding `LLM_API_KEY` or `LLM_MODEL` value when set.

To update NotesEra on Render, open the existing `rag-slcm` service linked to GitHub’s `main` branch. Keep its `DATA_DIR` and `EMBEDDING_PROVIDER` settings when switching AI providers. Save the environment changes with **Save only**, then choose **Manual Deploy → Deploy latest commit**. Check that the deploy is **Live**, then reopen [NotesEra](https://rag-slcm.onrender.com/) at the same URL.

Text requests prefer Groq and fall back to Gemini on 429, transient 5xx or transport errors. Visual attachments use Gemini only. Streaming fallback occurs only before any text is emitted. Existing single-provider modes remain available. Existing document index and retrieval caches are retained; generated assessments are not cached because students expect new questions.

Hybrid mode defaults to 6 generation requests/minute per client IP and 20 globally per process. These are configurable via `APP_REQUESTS_PER_MINUTE` and `APP_GLOBAL_REQUESTS_PER_MINUTE` (0 disables that limit). These are application requests, not provider calls; retries may consume additional quota. IP limits are not authentication, can group users behind proxies, and reset on restart. Use authentication, per-user document isolation, shared rate limiting and persistent storage before a multi-user public rollout. Existing storage is shared across users. No provider quota or uptime is guaranteed.

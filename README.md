# RAG-SLCM

A single-user FastAPI app for document ingestion, retrieval, question answering, practice quizzes, question papers, and organizing course materials. The NotesEra interface is served at `/`. Interactive API schemas are at `/docs`. The app has no authentication.

## Install and run

Requires Python 3.10+ (tested with 3.12) and SQLite 3.38+ with FTS5. Install Tesseract and the appropriate language data for OCR (for example, `tesseract-ocr` and `tesseract-ocr-eng` on Debian or Ubuntu). From the repository root:

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Run `python -m pytest -q` from the same activated environment. Keep the server bound to loopback for local use. Data is stored in `DATA_DIR` (default `./data`) and is ignored by Git. Background jobs store original files temporarily in SQLite. The worker clears the payload when indexing finishes or fails. SQLite keeps extracted text, embeddings, curriculum, chat turns, papers, quizzes, and attempts.

## Configuration

`.env.example` shows the optional Gemini and semantic-embedding configuration. For offline development, leave these settings unset. The default `EMBEDDING_PROVIDER=hash` uses deterministic local word hashing (512 dimensions), requires no model download, and is useful for development but does not provide semantic understanding. For semantic embeddings install `pip install sentence-transformers`, then set `EMBEDDING_PROVIDER=sentence-transformers` and optionally `EMBEDDING_MODEL`. The default model `sentence-transformers/all-MiniLM-L6-v2` is downloaded on first use and requires network access, disk space and PyTorch; CPU is supported. Model downloads may be several hundred MB including dependencies. When changing embedding provider or model, delete and re-upload existing documents; the API rejects mismatched indexes. The chunk size bounds passage length in characters. Long sections or slides are split with overlap. `RETRIEVAL_MIN_SCORE` filters the vector candidate list. Keyword matches can still be returned below that threshold.

The default `LLM_PROVIDER=mock` is deterministic and produces placeholder exercises, not reliable teaching content. For real generation set `LLM_PROVIDER=openai`, `LLM_API_KEY`, `LLM_MODEL` and optionally `LLM_BASE_URL` to an OpenAI-compatible API root (default `https://api.openai.com/v1`). The provider must support chat completions and JSON object response format. Requests use a 90-second timeout per attempt. The app retries transient failures up to twice with backoff and honors bounded `Retry-After` values. Validated responses are cached in SQLite by provider, model, request, and source passages. Set `LLM_CACHE_TTL_SECONDS=0` to disable caching (default 86400 seconds). Live-provider usage may incur charges. No real key is needed for tests. Do not commit `.env`.

## API

Requests and responses use JSON, except for multipart uploads and empty 204 responses. Errors have the form `{"error":{"code":"...","message":"...","details":null}}`. Uploads support PDF, PPTX, and DOCX. The API validates the file type, size, and extractable text. Duplicate detection uses the file SHA-256. The server tries OCR for image-only PDF pages and supported embedded images in DOCX and PPTX. `OCR_LANGUAGE` defaults to `eng`, and `MAX_DOCUMENT_PAGES` defaults to 250 pages, slides, or Word sections.

- `POST /documents?background=true` accepts the multipart field `files`, repeated for multiple documents. HTTP 202 returns individual upload IDs or validation errors. Poll `GET /uploads/{id}` for `queued`, `processing`, `ready`, or `error`. A ready upload ID is also the document ID. `GET /uploads` lists pending jobs. Add `?include_errors=true` to include the 100 most recent failed jobs with their error messages. Calling `POST /documents` without the flag waits for indexing and returns an individual result for each file with HTTP 201.
- `GET /documents` lists indexed documents. `DELETE /documents/{id}` removes the document, chunks, and search entries.
- `POST /ask`: question, optional document_ids, and style (`simple`, `detailed`, `exam-oriented`).
- `POST /quizzes`: topic and/or document_ids, count and difficulty. Quiz responses exclude the answer key.
- `POST /quizzes/{id}/attempts`: submit an `answers` object mapping every question ID to A, B, C or D. Returns score, explanations, and sources.
- `GET /attempts`, `GET /topics/performance`: persisted attempts and topic statistics.
- `POST /quizzes/follow-up`: topics currently flagged weak, optional document_ids, count and difficulty.
- `GET /chat/history` lists saved question and answer turns. `DELETE /chat/history/{id}` deletes a turn.
- `POST /papers` generates and saves a paper with a separate AI-generated answer key. `GET /papers` lists saved paper summaries. `GET /papers/{id}` includes the paper and answer key, and `DELETE /papers/{id}` deletes the paper. Chat history and paper lists support `limit` and `offset`.
- `/courses`, `/subjects`, and `/units` support list, create, get, rename, and delete. Create a course with `{"name":"Science"}`, a subject with `{"name":"Physics","parent_id":"COURSE_ID"}`, or a unit with `{"name":"Waves","parent_id":"SUBJECT_ID"}`. List child items using `?parent_id=...`. Use `PATCH /units/{id}` with `{"name":"Wave motion"}` to rename a unit. Remove children or reassign documents before deleting an item.
- Pass `curriculum_id` as a query parameter to upload to or list materials in a course, subject, or unit. Use `PUT /documents/{id}/curriculum` with `{"curriculum_id":"UNIT_ID"}` to assign existing material or `{"curriculum_id":null}` to clear it. Questions, quizzes, follow-up quizzes, and papers accept `curriculum_id` in the JSON body. Scopes include descendants and intersect with any selected document IDs.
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

Difficulty distribution values are question counts and must sum to the number of questions. Sections must sum exactly to total marks. Structured model output, question counts, types, marks, options, difficulty distribution, duplicate question text, and source IDs are validated; invalid output yields 502 rather than a partial assessment. Sources contain chunk IDs, document IDs, names, excerpts, and relevance scores. The 1-based `page` field identifies a PDF page, PPTX slide, or DOCX heading section. Source IDs are checked against retrieved passages; this does not prove a passage supports a claim. Prompting and citations cannot guarantee factual accuracy. Review generated answers and answer keys.

Topics are labels generated by the model (or the requested topic in mock mode), not an authoritative taxonomy. Weak topics are those below 60% correct across saved answers, even if sample sizes are small; this is a practice suggestion, not a definitive measure of ability. Repeated attempts affect these totals. The follow-up endpoint accepts currently weak labels; selection is joined as the generation topic.

## Retrieval evaluation

Upload representative documents, copy `eval/sample.json`, replace IDs and questions with your own expected source pages, then run `python -m eval.retrieval_eval path/to/fixture.json --top-k 5`. It reports whether at least one expected page appears in the results for each question and aggregate hit rate. This is a small diagnostic, not an accuracy claim. Choose held-out questions and tune the threshold against your corpus.

## Design and limitations

PyMuPDF extracts PDF text and identifies headings by typography. Word heading styles and slide boundaries determine sections in Office documents. The keyword index uses SQLite FTS5 and BM25. Retrieval combines keyword and embedding ranks, then reranks candidates by vector similarity, query term coverage, and exact phrase matches. Existing databases are indexed on startup. Index updates and document changes are transactional, while vector search still scans the selected chunks.

An in-process worker claims upload jobs from SQLite and records completion or a per-file error. Queued jobs survive restarts. Jobs interrupted by a crash become eligible for retry when the claim expires. OCR and vector scanning fit a small local collection. Image formats and OCR accuracy depend on the installed language data and source quality. Chat history, saved papers, and quiz attempts can retain cited excerpts after the source document is deleted.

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

## NotesEra interface

Activate the virtual environment and run `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`, then open `http://127.0.0.1:8000/` in your browser.

- Create courses, subjects, and units under **Courses**. The **Study scope** selector remembers your choice in this browser and applies it to uploads, chat, quizzes, and papers.
- Drag files into **My documents** or use the file picker. Search by filename, filter by curriculum, type, or status, and use **Move or assign** to organize ready documents.
- Open citations in chat to read the source excerpt. If you leave all document checkboxes clear, NotesEra uses all ready documents within the active study scope.

The interface restores recent chat turns and generated papers after refresh. Submitted quiz attempts persist, and the browser holds the current unfinished quiz. Paper printing hides the answer key.

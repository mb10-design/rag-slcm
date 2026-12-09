# NotesEra

NotesEra turns PDF study material into a workspace for chat, quizzes, and exam practice. [Open the live app](https://rag-slcm.onrender.com/).

## Features

| Feature | What you can do |
| --- | --- |
| PDF library | Upload several PDFs, choose which ones to study from, and remove files you no longer need. |
| Chat with your notes | Ask follow-up questions in simple, detailed, or exam-oriented style. Answers stream as they are written and can cite the file and original page number. |
| Study specific pages | Ask about a page, diagram, table, or scan. You can also request a summary of the entire PDF. |
| Practice quizzes | Pick a topic, difficulty, and question count. Submit your answers to see your score, explanations, and source references. |
| Targeted revision | Review past attempts and generate follow-up quizzes on topics where you scored below 60%. |
| Custom question papers | Set the duration, difficulty mix, section marks, question types, and subparts. Print the paper and review the answer key separately. |
| Reference paper templates | With Gemini configured, upload a sample exam as a PDF or image. Review and edit the extracted structure before generating a new paper from your notes. |

## What makes NotesEra different

- **One set of notes supports the whole study session.** Ask for an explanation, use a quiz to find gaps, then practice those topics or generate an exam-style paper from the same material.
- **Retrieval changes with the question.** Chat combines keyword ranking with embedding similarity to find relevant text. For visual questions, it can send selected PDF pages to Gemini so the model can see content that text extraction may miss. Citations point back to the original pages.
- **A sample exam becomes an editable template.** The app extracts the structure of a reference paper. You can adjust the format and generate fresh questions using your selected study material.
- **Chat can recover during temporary provider outages.** Hybrid mode can switch between eligible models before an answer starts. If it still can’t finish, Retry keeps your question, selected notes, and explanation style.

**Built with** FastAPI, SQLite, PyMuPDF, and plain JavaScript. Groq and Gemini provide live generation in hybrid mode.

## Run it locally

Install Python 3.10 or newer. Open a terminal in the project folder, where `requirements.txt` is located.

### Windows PowerShell

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### macOS or Linux

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
test -f .env || cp .env.example .env
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000/). On later runs, use the last command to start the server. Press **Ctrl+C** to stop it.

## Enable AI answers

The sample settings start in mock mode, which shows sample responses without API keys. For live answers from Groq and Gemini, edit your local `.env` and restart the server.

```dotenv
LLM_PROVIDER=hybrid
GROQ_API_KEY=<your Groq key>
GROQ_MODEL=openai/gpt-oss-120b
GEMINI_API_KEY=<your Gemini key>
GEMINI_MODEL=gemini-2.5-flash
```

Keep `.env` private. The default embedding setting (`hash`) works without a model download. For sentence-transformer embeddings, install `requirements-semantic.txt`, set `EMBEDDING_PROVIDER=sentence-transformers`, and re-upload your documents.

## How chat handles interruptions

- Text questions usually start with Groq and can switch to Gemini if Groq is temporarily unavailable.
- Questions that include PDF pages go to Gemini. The backup model is Gemini 2.5 Flash-Lite by default. You can change it with `GEMINI_FALLBACK_MODEL`. If both Gemini models stay unavailable and the attached pages have extractable text, chat can try Groq with that text.
- If chat still can’t finish, it shows a short message and a **Retry** button. Partial answers stay visible until you retry. Retry uses your original question and settings and replaces the failed reply in place.
- When Render wakes from idle, the browser waits for the server to respond and retries the request once.

In hybrid mode, the app defaults to 20 generation requests per minute per client IP and 60 per minute per server process. Change these with `APP_REQUESTS_PER_MINUTE` and `APP_GLOBAL_REQUESTS_PER_MINUTE`. Groq and Gemini have their own limits.

## Deploy on Render

Use the existing Render service linked to GitHub’s `main` branch. Set the provider values above in the service’s **Environment** tab. Install with `pip install -r requirements.txt` and start with `uvicorn app.main:app --host 0.0.0.0 --port "$PORT"`. If auto-deploy is off, choose **Manual Deploy → Deploy latest commit**. The app and API share the same URL.

## Data and tests

Uploads and quiz attempts are stored in SQLite under `./data` by default. Live AI providers receive the prompts and selected excerpts needed to answer. Gemini can also receive PDF pages. The app has no sign-in, and uploads are shared on a deployment, so use material you’re comfortable sharing there.

Run `python -m pytest -q` with the project’s virtual environment active. The tests use mock provider responses and need no API keys. Interactive API documentation is available at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs).

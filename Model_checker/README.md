# PaperCheck AI

PaperCheck AI is a small, self-hosted examiner assistant for schools. Upload a question-paper PDF and any number of student answer-sheet PDFs. It extracts questions, derives a private marking rubric **without an answer key**, scores answers question-by-question, and creates a PDF marksheet for every roll number.

It is deliberately conservative: AI scores are presented as *provisional* and every mark can be reviewed or edited before finalisation. This matters especially for handwriting, formulas, and diagrams.

## Designed for 4 GB RAM

The default scorer is `qwen2.5:0.5b` in Ollama (roughly 400 MB depending on quantisation). OCR is done by Tesseract outside Ollama, so the LLM only sees compact extracted text. Do not run a vision model together with the scorer on a 4 GB system.

| Need | Default | Why |
| --- | --- | --- |
| Text scoring / rubric | `qwen2.5:0.5b` | fits 4 GB RAM in CPU-only mode |
| PDF and handwriting transcription | Tesseract | CPU-only, no model RAM resident |
| Formula / diagram evidence | OCR + image heuristics | lightweight, flagged for review |

Handwriting OCR is inherently imperfect. For high-stakes marking, use clear scans (300 DPI), review low-confidence results, and keep a teacher in the loop. The app does **not** claim to grade handwriting or diagrams reliably without review.

## Quick start (Windows)

### First run after `git clone` / `git pull`

`.env`, `.venv`, and `data/` are intentionally excluded from Git because they
contain machine-specific settings, installed packages, and student files. Each
team member must do this once in the project folder:

```powershell
Copy-Item .env.example .env
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Then install and verify the two local dependencies before starting the app:

```powershell
tesseract --version
ollama pull qwen2.5:0.5b
ollama list
```

`tesseract --version` must print a version. If it does not, install Tesseract
or set `TESSERACT_CMD` in the newly created `.env` file. Do not copy another
person's `data/` folder to test the app; create a fresh exam after pulling.

1. Install [Ollama](https://ollama.com/) and Tesseract OCR. Ensure `tesseract` is available on `PATH`.

   On Windows, the simplest installation is `winget install --id UB-Mannheim.TesseractOCR --exact`. Restart the terminal afterwards and confirm it with `tesseract --version`. If it is installed but not found, set `TESSERACT_CMD=C:/Program Files/Tesseract-OCR/tesseract.exe` in `.env`.
2. Pull the small model:

   ```powershell
   ollama pull qwen2.5:0.5b
   ```

3. Create an environment and run:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   Copy-Item .env.example .env
   uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```

4. Open `http://localhost:8000` to use the HTML/CSS/JavaScript interface. The API documentation remains available at `http://localhost:8000/docs`.

SessionalHub automatically starts the standard Windows Ollama installation when its FastAPI server starts. If it reports that the configured model is missing, run `ollama pull qwen2.5:0.5b` once. For a memory error, close other large applications and restart SessionalHub; this project is configured for CPU-only inference.

The browser interface guides you in this order:

   1. `POST /exams` — upload the question paper and total marks.
   2. `POST /exams/{exam_id}/sheets` — upload one or more student PDFs.
   3. `POST /exams/{exam_id}/grade` — run extraction, rubric design, scoring and PDF generation.
   4. `GET /exams/{exam_id}/results` — inspect results; download a PDF with `GET /results/{result_id}/marksheet`.

To use it on your school LAN, replace `localhost` with the machine's local IP and set `ALLOWED_ORIGINS` in `.env`. Put it behind HTTPS/login before exposing it on the public internet.

## How marking works without an answer key

1. The question paper is OCRed and parsed into numbered questions.
2. The local Ollama model drafts a marking rubric from each question: expected concepts, keywords, formula requirements, diagram requirements, and maximum marks.
3. Each student response is OCRed and sectioned using the written question numbers. Page image evidence is preserved.
4. The model returns a strictly structured score across semantic understanding, keywords, formulas, and diagrams. A deterministic guard caps the total at that question's maximum.
5. Low OCR confidence, diagrams, formulas, missing question numbers, and low model confidence become review flags rather than silent decisions.

This rubric is an inferred teaching aid, not a ground-truth answer key. Teachers can review/edit it through the API before grading by calling `PATCH /exams/{exam_id}/rubric`.

### 20-mark section papers

For the supported 20-mark Operating System paper, Section A contains five compulsory 1-mark questions (`1(a)`–`1(e)`). Section B contains five 3-mark groups (`2`–`6`), each with `A/B` alternatives: the student answers one option only. PaperCheck extracts both choices, but awards a maximum of 3 marks for each group, so the total remains 20.

For reliable matching, students should write a clear heading before every answer, preferably `Answer-1(a)`, `Answer-2(a)`, and so on. If fewer than 60% of headings can be read, PaperCheck stops and shows an error instead of creating an incomplete zero-mark marksheet.

### BCS401 Operating System paper

The supplied BCS401 20-mark paper is recognised directly. The parser also recognises a scanned copy when its course code is unreadable but several distinctive Operating System questions are readable. It contains five compulsory 1-mark questions in Section A and five 3-mark A/B-choice groups in Section B. A student can label an answer as `Answer-2(a)`, `Q2A`, or `2(a)`; one choice per Section B group is included in the marksheet.

## Project layout

```
app/
  main.py        FastAPI endpoints
  pipeline.py    extraction, rubric creation, grading orchestration
  ocr.py         PDF rendering, OCR and question/answer sectioning
  ollama.py      local structured prompts to Ollama
  reporting.py   question-wise PDF marksheets
data/            created at runtime; keep private (student data)
```

## Privacy and responsible use

Files and results stay on the host under `data/`; no cloud API is used. Add authentication, encrypted disk/backups, retention rules, and teacher approval before production use. Do not use the automatic score as the sole basis for consequential student decisions.

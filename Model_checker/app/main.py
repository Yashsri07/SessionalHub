"""Local API for PaperCheck AI. For production add login, HTTPS and a worker queue."""
import shutil
from pathlib import Path
from uuid import uuid4
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from .config import settings
from .models import RubricItem, StudentResult
from .pipeline import grade_sheet, prepare_exam
from .ollama import OllamaError, ensure_ollama_running
from .store import exam_dir, read_json, write_json

app = FastAPI(title="SessionalHub", version="0.1.0", description="Local, teacher-reviewed AI-assisted assessment using Ollama.")
app.add_middleware(CORSMiddleware, 
                   allow_origins=[
        "http://127.0.0.1:8000",
        "http://localhost:8000"
    ], allow_credentials=False, allow_methods=["*"], allow_headers=["*"])
# app.mount("/ui", StaticFiles(directory="app/static", html=True), name="ui")


@app.on_event("startup")
def start_local_ollama() -> None:
    # Best-effort: requests still show a clear error if Ollama is not installed.
    ensure_ollama_running()


# @app.get("/", include_in_schema=False)
# def home():
#     return FileResponse("app/static/index.html")


def _save_upload(upload: UploadFile, destination: Path) -> None:
    if not upload.filename or Path(upload.filename).suffix.lower() != ".pdf":
        raise HTTPException(400, "Only PDF files are accepted.")
    with destination.open("wb") as target:
        shutil.copyfileobj(upload.file, target)
    if destination.stat().st_size > settings.max_upload_mb * 1024 * 1024:
        destination.unlink(missing_ok=True)
        raise HTTPException(413, f"File exceeds {settings.max_upload_mb} MB limit.")


@app.get("/health")
def health():
    return {"status": "ok", "model": settings.ollama_model, "privacy": "local files and local Ollama only"}


@app.post("/exams", status_code=201)
def create_exam(question_paper: UploadFile = File(...), total_marks: float = Form(..., gt=0), title: str = Form("Untitled exam")):
    exam_id = uuid4().hex
    base = exam_dir(exam_id)
    _save_upload(question_paper, base / "question-paper.pdf")
    write_json(base / "exam.json", {"id": exam_id, "title": title, "total_marks": total_marks})
    return {"exam_id": exam_id, "next": f"POST /exams/{exam_id}/sheets"}


@app.post("/exams/{exam_id}/sheets", status_code=201)
def upload_sheets(exam_id: str, sheets: list[UploadFile] = File(...)):
    base = exam_dir(exam_id)
    if not (base / "exam.json").exists():
        raise HTTPException(404, "Exam not found.")
    sheets_dir = base / "sheets"; sheets_dir.mkdir(exist_ok=True)
    saved = []
    for sheet in sheets:
        path = sheets_dir / f"{uuid4().hex}.pdf"
        _save_upload(sheet, path)
        saved.append(path.name)
    return {"uploaded": saved, "count": len(saved)}


@app.post("/exams/{exam_id}/prepare")
def prepare(exam_id: str):
    try:
        return prepare_exam(exam_id)
    except FileNotFoundError:
        raise HTTPException(404, "Exam not found.")
    except OllamaError as exc:
        raise HTTPException(503, str(exc))
    except Exception as exc:
        raise HTTPException(422, str(exc))


@app.patch("/exams/{exam_id}/rubric")
def update_rubric(exam_id: str, rubric: list[RubricItem]):
    base = exam_dir(exam_id); path = base / "prepared.json"
    if not path.exists(): raise HTTPException(409, "Run /prepare first.")
    prepared = read_json(path)
    valid = {q["number"] for q in prepared["questions"]}
    if {x.question_number for x in rubric} != valid: raise HTTPException(422, "Rubric must contain exactly one item per extracted question.")
    prepared["rubric"] = [x.model_dump() for x in rubric]
    write_json(path, prepared)
    return {"updated": len(rubric)}


@app.post("/exams/{exam_id}/grade")
def grade(exam_id: str):
    base = exam_dir(exam_id); sheets = list((base / "sheets").glob("*.pdf"))
    if not sheets: raise HTTPException(404, "No answer sheets uploaded.")
    try:
        return {"results": [grade_sheet(exam_id, sheet).model_dump() for sheet in sheets]}
    except OllamaError as exc:
        raise HTTPException(503, str(exc))
    except Exception as exc:
        raise HTTPException(422, str(exc))


@app.get("/exams/{exam_id}/results", response_model=list[StudentResult])
def results(exam_id: str):
    files = list((exam_dir(exam_id) / "results").glob("*.json"))
    return [read_json(file) for file in files]


@app.get("/exams/{exam_id}/results/{result_id}/marksheet")
def marksheet(exam_id: str, result_id: str):
    path = exam_dir(exam_id) / "results" / f"{result_id}.pdf"
    if not path.exists(): raise HTTPException(404, "Marksheet not found.")
    return FileResponse(path, media_type="application/pdf", filename=f"marksheet-{result_id}.pdf")

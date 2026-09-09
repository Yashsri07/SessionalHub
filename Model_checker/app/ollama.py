import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any
import httpx
from .config import settings


class OllamaError(RuntimeError):
    pass


def ensure_ollama_running() -> bool:
    """Reuse Ollama if running; otherwise launch the standard local service."""
    tags_url = f"{settings.ollama_url.rstrip('/')}/api/tags"
    try:
        if httpx.get(tags_url, timeout=1.5).is_success:
            return True
    except httpx.HTTPError:
        pass

    candidates = [settings.ollama_executable, shutil.which("ollama"),
                  str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"),
                  r"C:\Program Files\Ollama\ollama.exe"]
    executable = next((candidate for candidate in candidates if candidate and Path(candidate).is_file()), None)
    if not executable:
        return False
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.Popen([executable, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, creationflags=flags)
    except OSError:
        return False
    for _ in range(12):
        time.sleep(0.5)
        try:
            if httpx.get(tags_url, timeout=1.5).is_success:
                return True
        except httpx.HTTPError:
            continue
    return False


def _friendly_error(response: httpx.Response) -> str:
    """Turn local Ollama failures into an actionable message for the UI."""
    try:
        detail = response.json().get("error", "")
    except ValueError:
        detail = response.text
    lowered = detail.lower()
    if response.status_code == 404 and "model" in lowered:
        return f"The configured Ollama model '{settings.ollama_model}' is not installed. Run: ollama pull {settings.ollama_model}"
    if response.status_code == 500 and ("out of memory" in lowered or "failed to allocate" in lowered):
        return ("Ollama ran out of memory. Close Chrome/other apps, keep CPU-only mode enabled, "
                "and restart Ollama before trying again.")
    return f"Ollama returned {response.status_code}: {detail or response.reason_phrase}"


def _json_prompt(task: str, payload: dict[str, Any]) -> dict[str, Any]:
    prompt = f"""You are a careful school assessment assistant. {task}
Return ONLY valid JSON with no markdown. Do not invent content absent from the supplied text.
DATA:\n{json.dumps(payload, ensure_ascii=False)}"""
    try:
        response = httpx.post(
            f"{settings.ollama_url.rstrip('/')}/api/generate",
            json={"model": settings.ollama_model, "prompt": prompt, "format": "json", "stream": False,
                  "options": {"temperature": 0.1, "num_ctx": settings.ollama_context_length, "num_predict": 700, "num_gpu": settings.ollama_num_gpu}},
            timeout=180,
        )
        if response.is_error:
            raise OllamaError(_friendly_error(response))
        return json.loads(response.json()["response"])
    except httpx.ConnectError as exc:
        raise OllamaError("Ollama is not running on http://127.0.0.1:11434. Start it with: ollama serve") from exc
    except OllamaError:
        raise
    except (httpx.HTTPError, KeyError, json.JSONDecodeError) as exc:
        raise OllamaError(f"Ollama produced an invalid response: {exc}") from exc


def infer_questions(question_paper_text: str, total_marks: float) -> list[dict[str, Any]]:
    profile = ""
    if total_marks == 20:
        profile = """ This is a 20-mark paper with this required structure: Section A has exactly five compulsory 1-mark items numbered 1(a) through 1(e). Section B has five 3-mark QUESTION GROUPS numbered 2 through 6. Each Section B group has alternatives (a) and (b); extract BOTH alternatives with max_marks=3 and choice_group equal to the parent number (for example 2(a) and 2(b) both use choice_group \"2\"). Only one alternative from each group will be awarded. Return all 15 atomic items: five compulsory plus ten alternatives. Do not merge question text and do not invent marks."""
    result = _json_prompt(
        "Extract EVERY atomic, answerable question from this paper. Never merge lettered sub-questions: use IDs like `1(a)`, `1(b)`, `2(a)`. Preserve printed per-question marks." + profile + " JSON shape: {\"questions\":[{\"number\":\"1(a)\",\"text\":\"...\",\"max_marks\":number,\"choice_group\":null_or_string}]}",
        {"question_paper": question_paper_text, "total_marks": total_marks},
    )
    return result.get("questions", [])


def create_rubric(question: dict[str, Any]) -> dict[str, Any]:
    return _json_prompt(
        "Derive a concise marking rubric from this question WITHOUT making up a hidden official answer key. JSON shape: {\"expected_concepts\":[string],\"keywords\":[string],\"formula_expected\":boolean,\"diagram_expected\":boolean,\"marking_notes\":string}",
        {"question": question},
    )


def score_answer(question: dict[str, Any], rubric: dict[str, Any], answer: str, image_evidence: dict[str, Any]) -> dict[str, Any]:
    result = _json_prompt(
        "Score a student's answer against the inferred rubric. Treat uncertain OCR as uncertainty, never as a wrong answer. Give semantic, keyword, formula and diagram scores that sum to at most max_marks; use zero-max criteria when not applicable. JSON shape: {\"semantic\":{\"score\":number,\"max_score\":number,\"reason\":string},\"keywords\":{...},\"formula\":{...},\"diagram\":{...},\"feedback\":string,\"confidence\":0_to_1,\"review_flags\":[string]}",
        {"question": question, "rubric": rubric, "student_answer_ocr": answer, "image_evidence": image_evidence},
    )
    # JSON `null` is syntactically valid but is not a score object. Return a
    # safe score shell so the pipeline produces a reviewable marksheet.
    return result if isinstance(result, dict) else {
        "review_flags": ["The local model returned an incomplete score; teacher review required."],
        "feedback": "No usable model score was returned.",
        "confidence": 0,
    }

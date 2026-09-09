import json
from pathlib import Path
from typing import Any
from .config import settings


def exam_dir(exam_id: str) -> Path:
    path = settings.data_dir / "exams" / exam_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))

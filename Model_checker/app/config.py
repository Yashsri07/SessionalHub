from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    # qwen2.5:0.5b is small enough for a 4 GB RAM CPU-only machine.
    ollama_model: str = "qwen2.5:0.5b"
    ollama_url: str = "http://127.0.0.1:11434"
    # Leave blank to auto-detect `ollama` or the standard Windows install path.
    ollama_executable: str = ""
    # Keep the 1.5B model on CPU; consumer GPU/shared VRAM often cannot load it.
    ollama_num_gpu: int = 0
    ollama_context_length: int = 1024
    data_dir: Path = Path("data")
    ocr_dpi: int = 220
    # Optional Windows fallback, e.g. C:/Program Files/Tesseract-OCR/tesseract.exe
    tesseract_cmd: str = ""
    max_upload_mb: int = 30
    allowed_origins: str = "http://localhost:8000"


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)

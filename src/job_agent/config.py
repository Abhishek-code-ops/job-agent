from dataclasses import dataclass
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def load_env_file(path: Path):
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip("\"'")
        os.environ.setdefault(key.strip(), value)


load_env_file(ROOT / ".env")


@dataclass(frozen=True)
class Config:
    database_url: str = os.getenv("DATABASE_URL", f"sqlite:///{(ROOT / 'data' / 'job_agent.db').as_posix()}")
    ollama_base_url: str = os.getenv("LLM_BASE_URL", "http://127.0.0.1:11434/v1")
    ollama_model: str = os.getenv("LLM_MODEL", "qwen3:8b-q4_K_M")
    resume_path: str = os.getenv("RESUME_PATH", str(ROOT / "inputs" / "resume.pdf"))
    cold_email_daily_cap: int = int(os.getenv("COLD_EMAIL_DAILY_CAP", "20"))


config = Config()

"""Application configuration."""

from pydantic_settings import BaseSettings
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

class Settings(BaseSettings):
    # App
    APP_NAME: str = "Book Learning Studio"
    DEBUG: bool = False
    API_PREFIX: str = "/api"

    # Paths
    UPLOAD_DIR: Path = BASE_DIR / "data" / "uploads"
    CACHE_DIR: Path = BASE_DIR / "data" / "cache"
    CACHE_EXPIRATION: int = 3600

    # Database
    SQLITE_URL: str = f"sqlite:///{BASE_DIR}/data/db.sqlite"

    # Qdrant
    QDRANT_URL: str
    QDRANT_API_KEY: str

    # Embeddings
    EMBEDDING_MODEL: str = "Snowflake/snowflake-arctic-embed-l"

    # Chunking — counted in TOKENS via the embedding model's tokenizer.
    # Must stay at or below the model's max_seq_length minus 2 special tokens
    # (512 - 2 = 510 for snowflake-arctic-embed-l).
    CHUNK_SIZE: int = 500
    CHUNK_OVERLAP: int = 50

    # LLM
    LLM_PROVIDER: str = "anthropic"
    LLM_MODEL: str = "claude-sonnet-4-20250514"
    ANTHROPIC_API_KEY: str = ""
    OPENAI_API_KEY: str = ""
    OPENROUTER_API_KEY: str = ""
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"
    OLLAMA_BASE_URL: str = "http://localhost:11434"

    # Idea map: a model that thinks reads the whole book once, in the background.
    # Separate from LLM_* because lessons and Q&A need a fast model instead.
    MAP_LLM_PROVIDER: str = "openrouter"
    MAP_LLM_MODEL: str = "openai/gpt-6-luna"
    MAP_THINKING: str = "high"  # low, medium or high; empty for a model that doesn't think
    MAP_MAX_TOKENS: int = 24000  # per chapter, and thinking counts towards it

    # RAG
    RAG_TOP_K: int = 3

    # Upload
    MAX_UPLOAD_MB: int = 100

    class Config:
        env_file = BASE_DIR / "backend" / ".env"  # works from any folder
        env_file_encoding = "utf-8"

settings = Settings() # type: ignore

# Ensure directories exist
settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
settings.CACHE_DIR.mkdir(parents=True, exist_ok=True)
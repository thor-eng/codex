# ============================================================
# config.py — Central configuration for the Flask application
# ============================================================
# This module reads all settings from environment variables
# (loaded from the .env file via python-dotenv) and exposes
# them as a typed Python class.  Every other module imports
# from here instead of reading os.environ directly, keeping
# configuration in one place.
# ============================================================

import os                        # Standard library: access environment variables
from dotenv import load_dotenv   # Third-party: loads .env file into os.environ

# ----------------------------------------------------------
# Load the .env file.
# load_dotenv() looks for a file named ".env" in the current
# working directory (or any parent directory) and populates
# os.environ with the key=value pairs it finds.
# If the file is missing, it does nothing — so real
# environment variables set by the OS/CI still work fine.
# ----------------------------------------------------------
load_dotenv()


class Config:
    """
    Central configuration class.

    All settings are read once at import time from environment
    variables.  Provide defaults where possible so the app can
    run locally with minimal setup.
    """

    # ----------------------------------------------------------
    # Flask secret key — required for session signing & CSRF.
    # In production this MUST be a long random string.
    # ----------------------------------------------------------
    SECRET_KEY: str = os.environ.get("SECRET_KEY", "dev-secret-change-me")

    # ----------------------------------------------------------
    # Gemini API key — required for embeddings & LLM calls.
    # Raises a clear error at startup if missing.
    # ----------------------------------------------------------
    GEMINI_API_KEY: str = os.environ.get("GEMINI_API_KEY", "")

    # ----------------------------------------------------------
    # FLASK_ENV controls debug mode:
    #   "development" → debug=True, auto-reload on code change
    #   "production"  → debug=False, no sensitive tracebacks
    # ----------------------------------------------------------
    FLASK_ENV: str = os.environ.get("FLASK_ENV", "development")
    DEBUG: bool = FLASK_ENV == "development"

    # ----------------------------------------------------------
    # Base directory of the project (the folder containing app.py).
    # __file__ is the path to config.py itself; dirname gives the
    # containing folder.  abspath resolves any symlinks.
    # ----------------------------------------------------------
    BASE_DIR: str = os.path.abspath(os.path.dirname(__file__))

    # ----------------------------------------------------------
    # UPLOAD_FOLDER — where uploaded ZIP files are stored.
    # os.path.join builds a cross-platform absolute path.
    # ----------------------------------------------------------
    UPLOAD_FOLDER: str = os.path.join(
        BASE_DIR, os.environ.get("UPLOAD_FOLDER", "uploads")
    )

    # ----------------------------------------------------------
    # VECTOR_STORE_FOLDER — where FAISS index files are saved.
    # Each project gets its own subfolder: vector_store/<project_id>/
    # ----------------------------------------------------------
    VECTOR_STORE_FOLDER: str = os.path.join(
        BASE_DIR, os.environ.get("VECTOR_STORE_FOLDER", "vector_store")
    )

    # ----------------------------------------------------------
    # DATABASE path — SQLite file stored in the project root.
    # SQLAlchemy connection URI format: sqlite:///absolute/path
    # ----------------------------------------------------------
    DATABASE_PATH: str = os.path.join(BASE_DIR, "database.db")
    SQLALCHEMY_DATABASE_URI: str = f"sqlite:///{DATABASE_PATH}"

    # Disable SQLAlchemy's modification tracking (saves memory).
    SQLALCHEMY_TRACK_MODIFICATIONS: bool = False

    # ----------------------------------------------------------
    # RAG / LangChain chunk settings.
    # CHUNK_SIZE: maximum characters in one code chunk.
    # CHUNK_OVERLAP: characters shared between adjacent chunks
    #   so context isn't lost at chunk boundaries.
    # ----------------------------------------------------------
    CHUNK_SIZE: int = int(os.environ.get("CHUNK_SIZE", 1000))
    CHUNK_OVERLAP: int = int(os.environ.get("CHUNK_OVERLAP", 200))

    # ----------------------------------------------------------
    # TOP_K — how many FAISS chunks to retrieve per query.
    # More chunks = more context but higher token cost.
    # ----------------------------------------------------------
    TOP_K: int = int(os.environ.get("TOP_K", 5))

    # ----------------------------------------------------------
    # Allowed file extensions for code ingestion.
    # Files whose suffix is NOT in this set are skipped.
    # ----------------------------------------------------------
    SUPPORTED_EXTENSIONS: set = {
        ".py", ".js", ".java", ".html",
        ".css", ".json", ".md", ".yaml", ".yml"
    }

    # ----------------------------------------------------------
    # Folders to skip during directory traversal.
    # These typically contain generated/vendor code that isn't
    # meaningful for semantic search.
    # ----------------------------------------------------------
    IGNORED_DIRS: set = {
        "venv", ".venv", "env",
        "node_modules",
        ".git",
        "dist", "build",
        "__pycache__", ".cache",
        ".idea", ".vscode"
    }

    # ----------------------------------------------------------
    # Maximum ZIP upload size: 100 MB.
    # Flask will reject larger payloads before they reach the view.
    # ----------------------------------------------------------
    MAX_CONTENT_LENGTH: int = 100 * 1024 * 1024  # 100 MB

    # ----------------------------------------------------------
    # Gemini model identifiers.
    # "gemini-3.6-flash" is fast & cost-efficient for chat.
    # "models/gemini-embedding-001" is Google's embedding model.
    # ----------------------------------------------------------
    GEMINI_MODEL: str = os.environ.get("GEMINI_MODEL", "gemini-3.6-flash")
    EMBEDDING_MODEL: str = os.environ.get("EMBEDDING_MODEL", "models/gemini-embedding-001")

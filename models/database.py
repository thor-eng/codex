# ============================================================
# models/database.py — SQLAlchemy ORM models + DB instance
# ============================================================
# This file defines:
#   1. `db`  — the shared SQLAlchemy instance used app-wide
#   2. Three ORM models that map Python classes → SQLite tables:
#        • Project      — stores uploaded/analyzed repositories
#        • ChatSession  — groups messages into conversations
#        • Message      — individual user/assistant chat turns
#
# CODE FLOW:
#   app.py creates Flask app
#     → calls db.init_app(app)          (binds db to Flask)
#     → calls db.create_all()           (creates tables if missing)
#   routes/upload.py adds Project rows when a ZIP is processed
#   routes/chat.py adds ChatSession & Message rows during chat
# ============================================================

import json                                     # For serialising/deserialising the `sources` list
from datetime import datetime                   # For timestamp columns
from flask_sqlalchemy import SQLAlchemy         # ORM: maps Python classes to SQL tables

# ----------------------------------------------------------
# Create a single SQLAlchemy instance.
# This object is NOT yet bound to a Flask app — that happens
# in app.py via db.init_app(app).  This pattern (known as the
# "application factory pattern") lets us import `db` in models
# without needing a running Flask app.
# ----------------------------------------------------------
db = SQLAlchemy()


# ===========================================================
# Model 1: Project
# TABLE: projects
# PURPOSE: Tracks each uploaded/analyzed code repository.
# ===========================================================
class Project(db.Model):
    """
    Represents one uploaded codebase.

    When a user uploads a ZIP file:
      1. A Project row is inserted with status='processing'.
      2. The ingestion pipeline runs in the background.
      3. On success the status flips to 'ready' and the
         analysis fields (framework, db_info, etc.) are filled.
    """

    __tablename__ = "projects"   # Explicit table name (optional but clear)

    # ------ Primary Key ------
    # Integer auto-incremented by SQLite; serves as unique project ID.
    id = db.Column(db.Integer, primary_key=True)

    # ------ Project metadata ------
    name = db.Column(db.String(255), nullable=False)
    # `name` = original ZIP filename or repo folder name.

    original_filename = db.Column(db.String(255), nullable=True)
    # Stores the raw uploaded filename for display purposes.

    extracted_path = db.Column(db.String(500), nullable=True)
    # Absolute path to the extracted files on disk.
    # Used by services to read source files during indexing.

    # ------ Indexing status ------
    # Possible values: 'processing' | 'ready' | 'error'
    status = db.Column(db.String(50), default="processing", nullable=False)

    # ------ Analysis results (filled after indexing) ------
    summary = db.Column(db.Text, nullable=True)
    # A paragraph describing what the project does.

    framework = db.Column(db.String(100), nullable=True)
    # Detected framework, e.g. "Flask", "Django", "React".

    db_info = db.Column(db.String(200), nullable=True)
    # Detected databases, e.g. "SQLite, Redis".

    apis = db.Column(db.Text, nullable=True)
    # JSON-serialised list of detected API endpoints/services.

    file_count = db.Column(db.Integer, default=0)
    # Number of code files successfully indexed.

    chunk_count = db.Column(db.Integer, default=0)
    # Number of text chunks stored in FAISS.

    error_message = db.Column(db.Text, nullable=True)
    # If status='error', this holds the traceback / message.

    # ------ Timestamps ------
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    # ------ Relationships ------
    # One project → many chat sessions.
    # cascade="all, delete-orphan" means deleting a project also
    # deletes all its sessions (and their messages via Session's cascade).
    sessions = db.relationship(
        "ChatSession", back_populates="project", cascade="all, delete-orphan"
    )

    def to_dict(self) -> dict:
        """Serialise the model to a plain dict (for JSON API responses)."""
        return {
            "id": self.id,
            "name": self.name,
            "original_filename": self.original_filename,
            "status": self.status,
            "summary": self.summary,
            "framework": self.framework,
            "db_info": self.db_info,
            "apis": json.loads(self.apis) if self.apis else [],
            "file_count": self.file_count,
            "chunk_count": self.chunk_count,
            "error_message": self.error_message,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    def __repr__(self) -> str:
        # Readable representation for debugging.
        return f"<Project id={self.id} name={self.name!r} status={self.status!r}>"


# ===========================================================
# Model 2: ChatSession
# TABLE: chat_sessions
# PURPOSE: Groups related messages into a named conversation.
# ===========================================================
class ChatSession(db.Model):
    """
    A conversation session tied to one project.

    Users can have multiple sessions per project (e.g., one
    session exploring authentication, another about the DB).
    Each session stores an ordered list of messages.
    """

    __tablename__ = "chat_sessions"

    id = db.Column(db.Integer, primary_key=True)

    # Foreign key → projects.id.
    # When the parent Project is deleted, SQLAlchemy's cascade
    # deletes sessions automatically (set at the relationship level).
    project_id = db.Column(
        db.Integer, db.ForeignKey("projects.id"), nullable=False
    )

    # Short title shown in the sidebar (auto-generated from first message).
    title = db.Column(db.String(200), default="New Conversation")

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # ------ Relationships ------
    project = db.relationship("Project", back_populates="sessions")
    # One session → many messages, deleted with the session.
    messages = db.relationship(
        "Message", back_populates="session", cascade="all, delete-orphan",
        order_by="Message.created_at"   # Always return messages in chronological order
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "project_id": self.project_id,
            "title": self.title,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "message_count": len(self.messages),
        }

    def __repr__(self) -> str:
        return f"<ChatSession id={self.id} project_id={self.project_id}>"


# ===========================================================
# Model 3: Message
# TABLE: messages
# PURPOSE: One chat turn (either user question or AI answer).
# ===========================================================
class Message(db.Model):
    """
    A single message within a ChatSession.

    `role` is either:
      • 'user'      — the human's question
      • 'assistant' — Gemini's response

    `sources` is a JSON list of dicts, each with:
      { "file": "src/auth.py", "start_line": 42, "snippet": "..." }
    This lets the frontend show clickable source badges.
    """

    __tablename__ = "messages"

    id = db.Column(db.Integer, primary_key=True)

    # Foreign key → chat_sessions.id.
    session_id = db.Column(
        db.Integer, db.ForeignKey("chat_sessions.id"), nullable=False
    )

    # 'user' or 'assistant'
    role = db.Column(db.String(20), nullable=False)

    # The actual text content of the message.
    content = db.Column(db.Text, nullable=False)

    # JSON-serialised list of source file references (only for assistant messages).
    # Stored as a text string; use the `sources_list` property to deserialise.
    sources = db.Column(db.Text, nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    session = db.relationship("ChatSession", back_populates="messages")

    @property
    def sources_list(self) -> list:
        """Deserialise the JSON sources string into a Python list."""
        if self.sources:
            try:
                return json.loads(self.sources)
            except json.JSONDecodeError:
                return []
        return []

    @sources_list.setter
    def sources_list(self, value: list):
        """Serialise a Python list into the JSON sources string."""
        self.sources = json.dumps(value) if value else None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "role": self.role,
            "content": self.content,
            "sources": self.sources_list,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    def __repr__(self) -> str:
        return f"<Message id={self.id} role={self.role!r} session_id={self.session_id}>"

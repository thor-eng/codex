# ============================================================
# routes/upload.py — ZIP upload, extraction, and indexing
# ============================================================
#
# BLUEPRINT: upload_bp  (url_prefix="/upload")
#
# ROUTES DEFINED HERE:
#   POST /upload              → upload_zip()    — handle file upload
#   GET  /upload/status/<id> → upload_status() — polling endpoint
#   POST /upload/delete/<id> → delete_project()— remove project
#
# FULL UPLOAD FLOW:
#   1. User selects a ZIP in the browser and submits the form.
#   2. Browser POSTs multipart/form-data to /upload.
#   3. upload_zip() validates the file and saves it to disk.
#   4. A Project row is created in SQLite with status='processing'.
#   5. A background thread is launched (to avoid blocking HTTP).
#   6. Flask immediately responds with the project_id (HTTP 202).
#   7. The background thread:
#        a. Calls ingestion.extract_zip()
#        b. Calls ingestion.collect_files()
#        c. Calls processor.load_documents()
#        d. Calls processor.split_documents()
#        e. Calls rag.vector_store.build_index()
#        f. Calls analyzer.analyze_project()
#        g. Updates Project row: status='ready', analysis fields filled
#   8. Frontend polls /upload/status/<id> every 2 s until ready.
#   9. On ready, frontend redirects to /chat/<id>.
# ============================================================

import os
import json
import threading   # For background indexing without blocking HTTP
import logging
import traceback   # For capturing full error stack traces

from flask import Blueprint, request, jsonify, redirect, url_for, flash
from werkzeug.utils import secure_filename   # Sanitise uploaded filenames

from models.database import db, Project      # ORM + session
from services.ingestion import extract_zip, collect_files
from services.processor import load_documents, split_documents
from services.analyzer import analyze_project
from rag.vector_store import build_index
from config import Config

logger = logging.getLogger(__name__)

# ----------------------------------------------------------
# Create Blueprint with the /upload URL prefix.
# All routes here are automatically prefixed:
#   @upload_bp.route("/")         → accessible at /upload/
#   @upload_bp.route("/status/<id>") → at /upload/status/<id>
# ----------------------------------------------------------
upload_bp = Blueprint("upload", __name__, url_prefix="/upload")


# ============================================================
# ROUTE: POST /upload/
# ============================================================
@upload_bp.route("/", methods=["POST"])
def upload_zip():
    """
    Handle ZIP file upload.

    Expects multipart/form-data with field name "file".

    FLOW:
      validate file → save to disk → create DB row →
      launch background thread → return 202 JSON with project_id

    Returns (JSON):
        200: { "project_id": <int>, "message": "Processing started" }
        400: { "error": "<reason>" }
    """

    # ---- Validate that a file was actually included ----
    if "file" not in request.files:
        return jsonify({"error": "No file field in request."}), 400

    file = request.files["file"]   # werkzeug FileStorage object

    # An empty filename means the user submitted without selecting a file.
    if file.filename == "":
        return jsonify({"error": "No file selected."}), 400

    # Check the extension is .zip (case-insensitive).
    if not _allowed_file(file.filename):
        return jsonify({"error": "Only .zip files are accepted."}), 400

    # ---- Sanitise the filename ----
    # secure_filename() strips path separators and special chars.
    # e.g. "../../etc/passwd.zip" → "etc_passwd.zip"
    safe_name = secure_filename(file.filename)

    # ---- Create a Project row immediately (status=processing) ----
    # We insert the row BEFORE background processing so the frontend
    # can start polling the status endpoint right away.
    project = Project(
        name=safe_name.replace(".zip", ""),
        original_filename=safe_name,
        status="processing",
    )
    db.session.add(project)
    db.session.commit()   # Commit to get the auto-generated project.id

    # ---- Determine save path ----
    # Save ZIP to: uploads/<project_id>/original.zip
    project_upload_dir = os.path.join(Config.UPLOAD_FOLDER, str(project.id))
    os.makedirs(project_upload_dir, exist_ok=True)

    zip_save_path = os.path.join(project_upload_dir, safe_name)
    file.save(zip_save_path)   # Write the FileStorage to disk

    logger.info(
        f"ZIP saved for project {project.id}: {zip_save_path}"
    )

    # ---- Launch background processing thread ----
    # We pass project.id (an int) into the thread — NOT the SQLAlchemy
    # object — because ORM objects are NOT thread-safe and cannot be
    # used across threads.  The thread will create its own DB session.
    # We also pass the actual Flask app object (captured from current_app
    # which IS available in this request context) so the thread can push
    # its own app context for db.session access.
    from flask import current_app
    app_obj = current_app._get_current_object()
    thread = threading.Thread(
        target=_procedss_project_background,
        args=(project.id, zip_save_path, project_upload_dir, app_obj),
        daemon=True,   # Thread dies when main process exits
    )
    thread.start()

    # Return immediately with 202 Accepted.
    # The frontend will poll /upload/status/<id>.
    return jsonify({
        "project_id": project.id,
        "message":    "Upload received. Processing started.",
        "status_url": f"/upload/status/{project.id}",
    }), 202


# ============================================================
# ROUTE: GET /upload/status/<project_id>
# ============================================================
@upload_bp.route("/status/<int:project_id>")
def upload_status(project_id: int):
    """
    Polling endpoint — returns current indexing status for a project.

    The frontend calls this every 2 seconds after an upload.

    FLOW:
      GET /upload/status/7
        → fetch Project row from DB
        → return JSON with status field

    Response:
        { "status": "processing" | "ready" | "error",
          "project": { ...project dict... } }
    """

    # Fetch the project from DB; return 404 if not found.
    project = db.session.get(Project, project_id)
    if not project:
        return jsonify({"error": "Project not found."}), 404

    return jsonify({
        "status":  project.status,
        "project": project.to_dict(),
    })


# ============================================================
# ROUTE: POST /upload/delete/<project_id>
# ============================================================
@upload_bp.route("/delete/<int:project_id>", methods=["POST"])
def delete_project(project_id: int):
    """
    Delete a project and all its associated data:
      • SQLite rows (Project + ChatSessions + Messages via cascade)
      • FAISS index files on disk

    FLOW:
      POST /upload/delete/7
        → find Project row
        → delete FAISS folder
        → delete DB row (cascade deletes sessions & messages)
        → redirect to /
    """
    import shutil

    project = db.session.get(Project, project_id)
    if not project:
        flash("Project not found.", "danger")
        return redirect(url_for("main.index"))

    # ---- Delete FAISS index folder ----
    vector_dir = os.path.join(Config.VECTOR_STORE_FOLDER, str(project_id))
    if os.path.exists(vector_dir):
        shutil.rmtree(vector_dir)   # Remove directory and all contents

    # ---- Delete uploaded files folder ----
    upload_dir = os.path.join(Config.UPLOAD_FOLDER, str(project_id))
    if os.path.exists(upload_dir):
        shutil.rmtree(upload_dir)

    # ---- Delete the DB row ----
    # SQLAlchemy cascade ("all, delete-orphan" on relationships) will
    # automatically delete ChatSession and Message rows too.
    db.session.delete(project)
    db.session.commit()

    flash(f"Project '{project.name}' deleted.", "success")
    return redirect(url_for("main.index"))


# ============================================================
# BACKGROUND FUNCTION: _process_project_background
# ============================================================
def _process_project_background(project_id: int, zip_path: str, upload_dir: str, app=None):
    """
    Full indexing pipeline run in a background thread.

    This function:
      1. Extracts the ZIP.
      2. Collects code files.
      3. Loads and splits documents.
      4. Builds the FAISS index.
      5. Runs static analysis.
      6. Updates the Project row in SQLite.

    IMPORTANT: This runs in a SEPARATE THREAD.
    We must push a Flask application context manually so that
    SQLAlchemy (db.session) works correctly — it requires the
    Flask app context to know which database to connect to.
    
    Args:
        project_id : DB primary key of the Project row.
        zip_path   : Absolute path to the saved ZIP file.
        upload_dir : Directory where the ZIP was saved.
        app        : Flask application instance (optional, passed from caller).
    """

    # If no app object passed, fall back to current_app (shouldn't happen
    # since we now pass it from the request context).
    if app is None:
        from flask import current_app
        app = current_app._get_current_object()

    # Push the app context so db.session works in this thread.
    with app.app_context():
        try:
            logger.info(f"[BG] Starting processing for project {project_id}")

            # ---- Step 1: Extract ZIP ----
            extract_dir = os.path.join(upload_dir, "extracted")
            extract_zip(zip_path, extract_dir)

            # ---- Step 2: Collect eligible files ----
            file_paths = collect_files(extract_dir)

            if not file_paths:
                _mark_error(project_id, "No supported code files found in ZIP.")
                return

            # ---- Step 3: Load documents ----
            docs = load_documents(file_paths)

            if not docs:
                _mark_error(project_id, "Could not read any files from the archive.")
                return

            # ---- Step 4: Split into chunks ----
            chunks = split_documents(docs)

            # ---- Step 5: Build FAISS index ----
            build_index(chunks, project_id)

            # ---- Step 6: Static analysis ----
            analysis = analyze_project(extract_dir)

            # ---- Step 7: Update Project row to 'ready' ----
            project = db.session.get(Project, project_id)
            if project:
                project.status      = "ready"
                project.extracted_path = extract_dir
                project.file_count  = len(file_paths)
                project.chunk_count = len(chunks)
                project.summary     = analysis.get("summary", "")
                project.framework   = analysis.get("framework", "Unknown")
                project.db_info     = analysis.get("db_info", "")
                project.apis        = json.dumps(analysis.get("apis", []))
                db.session.commit()

            logger.info(
                f"[BG] Project {project_id} indexed: "
                f"{len(file_paths)} files, {len(chunks)} chunks."
            )

        except Exception as e:
            # Capture the full traceback for debugging.
            error_msg = traceback.format_exc()
            logger.error(f"[BG] Error processing project {project_id}: {error_msg}")
            _mark_error(project_id, str(e))


def _mark_error(project_id: int, message: str):
    """
    Helper to update the Project row to status='error'.
    Called when any step of background processing fails.
    """
    try:
        project = db.session.get(Project, project_id)
        if project:
            project.status = "error"
            project.error_message = message
            db.session.commit()
    except Exception as e:
        logger.error(f"Could not mark project {project_id} as error: {e}")


def _allowed_file(filename: str) -> bool:
    """
    Return True if the uploaded filename ends with .zip.
    Case-insensitive check.
    """
    return "." in filename and filename.rsplit(".", 1)[1].lower() == "zip"

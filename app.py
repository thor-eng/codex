# ============================================================
# app.py — Flask Application Factory & Entry Point
# ============================================================
#
# PURPOSE:
#   This is the main entry point for the Flask application.
#   It uses the "Application Factory" pattern:
#     • create_app() creates and configures the Flask instance.
#     • All extensions (SQLAlchemy, etc.) are initialised here.
#     • All Blueprints (routes) are registered here.
#
# WHY APPLICATION FACTORY PATTERN?
#   • Enables testing with different configs (e.g., test database).
#   • Avoids circular imports (models import db, routes import models).
#   • Allows multiple app instances in the same process (rare but useful).
#
# STARTUP FLOW:
#   python app.py
#     → create_app() called
#     → Config loaded (reads .env via config.py)
#     → Flask app created with SECRET_KEY, SQLALCHEMY_DATABASE_URI, etc.
#     → SQLAlchemy db.init_app(app) binds the ORM to this app
#     → db.create_all() creates all SQLite tables (if missing)
#     → Blueprints registered:
#         main_bp     → handles /  and /projects
#         upload_bp   → handles /upload/*
#         chat_bp     → handles /chat/*
#         analysis_bp → handles /analysis/*
#     → Uploads & vector_store directories ensured on disk
#     → app.run() starts the Flask development server
#
# ROUTING OVERVIEW:
#   /                     → main_bp.index()        (home page)
#   /projects             → main_bp.projects()      (JSON list)
#   /upload/              → upload_bp.upload_zip()  (POST: upload ZIP)
#   /upload/status/<id>   → upload_bp.upload_status (GET: poll indexing)
#   /upload/delete/<id>   → upload_bp.delete_project(POST: remove)
#   /chat/<id>            → chat_bp.chat_page()     (GET: chat UI)
#   /chat/<id>/message    → chat_bp.send_message()  (POST: RAG query)
#   /chat/<id>/history    → chat_bp.get_history()   (GET: past messages)
#   /chat/<id>/new-session→ chat_bp.new_session()   (POST: new chat)
#   /analysis/<id>        → analysis_bp.analysis_page (GET: architecture)
#   /analysis/<id>/json   → analysis_bp.analysis_json (GET: raw JSON)
#   /analysis/<id>/rerun  → analysis_bp.rerun_analysis(POST: re-analyse)
# ============================================================

import os
import logging

from flask import Flask

# ------ Import extensions ------
# db is the SQLAlchemy instance (created in models/database.py).
# Importing it here lets us call db.init_app(app) below.
from models.database import db

# ------ Import ORM models ------
# Importing the model classes registers them with SQLAlchemy's
# metadata so db.create_all() knows which tables to create.
from models.database import Project, ChatSession, Message   # noqa: F401

# ------ Import Blueprints ------
# Each blueprint encapsulates a feature area's routes.
from routes.main import main_bp
from routes.upload import upload_bp
from routes.chat import chat_bp
from routes.analysis import analysis_bp

# ------ Import Config ------
from config import Config

# ----------------------------------------------------------
# Configure logging for the whole application.
# This affects all modules that use logging.getLogger(__name__).
# ----------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,   # Log INFO and above (INFO, WARNING, ERROR, CRITICAL)
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


# ============================================================
# APPLICATION FACTORY FUNCTION
# ============================================================
def create_app() -> Flask:
    """
    Create, configure, and return the Flask application instance.

    Returns:
        Configured Flask app object.

    This function is also used by pytest (if you add tests):
        from app import create_app
        app = create_app()
        client = app.test_client()
    """

    # ---- Create the Flask instance ----
    # __name__ tells Flask the root path for finding templates/ and static/.
    # template_folder and static_folder defaults are fine here.
    app = Flask(__name__)

    # ---- Load config from our Config class ----
    # app.config.from_object() reads all UPPERCASE attributes from Config
    # and loads them into Flask's config dict.
    # e.g. Config.SECRET_KEY → app.config["SECRET_KEY"]
    app.config.from_object(Config)

    # ---- Guard: ensure Gemini API key is set ----
    if not Config.GEMINI_API_KEY:
        logger.warning(
            "WARNING: GEMINI_API_KEY is not set. "
            "AI features will fail. Add it to your .env file."
        )

    # ---- Initialise SQLAlchemy ----
    # db.init_app() binds the SQLAlchemy instance to THIS Flask app.
    # After this, db.session is request-scoped and thread-safe.
    db.init_app(app)

    # ---- Create database tables ----
    # We use app_context() so SQLAlchemy knows which app (and which
    # database file) to operate on.
    # create_all() is idempotent: it only creates tables that don't exist yet.
    with app.app_context():
        db.create_all()
        logger.info("Database tables verified / created.")

    # ---- Ensure required directories exist ----
    # These folders are used at runtime; create them if missing.
    # exist_ok=True: no error if the folder already exists.
    os.makedirs(Config.UPLOAD_FOLDER, exist_ok=True)
    os.makedirs(Config.VECTOR_STORE_FOLDER, exist_ok=True)
    logger.info(f"Upload folder: {Config.UPLOAD_FOLDER}")
    logger.info(f"Vector store:  {Config.VECTOR_STORE_FOLDER}")

    # ---- Register Blueprints ----
    # Blueprint registration wires each blueprint's routes into the
    # Flask URL map.  After this, url_for("main.index") works, etc.

    # Main blueprint — handles the home page (url_prefix="" = no prefix)
    app.register_blueprint(main_bp)

    # Upload blueprint — handles /upload/* routes
    app.register_blueprint(upload_bp)

    # Chat blueprint — handles /chat/* routes
    app.register_blueprint(chat_bp)

    # Analysis blueprint — handles /analysis/* routes
    app.register_blueprint(analysis_bp)

    logger.info("All blueprints registered.")

    # ---- Register global error handlers ----
    # These catch HTTP errors app-wide and return clean JSON responses.
    _register_error_handlers(app)

    return app   # Return the fully configured app


# ============================================================
# ERROR HANDLERS
# ============================================================
def _register_error_handlers(app: Flask):
    """Register app-wide HTTP error handlers for clean error responses."""

    @app.errorhandler(404)
    def not_found(e):
        """Return a friendly 404 page."""
        from flask import render_template
        return render_template("error.html", code=404, message="Page not found."), 404

    @app.errorhandler(413)
    def too_large(e):
        """Return a 413 when the uploaded file exceeds MAX_CONTENT_LENGTH."""
        from flask import jsonify
        return jsonify({"error": "File too large. Maximum size is 100 MB."}), 413

    @app.errorhandler(500)
    def server_error(e):
        """Return a 500 for unexpected server errors."""
        from flask import render_template
        logger.error(f"500 error: {e}")
        return render_template("error.html", code=500, message="Internal server error."), 500


# ============================================================
# ENTRY POINT
# ============================================================
# This block only runs when executing:  python app.py
# It does NOT run when imported by pytest or a WSGI server (gunicorn).
if __name__ == "__main__":
    # Create the app using the factory function.
    app = create_app()

    logger.info("Starting Flask development server...")
    # app.run() starts Flask's built-in Werkzeug development server.
    # Read HOST and PORT from environment variables (default port 5001 avoids macOS AirPlay conflict on 5000).
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", 5001))
    logger.info(f"Starting Flask server on http://{host}:{port}")
    app.run(
        debug=Config.DEBUG,
        host=host,
        port=port,
    )

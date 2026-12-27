# ============================================================
# routes/main.py — Landing page and project list routes
# ============================================================
#
# BLUEPRINT: main_bp  (url_prefix="")
#
# ROUTES DEFINED HERE:
#   GET /           → index()      — landing / upload page
#   GET /projects   → projects()   — JSON list of all projects
#
# HOW BLUEPRINTS WORK:
#   A Blueprint is a reusable collection of routes, templates,
#   and static files.  We define it here and register it in
#   app.py with:  app.register_blueprint(main_bp)
#
#   This keeps routes organised by feature area instead of
#   piling everything into one giant app.py file.
# ============================================================

from flask import Blueprint, render_template, jsonify
from models.database import db, Project   # ORM model and db session

# ----------------------------------------------------------
# Create the Blueprint.
# Arguments:
#   "main"      — internal name used by url_for("main.index")
#   __name__    — tells Flask where this module lives (for template path)
# ----------------------------------------------------------
main_bp = Blueprint("main", __name__)


# ============================================================
# ROUTE: GET /
# ============================================================
@main_bp.route("/")
def index():
    """
    Landing page — shows the upload form and list of existing projects.

    FLOW:
      Browser GET /
        → Flask matches route "/"
        → index() queries all projects from SQLite (newest first)
        → renders templates/index.html with projects list
        → Browser displays the upload form and project table

    Template receives:
        projects : list of Project ORM objects
    """

    # Query all projects ordered by creation time descending
    # (newest upload shown first in the UI).
    # db.session is the SQLAlchemy session tied to the current request.
    projects = Project.query.order_by(Project.created_at.desc()).all()

    # render_template() looks for templates/index.html relative to the
    # templates folder configured in create_app() (app.py).
    return render_template("index.html", projects=projects)


# ============================================================
# ROUTE: GET /projects
# ============================================================
@main_bp.route("/projects")
def projects():
    """
    JSON API endpoint — returns all projects as a JSON array.

    Used by the frontend to refresh the project list via AJAX
    without a full page reload.

    FLOW:
      Frontend JS calls fetch("/projects")
        → Flask matches route "/projects"
        → projects() queries all projects
        → returns JSON array

    Response format:
        [
            { "id": 1, "name": "my-app", "status": "ready", ... },
            ...
        ]
    """

    projects = Project.query.order_by(Project.created_at.desc()).all()

    # Use our model's to_dict() method to serialise each ORM object.
    # jsonify() converts the Python list to a JSON HTTP response
    # with Content-Type: application/json.
    return jsonify([p.to_dict() for p in projects])

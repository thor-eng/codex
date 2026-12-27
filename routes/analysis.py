# ============================================================
# routes/analysis.py — Project architecture analysis routes
# ============================================================
#
# BLUEPRINT: analysis_bp  (url_prefix="/analysis")
#
# ROUTES DEFINED HERE:
#   GET /analysis/<project_id>         → analysis_page() — render analysis UI
#   GET /analysis/<project_id>/json    → analysis_json() — raw JSON API
#   POST /analysis/<project_id>/rerun  → rerun_analysis()— re-analyse project
#
# PURPOSE:
#   These routes expose the static analysis results generated
#   during indexing (framework, DB, APIs, folder tree).
#   The frontend renders this as an "Architecture Overview" page.
# ============================================================

import json
import logging

from flask import Blueprint, render_template, jsonify, abort, redirect, url_for

from models.database import db, Project
from services.analyzer import analyze_project   # Re-run analysis on demand

logger = logging.getLogger(__name__)

analysis_bp = Blueprint("analysis", __name__, url_prefix="/analysis")


# ============================================================
# ROUTE: GET /analysis/<project_id>
# ============================================================
@analysis_bp.route("/<int:project_id>")
def analysis_page(project_id: int):
    """
    Render the full Architecture Analysis page for a project.

    FLOW:
      Browser GET /analysis/7
        → Fetch Project from DB
        → Deserialise stored analysis fields (JSON APIs list)
        → Render templates/analysis.html

    Template receives:
        project    : Project ORM object
        apis_list  : Python list of detected API routes
    """

    project = db.session.get(Project, project_id)
    if not project:
        abort(404)

    # Deserialise the APIs JSON string stored in the DB.
    # The `apis` column stores JSON like: '["GET /users", "POST /login"]'
    apis_list = []
    if project.apis:
        try:
            apis_list = json.loads(project.apis)
        except json.JSONDecodeError:
            apis_list = []   # Fallback to empty if somehow corrupted

    return render_template(
        "analysis.html",
        project=project,
        apis_list=apis_list,
    )


# ============================================================
# ROUTE: GET /analysis/<project_id>/json
# ============================================================
@analysis_bp.route("/<int:project_id>/json")
def analysis_json(project_id: int):
    """
    Return the project's analysis data as raw JSON.

    Used by AJAX calls from the frontend or external tools.

    Returns JSON:
        {
            "project": { ...project dict... },
            "apis":    [ "GET /users", ... ]
        }
    """

    project = db.session.get(Project, project_id)
    if not project:
        return jsonify({"error": "Project not found."}), 404

    project_data = project.to_dict()   # Includes apis as a list (to_dict handles it)

    return jsonify({
        "project": project_data,
        "apis":    project_data.get("apis", []),
    })


# ============================================================
# ROUTE: POST /analysis/<project_id>/rerun
# ============================================================
@analysis_bp.route("/<int:project_id>/rerun", methods=["POST"])
def rerun_analysis(project_id: int):
    """
    Re-run static analysis on the already-extracted project.

    Useful if analysis failed on first run or new patterns were added.
    Does NOT re-index FAISS (the code hasn't changed).

    FLOW:
      POST /analysis/7/rerun
        → Fetch project, verify it has an extracted_path
        → Call analyze_project() synchronously (fast: no embedding)
        → Update Project row with fresh analysis
        → Redirect back to /analysis/7
    """

    project = db.session.get(Project, project_id)
    if not project:
        abort(404)

    if not project.extracted_path:
        return jsonify({"error": "Project has no extracted files to analyse."}), 400

    try:
        # analyze_project() is fast (regex only, no API calls).
        analysis = analyze_project(project.extracted_path)

        # Update the stored fields.
        project.summary   = analysis.get("summary", project.summary)
        project.framework = analysis.get("framework", project.framework)
        project.db_info   = analysis.get("db_info", project.db_info)
        project.apis      = json.dumps(analysis.get("apis", []))
        db.session.commit()

        logger.info(f"Re-ran analysis for project {project_id}")

    except Exception as e:
        logger.error(f"Analysis rerun failed for project {project_id}: {e}")
        return jsonify({"error": str(e)}), 500

    # Redirect back to the analysis page to show updated results.
    return redirect(url_for("analysis.analysis_page", project_id=project_id))

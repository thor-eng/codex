# ============================================================
# routes/chat.py — Chat interface routes (RAG Q&A)
# ============================================================
#
# BLUEPRINT: chat_bp  (url_prefix="/chat")
#
# ROUTES DEFINED HERE:
#   GET  /chat/<project_id>              → chat_page()     — render chat UI
#   POST /chat/<project_id>/message      → send_message()  — send a query to RAG
#   GET  /chat/<project_id>/history      → get_history()   — load past messages
#   POST /chat/<project_id>/new-session  → new_session()   — start new conversation
#
# CHAT FLOW (per message):
#   1. User types question in chat UI.
#   2. JS calls POST /chat/<id>/message  { "query": "...", "session_id": <n> }
#   3. send_message() calls rag.chain.ask(query, project_id)
#      which retrieves chunks from FAISS and sends to Gemini.
#   4. Gemini answer + source list returned as JSON.
#   5. Both user message and assistant reply are saved to SQLite.
#   6. JS renders the answer with source badges.
# ============================================================

import logging
from flask import Blueprint, request, jsonify, render_template, abort

from models.database import db, Project, ChatSession, Message
from rag.chain import ask              # The main RAG function
from rag.vector_store import index_exists   # Check if project is indexed

logger = logging.getLogger(__name__)

# ----------------------------------------------------------
# Create Blueprint with /chat prefix.
# ----------------------------------------------------------
chat_bp = Blueprint("chat", __name__, url_prefix="/chat")


# ============================================================
# ROUTE: GET /chat/<project_id>
# ============================================================
@chat_bp.route("/<int:project_id>")
def chat_page(project_id: int):
    """
    Render the chat UI for a specific project.

    FLOW:
      Browser GET /chat/7
        → Verify project exists and is 'ready'
        → Load or create a default chat session
        → Render templates/chat.html

    Template receives:
        project  : Project ORM object
        session  : Active ChatSession ORM object
        sessions : All sessions for sidebar history list
    """

    # Fetch project; return 404 if not found.
    project = db.session.get(Project, project_id)
    if not project:
        abort(404)

    # Only allow chat if the project has been fully indexed.
    if project.status != "ready":
        return render_template(
            "chat.html",
            project=project,
            session=None,
            sessions=[],
            not_ready=True,   # Template checks this to show a warning
        )

    # ---- Get or create the most recent chat session ----
    # When user first navigates to /chat/<id>, we create a session.
    # Subsequent visits reuse the existing session.
    sessions = (
        ChatSession.query
        .filter_by(project_id=project_id)
        .order_by(ChatSession.created_at.desc())
        .all()
    )

    if not sessions:
        # First visit: create a new session automatically.
        active_session = ChatSession(project_id=project_id, title="New Conversation")
        db.session.add(active_session)
        db.session.commit()
        sessions = [active_session]
    else:
        # Use the most recent session.
        active_session = sessions[0]

    return render_template(
        "chat.html",
        project=project,
        session=active_session,
        sessions=sessions,
        not_ready=False,
    )


# ============================================================
# ROUTE: POST /chat/<project_id>/message
# ============================================================
@chat_bp.route("/<int:project_id>/message", methods=["POST"])
def send_message(project_id: int):
    """
    Receive a user question, run the RAG pipeline, return the answer.

    Expects JSON body:
        { "query": "Which file handles login?", "session_id": 3 }

    Returns JSON:
        {
            "answer":  "The login logic is in ...",
            "sources": [ { "file": "auth.py", "start_line": 42, ... }, ... ],
            "message_id": 17
        }

    FLOW:
      Parse request JSON
        → Validate project & session exist
        → Save user Message to DB
        → Call rag.chain.ask(query, project_id)  ← FAISS + Gemini
        → Save assistant Message to DB
        → Return JSON response
    """

    # ---- Parse request body ----
    data = request.get_json(silent=True)   # silent=True: no exception on bad JSON
    if not data:
        return jsonify({"error": "Request body must be JSON."}), 400

    query = data.get("query", "").strip()
    session_id = data.get("session_id")

    if not query:
        return jsonify({"error": "Query cannot be empty."}), 400

    # ---- Validate project ----
    project = db.session.get(Project, project_id)
    if not project or project.status != "ready":
        return jsonify({"error": "Project not found or not ready."}), 404

    # ---- Validate FAISS index exists ----
    if not index_exists(project_id):
        return jsonify({"error": "Project index not found. Please re-upload."}), 404

    # ---- Resolve session ----
    if session_id:
        session = db.session.get(ChatSession, session_id)
        if not session or session.project_id != project_id:
            return jsonify({"error": "Invalid session."}), 400
    else:
        # No session_id provided: create a fresh one.
        session = ChatSession(project_id=project_id, title=query[:50])
        db.session.add(session)
        db.session.commit()

    # ---- Auto-title the session from the first message ----
    # If this is the first message, set the session title to a
    # truncated version of the question.
    if not session.messages:
        session.title = query[:60] + ("…" if len(query) > 60 else "")
        db.session.commit()

    # ---- Save user message to DB ----
    user_msg = Message(
        session_id=session.id,
        role="user",
        content=query,
    )
    db.session.add(user_msg)
    db.session.commit()

    # ---- Run RAG pipeline ----
    try:
        # ask() calls FAISS search then Gemini — may take 2–10 seconds.
        result = ask(query, project_id)
        answer_text = result["answer"]
        sources = result["sources"]

    except FileNotFoundError as e:
        # FAISS index missing.
        logger.error(f"Index not found for project {project_id}: {e}")
        return jsonify({"error": str(e)}), 404

    except Exception as e:
        # Gemini API error, rate limit, etc.
        logger.error(f"RAG error for project {project_id}: {e}")
        return jsonify({"error": f"AI error: {str(e)}"}), 500

    # ---- Save assistant message to DB ----
    assistant_msg = Message(
        session_id=session.id,
        role="assistant",
        content=answer_text,
    )
    assistant_msg.sources_list = sources   # Uses our property setter (serialises to JSON)
    db.session.add(assistant_msg)
    db.session.commit()

    # ---- Return the response ----
    return jsonify({
        "answer":     answer_text,
        "sources":    sources,
        "message_id": assistant_msg.id,
        "session_id": session.id,
    })


# ============================================================
# ROUTE: GET /chat/<project_id>/history
# ============================================================
@chat_bp.route("/<int:project_id>/history")
def get_history(project_id: int):
    """
    Return all messages for the active (or specified) session.

    Query params:
        session_id (optional) : ID of the session to load.
                                Defaults to the most recent session.

    Returns JSON:
        {
            "session": { ...session dict... },
            "messages": [ { ...message dict... }, ... ]
        }

    FLOW:
      GET /chat/7/history?session_id=3
        → Fetch session from DB
        → Return messages in chronological order
    """

    session_id = request.args.get("session_id", type=int)

    if session_id:
        session = db.session.get(ChatSession, session_id)
        if not session or session.project_id != project_id:
            return jsonify({"error": "Session not found."}), 404
    else:
        # Return the most recent session's messages.
        session = (
            ChatSession.query
            .filter_by(project_id=project_id)
            .order_by(ChatSession.created_at.desc())
            .first()
        )
        if not session:
            return jsonify({"session": None, "messages": []})

    # Messages are already ordered by created_at (see model definition).
    messages = [m.to_dict() for m in session.messages]

    return jsonify({
        "session":  session.to_dict(),
        "messages": messages,
    })


# ============================================================
# ROUTE: POST /chat/<project_id>/new-session
# ============================================================
@chat_bp.route("/<int:project_id>/new-session", methods=["POST"])
def new_session(project_id: int):
    """
    Create a new blank chat session for the project.

    Called when user clicks "New Conversation" in the sidebar.

    Returns JSON:
        { "session_id": <new id> }
    """

    project = db.session.get(Project, project_id)
    if not project:
        return jsonify({"error": "Project not found."}), 404

    session = ChatSession(project_id=project_id, title="New Conversation")
    db.session.add(session)
    db.session.commit()

    return jsonify({
        "session_id": session.id,
        "title":      session.title,
    })

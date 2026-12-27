# ============================================================
# rag/chain.py — LangChain QA chain + Gemini LLM integration
# ============================================================
#
# PURPOSE:
#   Orchestrates the full RAG (Retrieval-Augmented Generation)
#   question-answering pipeline:
#     1. Receive user question.
#     2. Retrieve relevant code chunks from FAISS.
#     3. Build a prompt with retrieved context.
#     4. Call Gemini LLM to generate the answer.
#     5. Return answer text + source document metadata.
#
# CODE FLOW (called from routes/chat.py):
#   user_query → ask(query, project_id)
#     → rag/vector_store.search()   → relevant chunks
#     → _build_prompt(chunks, query) → full prompt string
#     → Gemini LLM                  → answer text
#     → _extract_sources(chunks)    → source file list
#     → returns { "answer": ..., "sources": [...] }
#
# WHY NOT RetrievalQA chain?
#   We use a manual pipeline (not LangChain's RetrievalQA) so we
#   can return source metadata alongside the answer, which lets
#   the UI show "Referenced: src/auth.py:42" badges.
# ============================================================

import logging

# ChatGoogleGenerativeAI: LangChain wrapper around Gemini chat models.
# It exposes an .invoke(messages) interface compatible with LangChain's
# prompt/chain ecosystem.
from langchain_google_genai import ChatGoogleGenerativeAI

# HumanMessage / SystemMessage: LangChain message types for chat models.
# SystemMessage sets the assistant's persona/instructions.
# HumanMessage carries the user's actual question (with injected context).
from langchain.schema import HumanMessage, SystemMessage

# Our FAISS search function (returns top-k chunks for a query).
from rag.vector_store import search

from config import Config   # API key, model name, TOP_K

logger = logging.getLogger(__name__)

# ----------------------------------------------------------
# System-level instruction to Gemini.
# This shapes Gemini's behaviour for the entire conversation:
# stay grounded in the retrieved code, cite file paths, be
# concise, and admit when something isn't in the codebase.
# ----------------------------------------------------------
SYSTEM_PROMPT = """You are an expert AI Codebase Assistant.
You help developers understand software projects by answering questions
about their source code.

INSTRUCTIONS:
- Answer based ONLY on the code context provided below.
- Always cite the exact file path and approximate line number when referencing code.
- Format code snippets using markdown code blocks with the appropriate language tag.
- Be concise but complete — explain the "why", not just the "what".
- If the answer is not found in the provided context, say so clearly.
- When explaining a flow (e.g., request → DB), walk through it step by step.
- Never hallucinate code or file names that are not in the context.
"""


# ============================================================
# MAIN FUNCTION: ask
# ============================================================
def ask(query: str, project_id: int) -> dict:
    """
    Full RAG pipeline: retrieve → prompt → generate → return.

    Args:
        query      : The user's natural-language question.
        project_id : Which project's FAISS index to search.

    Returns:
        {
            "answer"  : str   — Gemini's markdown-formatted answer,
            "sources" : list  — list of source dicts for UI badges:
                [
                    {
                        "file":       "src/auth.py",
                        "start_line": 42,
                        "snippet":    "def login(...):",
                        "score":      0.23,   # lower = more relevant
                    },
                    ...
                ]
        }

    Raises:
        FileNotFoundError : If no index exists for the project.
        Exception         : Propagates Gemini API errors.
    """

    # ---- Step 1: Retrieve relevant chunks ----
    # search() returns list of (Document, float_score) pairs.
    # Lower score = closer vector = more relevant.
    results = search(query, project_id, k=Config.TOP_K)

    if not results:
        return {
            "answer": (
                "I could not find any relevant code for your question. "
                "Make sure the project was indexed successfully."
            ),
            "sources": [],
        }

    # Unzip into parallel lists for easier handling.
    # docs  : list[Document] — the chunk objects with page_content + metadata
    # scores: list[float]    — the corresponding L2 distances
    docs, scores = zip(*results)

    # ---- Step 2: Build the context block ----
    # We concatenate all retrieved chunks into a single context string,
    # each prefixed with its file path and line number so Gemini knows
    # where to cite.
    context_block = _build_context(docs, scores)

    # ---- Step 3: Compose the full prompt ----
    # We construct a HumanMessage that contains both the context and
    # the user's question.  The SystemMessage sets Gemini's persona.
    user_prompt = _build_user_prompt(context_block, query)

    # ---- Step 4: Call Gemini ----
    llm = _get_llm()   # Lazily create the LLM object

    logger.info(
        f"Sending query to Gemini (project={project_id}): {query[:80]!r}"
    )

    # .invoke() sends the message list to Gemini and returns an
    # AIMessage object.  .content holds the text response.
    response = llm.invoke([
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=user_prompt),
    ])

    answer_text: str = response.content   # Extract the text from AIMessage

    # ---- Step 5: Extract source metadata for UI badges ----
    sources = _extract_sources(docs, scores)

    logger.info(
        f"Gemini answered with {len(answer_text)} chars, "
        f"{len(sources)} sources cited."
    )

    return {
        "answer":  answer_text,
        "sources": sources,
    }


# ============================================================
# PRIVATE HELPER: _get_llm
# ============================================================
def _get_llm() -> ChatGoogleGenerativeAI:
    """
    Instantiate and return the Gemini chat LLM.

    We create a new instance per call to avoid stale state.
    In a high-traffic app you'd cache this, but for a single-user
    dev tool it's fine.

    Config options:
        temperature=0.2  → low randomness; factual, deterministic answers.
        max_output_tokens → allows long code explanations.
    """
    return ChatGoogleGenerativeAI(
        google_api_key=Config.GEMINI_API_KEY,
        model=Config.GEMINI_MODEL,
        temperature=0.2,         # Low: we want factual, grounded answers
        max_output_tokens=4096,  # Allow detailed explanations + code blocks
    )


# ============================================================
# PRIVATE HELPER: _build_context
# ============================================================
def _build_context(docs, scores) -> str:
    """
    Format retrieved chunks into a numbered context block
    that Gemini can reference.

    Each section looks like:
        --- [1] src/auth.py (lines ~42-82, relevance: 0.23) ---
        def login(username, password):
            ...
        ---
    """
    sections: list[str] = []

    for i, (doc, score) in enumerate(zip(docs, scores), start=1):
        meta = doc.metadata

        # Pull file info from metadata (set by processor.py).
        file_path = meta.get("file_path", "unknown")
        start_line = meta.get("start_line", "?")
        language = meta.get("language", "text")

        # Build a short relative-path display (strip the upload dir prefix).
        display_path = _make_display_path(file_path)

        header = (
            f"--- [{i}] {display_path} "
            f"(lines ~{start_line}, relevance: {score:.3f}) ---"
        )

        # Wrap code in a fenced code block for readability in the prompt.
        body = f"```{language}\n{doc.page_content}\n```"

        sections.append(f"{header}\n{body}")

    return "\n\n".join(sections)


# ============================================================
# PRIVATE HELPER: _build_user_prompt
# ============================================================
def _build_user_prompt(context: str, question: str) -> str:
    """
    Assemble the final HumanMessage content sent to Gemini.

    Separates CONTEXT (retrieved code) from QUESTION so Gemini
    clearly knows which is which.
    """
    return (
        f"=== CODEBASE CONTEXT ===\n\n"
        f"{context}\n\n"
        f"=== USER QUESTION ===\n\n"
        f"{question}\n\n"
        f"=== YOUR ANSWER (cite file paths and line numbers) ==="
    )


# ============================================================
# PRIVATE HELPER: _extract_sources
# ============================================================
def _extract_sources(docs, scores) -> list[dict]:
    """
    Convert retrieved Documents into a list of source dicts
    that the frontend uses to render "Referenced file" badges.

    Each dict contains:
        file       : Display-friendly relative file path.
        start_line : Approximate line number in the original file.
        snippet    : First 120 chars of the chunk (preview).
        score      : Relevance score (lower = better).
    """
    sources: list[dict] = []

    for doc, score in zip(docs, scores):
        meta = doc.metadata
        file_path = meta.get("file_path", "unknown")

        sources.append({
            "file":       _make_display_path(file_path),
            "start_line": meta.get("start_line", 0),
            "snippet":    doc.page_content[:120].strip(),  # short preview
            "score":      round(float(score), 4),
        })

    return sources


# ============================================================
# PRIVATE HELPER: _make_display_path
# ============================================================
def _make_display_path(absolute_path: str) -> str:
    """
    Strip the UPLOAD_FOLDER prefix from an absolute path so the UI
    shows "src/auth.py" instead of "/home/user/uploads/7/src/auth.py".
    """
    upload_folder = Config.UPLOAD_FOLDER
    # Check if the path starts with the upload folder prefix.
    if absolute_path.startswith(upload_folder):
        # Remove the prefix and any leading path separator.
        relative = absolute_path[len(upload_folder):].lstrip("/\\")
        # The remaining path starts with "<project_id>/filename",
        # so strip the project-id segment too.
        parts = relative.split("/", 2)
        return "/".join(parts[1:]) if len(parts) > 1 else relative
    return absolute_path

# ============================================================
# rag/vector_store.py — FAISS index build, save, load & search
# ============================================================
#
# PURPOSE:
#   Manages the FAISS (Facebook AI Similarity Search) vector
#   index for each project.  FAISS stores dense vector embeddings
#   of code chunks and answers nearest-neighbour queries in
#   milliseconds even for large codebases.
#
# CODE FLOW — INDEXING (upload time):
#   1. routes/upload.py calls build_index(chunks, project_id)
#   2. build_index() calls get_embeddings() to get the model.
#   3. FAISS.from_documents(chunks, embeddings) embeds all chunks
#      and builds an in-memory index.
#   4. index.save_local(path) writes the index to disk so it
#      survives server restarts.
#
# CODE FLOW — RETRIEVAL (chat time):
#   1. routes/chat.py calls search(query, project_id, k)
#   2. search() calls load_index(project_id) to get the FAISS object.
#   3. similarity_search(query, k) embeds the query with the SAME
#      model and finds the k nearest chunk vectors.
#   4. Returns list of (Document, score) pairs to the caller.
#
# PERSISTENCE FORMAT:
#   vector_store/<project_id>/
#       index.faiss   — the binary FAISS index
#       index.pkl     — Python pickle of Document metadata
# ============================================================

import os
import logging

from langchain_community.vectorstores import FAISS   # FAISS LangChain wrapper
from langchain.schema import Document                 # Type hint

from rag.embeddings import get_embeddings   # Our embedding model factory
from config import Config                  # VECTOR_STORE_FOLDER path

logger = logging.getLogger(__name__)


# ============================================================
# FUNCTION: build_index
# ============================================================
def build_index(chunks: list[Document], project_id: int) -> FAISS:
    """
    Embed all chunks and persist a new FAISS index for the project.

    This is called ONCE per project upload (and again if re-indexed).
    It replaces any existing index for the same project_id.

    Args:
        chunks     : List of LangChain Document chunks (from processor.py).
        project_id : Integer DB primary key — used as the folder name.

    Returns:
        The in-memory FAISS object (can be used immediately for search).

    Raises:
        ValueError  : If chunks is empty.
        Exception   : Propagates API errors from the embedding model.
    """

    if not chunks:
        raise ValueError("Cannot build FAISS index: chunks list is empty.")

    # ---- Determine storage path ----
    # Each project gets its own subfolder so indexes don't collide.
    store_path = _get_store_path(project_id)
    os.makedirs(store_path, exist_ok=True)   # Create folder if needed

    logger.info(
        f"Building FAISS index for project {project_id}: "
        f"{len(chunks)} chunks → {store_path}"
    )

    # ---- Get the embedding model ----
    embeddings = get_embeddings()

    # ---- Build the index ----
    # FAISS.from_documents():
    #   • Calls embeddings.embed_documents([c.page_content for c in chunks])
    #     to get a 2-D NumPy array of shape (n_chunks, embedding_dim).
    #   • Builds an IndexFlatL2 FAISS index (exact L2 distance search).
    #   • Stores the Document objects alongside vectors so we can
    #     retrieve the original text + metadata for each hit.
    vector_store = FAISS.from_documents(chunks, embeddings)

    # ---- Persist to disk ----
    # save_local() writes two files:
    #   index.faiss — the raw FAISS binary index
    #   index.pkl   — the Document objects (page_content + metadata)
    vector_store.save_local(store_path)

    logger.info(f"FAISS index saved to: {store_path}")
    return vector_store


# ============================================================
# FUNCTION: load_index
# ============================================================
def load_index(project_id: int) -> FAISS:
    """
    Load an existing FAISS index from disk for the given project.

    Args:
        project_id : DB primary key identifying the project.

    Returns:
        The loaded FAISS object, ready for similarity_search().

    Raises:
        FileNotFoundError : If no index exists for this project.
    """

    store_path = _get_store_path(project_id)

    # Check that the index files actually exist before trying to load.
    faiss_file = os.path.join(store_path, "index.faiss")
    if not os.path.exists(faiss_file):
        raise FileNotFoundError(
            f"No FAISS index found for project {project_id}. "
            f"Expected at: {faiss_file}"
        )

    logger.debug(f"Loading FAISS index for project {project_id} from {store_path}")

    # ---- Get the same embedding model used during indexing ----
    # FAISS.load_local() needs the embedding model to:
    #   a) Embed incoming queries at search time.
    #   b) Verify the vector dimensions match the stored index.
    embeddings = get_embeddings()

    # allow_dangerous_deserialization=True is required by newer LangChain
    # versions when loading pickle files.  We trust our own server-side files.
    vector_store = FAISS.load_local(
        store_path,
        embeddings,
        allow_dangerous_deserialization=True,
    )

    return vector_store


# ============================================================
# FUNCTION: search
# ============================================================
def search(query: str, project_id: int, k: int = None) -> list[tuple[Document, float]]:
    """
    Search the project's FAISS index for the most relevant chunks.

    Embeds the query with the same model used during indexing,
    then returns the top-k nearest chunks (by cosine/L2 distance).

    Args:
        query      : The user's natural-language question.
        project_id : Which project's index to search.
        k          : Number of results to return (default: Config.TOP_K).

    Returns:
        List of (Document, relevance_score) tuples, sorted by relevance.
        Lower score = more relevant (L2 distance metric).
    """

    if k is None:
        k = Config.TOP_K   # Use the globally configured default

    # Load the index from disk (fast: FAISS uses memory-mapped files).
    vector_store = load_index(project_id)

    # similarity_search_with_score():
    #   • Embeds `query` to a vector.
    #   • Searches the FAISS index for the k nearest vectors.
    #   • Returns list of (Document, float_score) pairs.
    results = vector_store.similarity_search_with_score(query, k=k)

    logger.debug(
        f"FAISS search for project {project_id}: "
        f"query={query[:50]!r} → {len(results)} results"
    )
    return results


# ============================================================
# FUNCTION: index_exists
# ============================================================
def index_exists(project_id: int) -> bool:
    """
    Return True if a FAISS index exists on disk for project_id.
    Used by routes to decide whether a project is ready for chat.
    """
    store_path = _get_store_path(project_id)
    return os.path.exists(os.path.join(store_path, "index.faiss"))


# ============================================================
# PRIVATE HELPER: _get_store_path
# ============================================================
def _get_store_path(project_id: int) -> str:
    """
    Return the absolute path to the FAISS index folder for a project.

    Convention: vector_store/<project_id>/
    """
    return os.path.join(Config.VECTOR_STORE_FOLDER, str(project_id))

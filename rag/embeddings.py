# ============================================================
# rag/embeddings.py — Embedding model wrapper
# ============================================================
#
# PURPOSE:
#   Provides a single function that returns a configured
#   LangChain embedding object backed by Google's
#   text-embedding-004 model via the Gemini API.
#
# WHY A WRAPPER?
#   Centralising the embedding model here means that if we ever
#   swap providers (e.g., OpenAI embeddings), we only change
#   ONE file instead of touching vector_store.py and chain.py.
#
# CODE FLOW:
#   rag/vector_store.py  calls get_embeddings() to embed chunks.
#   rag/chain.py         calls get_embeddings() to embed queries
#                        at search time (FAISS needs the same model).
# ============================================================

import logging

# GoogleGenerativeAIEmbeddings:
#   LangChain wrapper around the Google Generative AI embedding API.
#   Under the hood it calls:
#     genai.embed_content(model=..., content=..., task_type=...)
#   and returns a list of float vectors.
from langchain_google_genai import GoogleGenerativeAIEmbeddings

from config import Config   # Reads GEMINI_API_KEY and EMBEDDING_MODEL

logger = logging.getLogger(__name__)


def get_embeddings() -> GoogleGenerativeAIEmbeddings:
    """
    Build and return a LangChain embedding model object.

    The returned object exposes two key methods used by FAISS:
      • embed_documents(texts)  → list of vectors (for indexing)
      • embed_query(text)       → single vector (for search)

    Returns:
        A configured GoogleGenerativeAIEmbeddings instance.

    Raises:
        ValueError : If GEMINI_API_KEY is not set.
    """

    # Guard: fail early with a clear error if the API key is missing.
    if not Config.GEMINI_API_KEY:
        raise ValueError(
            "GEMINI_API_KEY is not set. "
            "Add it to your .env file and restart the app."
        )

    logger.debug(f"Initialising embedding model: {Config.EMBEDDING_MODEL}")

    # Instantiate the embedding model.
    # `google_api_key` authenticates our requests to the Gemini API.
    # `model` selects the specific embedding model to use.
    # `task_type` = "retrieval_document" optimises vectors for
    # asymmetric retrieval (documents indexed, queries searched).
    embeddings = GoogleGenerativeAIEmbeddings(
        google_api_key=Config.GEMINI_API_KEY,
        model=Config.EMBEDDING_MODEL,
        task_type="retrieval_document",
    )

    return embeddings

# ============================================================
# services/processor.py — File reading & text chunking
# ============================================================
#
# PURPOSE:
#   Reads source code files from disk, wraps them in LangChain
#   Document objects (which carry text + metadata), and splits
#   them into overlapping chunks suitable for embedding.
#
# CODE FLOW (called from routes/upload.py after ingestion):
#   1. ingestion.collect_files() returns a list of file paths.
#   2. processor.load_documents(file_paths) reads each file
#      and returns a list of LangChain Document objects.
#   3. processor.split_documents(docs) splits each Document
#      into smaller chunks and returns the expanded list.
#   4. The chunk list is passed to rag/vector_store.py which
#      embeds and stores them in FAISS.
#
# WHY CHUNKS?
#   Embedding models have a token limit (typically 2048 tokens).
#   Large files must be split.  Overlapping chunks ensure that
#   a concept split across a boundary appears in at least one
#   complete chunk.
# ============================================================

import os           # For reading file paths
import logging      # Runtime logging

# LangChain Document: a container holding `page_content` (text)
# and `metadata` (a dict with arbitrary key/value pairs).
from langchain.schema import Document

# RecursiveCharacterTextSplitter: splits text first on "\n\n",
# then "\n", then " ", then "" — trying each separator in order
# until chunks are small enough.  This preserves logical blocks
# (functions, classes) better than a naive character split.
from langchain.text_splitter import RecursiveCharacterTextSplitter

from config import Config   # Chunk size & overlap settings

logger = logging.getLogger(__name__)

# ----------------------------------------------------------
# Map file extensions → programming language names.
# LangChain's RecursiveCharacterTextSplitter can use
# language-aware separators (e.g., split Python on "def ", "class ").
# Extensions not in this map use the default generic separators.
# ----------------------------------------------------------
LANGUAGE_MAP: dict[str, str] = {
    ".py":   "python",
    ".js":   "js",
    ".java": "java",
    ".html": "html",
    ".css":  "css",      # generic fallback for CSS
    ".json": "json",     # generic fallback for JSON
    ".md":   "markdown",
    ".yaml": "yaml",     # generic fallback
    ".yml":  "yaml",
}


# ============================================================
# FUNCTION: load_documents
# ============================================================
def load_documents(file_paths: list[str]) -> list[Document]:
    """
    Read each file and wrap its content in a LangChain Document.

    Args:
        file_paths : List of absolute file paths (from ingestion).

    Returns:
        List of Document objects; one per successfully read file.
        Files that can't be decoded (binary/corrupt) are skipped.

    Document metadata keys:
        file_path  : Absolute path to the source file.
        filename   : Just the file name (basename).
        language   : Detected language string (e.g. "python").
        total_lines: Total number of lines in the file.
    """

    documents: list[Document] = []   # Accumulator for results

    for path in file_paths:
        try:
            # ---- Read file contents ----
            # We try UTF-8 first (covers almost all code).
            # errors="replace" substitutes the replacement character
            # (U+FFFD) for bytes that can't be decoded, rather than
            # raising an exception.  This keeps us going on files with
            # occasional non-UTF-8 bytes (e.g., some .js or .java).
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()

            # Skip completely empty files — nothing to embed.
            if not content.strip():
                logger.debug(f"Skipping empty file: {path}")
                continue

            # ---- Determine file extension & language ----
            _, ext = os.path.splitext(path)          # e.g. (".py",)
            language = LANGUAGE_MAP.get(ext.lower(), "text")   # default: "text"

            # ---- Build metadata dict ----
            # This metadata travels with every chunk derived from this file.
            # When the retriever returns a chunk, the UI can show the source.
            metadata = {
                "file_path": path,                          # Full absolute path
                "filename":  os.path.basename(path),       # Just "app.py" etc.
                "language":  language,                     # For syntax highlighting hint
                "total_lines": content.count("\n") + 1,   # Approximate line count
            }

            # ---- Create the Document ----
            # page_content holds the raw text.
            # metadata holds contextual info for retrieval display.
            doc = Document(page_content=content, metadata=metadata)
            documents.append(doc)

        except (IOError, OSError) as e:
            # File could not be opened (permissions, broken symlink, etc.)
            logger.warning(f"Could not read file {path}: {e}")
            continue   # Skip and proceed with the next file

    logger.info(f"Loaded {len(documents)} documents from {len(file_paths)} files.")
    return documents


# ============================================================
# FUNCTION: split_documents
# ============================================================
def split_documents(documents: list[Document]) -> list[Document]:
    """
    Split each Document into smaller, overlapping text chunks.

    Uses RecursiveCharacterTextSplitter which tries to split on
    logical boundaries (double newlines, single newlines, spaces)
    before resorting to character-level splitting.

    Args:
        documents : List of full-file Documents from load_documents().

    Returns:
        Expanded list of chunk Documents.  Each chunk inherits the
        parent's metadata PLUS two new keys:
            chunk_index : 0-based position of this chunk within the file.
            start_line  : Approximate starting line number of the chunk
                          (estimated from character offset).

    Why overlapping chunks?
        If a function definition spans a boundary, the overlap ensures
        the function signature appears in at least one full chunk,
        preventing context loss at split points.
    """

    # ---- Create the splitter ----
    # chunk_size    : max characters per chunk (from Config, default 1000)
    # chunk_overlap : characters shared between adjacent chunks (default 200)
    # add_start_index : tells the splitter to record the character offset
    #                   of each chunk's start in metadata["start_index"].
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=Config.CHUNK_SIZE,
        chunk_overlap=Config.CHUNK_OVERLAP,
        add_start_index=True,   # We'll use this to estimate line numbers
    )

    all_chunks: list[Document] = []   # Final output list

    for doc in documents:

        # Split this document into chunks.
        # split_documents() handles the metadata copying automatically —
        # each chunk inherits the parent document's metadata dict.
        chunks = splitter.split_documents([doc])

        # ---- Enrich chunk metadata ----
        for i, chunk in enumerate(chunks):
            # Record which chunk within this file this is.
            chunk.metadata["chunk_index"] = i

            # Estimate starting line from the character offset.
            # start_index is the char position in the original file.
            # We count newlines before that offset to get the line number.
            start_idx = chunk.metadata.get("start_index", 0)
            preceding_text = doc.page_content[:start_idx]
            chunk.metadata["start_line"] = preceding_text.count("\n") + 1

        all_chunks.extend(chunks)

    logger.info(
        f"Split {len(documents)} documents into {len(all_chunks)} chunks "
        f"(size={Config.CHUNK_SIZE}, overlap={Config.CHUNK_OVERLAP})."
    )
    return all_chunks

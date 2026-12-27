# ============================================================
# services/ingestion.py — ZIP extraction & file collection
# ============================================================
#
# PURPOSE:
#   Takes a user-uploaded ZIP archive, extracts it safely to a
#   project-specific folder, and returns a list of code file
#   paths that are eligible for indexing.
#
# CODE FLOW (called from routes/upload.py):
#   1. User POSTs a ZIP via the /upload route.
#   2. upload.py saves the ZIP to UPLOAD_FOLDER/<project_id>/
#   3. upload.py calls  extract_zip(zip_path, dest_dir)
#      → unzips the archive, skipping dangerous paths.
#   4. upload.py calls  collect_files(extracted_dir)
#      → walks the directory tree, filters by extension & dir.
#   5. The resulting file list is passed to processor.py.
#
# SECURITY NOTE:
#   We validate each zip entry path with _is_safe_path() to
#   prevent "zip-slip" attacks (where malicious ZIPs write
#   files outside the target directory).
# ============================================================

import os           # File system operations
import zipfile      # Standard library: read/extract ZIP archives
import logging      # For runtime log messages

from config import Config   # Our central config (extensions, ignored dirs, etc.)

# Set up a module-level logger.
# Messages appear in Flask's log output with the module name as prefix.
logger = logging.getLogger(__name__)


# ============================================================
# FUNCTION: extract_zip
# ============================================================
def extract_zip(zip_path: str, dest_dir: str) -> str:
    """
    Extract a ZIP archive to `dest_dir` (created if missing).

    Args:
        zip_path  : Absolute path to the uploaded .zip file.
        dest_dir  : Absolute path to the destination folder.

    Returns:
        The absolute path to `dest_dir` after extraction.

    Raises:
        zipfile.BadZipFile : If the file is not a valid ZIP.
        ValueError         : If a zip entry escapes dest_dir (zip-slip).
    """

    # Create the destination directory if it doesn't exist yet.
    # exist_ok=True means no error if the folder already exists.
    os.makedirs(dest_dir, exist_ok=True)

    # Open the ZIP file in read mode.
    # The `with` block ensures the file handle is closed automatically.
    with zipfile.ZipFile(zip_path, "r") as zf:

        # zf.infolist() returns a list of ZipInfo objects —
        # one per file/directory entry in the archive.
        for entry in zf.infolist():

            # Build the full destination path for this entry.
            target_path = os.path.realpath(
                os.path.join(dest_dir, entry.filename)
            )

            # ---- Security: Zip-slip prevention ----
            # os.path.realpath resolves symlinks and ".." components.
            # If the resolved path doesn't start with dest_dir, the
            # archive is trying to write outside our folder → reject it.
            if not _is_safe_path(dest_dir, target_path):
                logger.warning(f"Skipping dangerous zip entry: {entry.filename}")
                continue   # Skip this entry and move to the next

            # Extract this single entry to dest_dir.
            zf.extract(entry, dest_dir)

    logger.info(f"Extracted ZIP to: {dest_dir}")
    return dest_dir   # Return the extraction directory for use by caller


# ============================================================
# FUNCTION: collect_files
# ============================================================
def collect_files(root_dir: str) -> list[str]:
    """
    Recursively walk `root_dir` and collect all code file paths
    that match supported extensions, skipping ignored directories.

    Args:
        root_dir : Absolute path to the extracted project folder.

    Returns:
        A sorted list of absolute file paths eligible for indexing.
        Sorted so the indexing order is deterministic.

    Example return value:
        [
            "/uploads/123/src/app.py",
            "/uploads/123/src/models.py",
            "/uploads/123/README.md",
        ]
    """

    collected: list[str] = []   # We'll accumulate matching paths here

    # os.walk() yields (dirpath, dirnames, filenames) tuples for every
    # directory in the tree, top-down by default.
    for dirpath, dirnames, filenames in os.walk(root_dir):

        # ---- Prune ignored directories ----
        # Modifying `dirnames` IN PLACE tells os.walk NOT to recurse
        # into those directories.  This is the correct (and efficient)
        # way to skip subtrees with os.walk.
        # We keep only directory names that are NOT in IGNORED_DIRS.
        dirnames[:] = [
            d for d in dirnames
            if d not in Config.IGNORED_DIRS
            and not d.startswith(".")   # Also skip hidden dirs like .git
        ]

        # ---- Filter files by extension ----
        for filename in filenames:
            # os.path.splitext("auth.py") → ("auth", ".py")
            _, ext = os.path.splitext(filename)

            # Only include files whose extension is in our supported set.
            if ext.lower() in Config.SUPPORTED_EXTENSIONS:
                # Build the full absolute path and add to our list.
                full_path = os.path.join(dirpath, filename)
                collected.append(full_path)

    # Sort for determinism — same ZIP always produces same order.
    collected.sort()

    logger.info(
        f"Collected {len(collected)} supported files from: {root_dir}"
    )
    return collected


# ============================================================
# HELPER: _is_safe_path (private, prefixed with _)
# ============================================================
def _is_safe_path(base_dir: str, target_path: str) -> bool:
    """
    Return True if `target_path` is inside `base_dir`.

    This guards against zip-slip attacks where a crafted archive
    uses ".." in entry names to escape the destination directory.

    Args:
        base_dir    : The directory we want to confine writes to.
        target_path : The resolved target path of a zip entry.
    """

    # os.path.realpath resolves ".." and symlinks to get the true path.
    real_base = os.path.realpath(base_dir)
    real_target = os.path.realpath(target_path)

    # commonprefix checks if target starts with base.
    # We append os.sep to base so "/safe" doesn't match "/safebutdangerous".
    return real_target.startswith(real_base + os.sep) or real_target == real_base

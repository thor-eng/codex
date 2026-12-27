# ============================================================
# services/analyzer.py — Static codebase analysis
# ============================================================
#
# PURPOSE:
#   After a project is indexed, this module scans the raw source
#   files to produce a structured "architecture summary":
#     • Project description
#     • Backend framework (Flask, Django, Express, Spring…)
#     • Database technologies (SQLite, PostgreSQL, MongoDB…)
#     • Detected API endpoints (from route decorators)
#     • Folder structure overview
#
# CODE FLOW:
#   routes/upload.py calls analyze_project(extracted_path)
#   after FAISS indexing is complete.  The result dict is
#   written back to the Project row in SQLite.
#
# NOTE:
#   This is STATIC analysis (grep-style pattern matching), not
#   AI-powered.  It runs fast and offline without any API calls.
#   For deeper AI-powered explanations, the chat interface is used.
# ============================================================

import os       # File walking, path manipulation
import re       # Regular expressions for pattern detection
import logging

logger = logging.getLogger(__name__)

# ----------------------------------------------------------
# Detection patterns — each entry is (name, regex_pattern).
# We search file CONTENTS for these patterns.
# ----------------------------------------------------------

# Framework indicators: unique import/use statements per framework.
FRAMEWORK_PATTERNS: list[tuple[str, str]] = [
    ("Flask",        r"from flask import|import flask|Flask\(__name__\)"),
    ("Django",       r"from django|import django|django\.conf"),
    ("FastAPI",      r"from fastapi import|import fastapi|FastAPI\(\)"),
    ("Express.js",   r"require\(['\"]express['\"]\)|from ['\"]express['\"]"),
    ("Next.js",      r"from ['\"]next/|next\.config\.(js|ts)"),
    ("React",        r"import React|from ['\"]react['\"]|ReactDOM\.render"),
    ("Spring Boot",  r"@SpringBootApplication|import org\.springframework"),
    ("Laravel",      r"use Illuminate\\|namespace App\\Http"),
]

# Database indicators: ORM imports, connection strings, driver usage.
DATABASE_PATTERNS: list[tuple[str, str]] = [
    ("SQLite",       r"sqlite3|SQLite|\.db['\"]"),
    ("PostgreSQL",   r"psycopg2|postgresql|postgres"),
    ("MySQL",        r"pymysql|mysql\.connector|mysql://"),
    ("MongoDB",      r"pymongo|MongoClient|mongoose"),
    ("Redis",        r"redis\.Redis|import redis|ioredis"),
    ("SQLAlchemy",   r"from sqlalchemy|import sqlalchemy|SQLAlchemy\("),
    ("Prisma",       r"from ['\"]@prisma/client['\"]|PrismaClient"),
]

# API route patterns: decorator-based routing.
ROUTE_PATTERNS: list[tuple[str, str]] = [
    ("Flask route",   r"@\w+\.route\(['\"]([^'\"]+)['\"]"),   # @app.route("/path")
    ("Express route", r"(?:app|router)\.(get|post|put|delete|patch)\(['\"]([^'\"]+)['\"]"),
    ("FastAPI route", r"@app\.(get|post|put|delete|patch)\(['\"]([^'\"]+)['\"]"),
    ("Spring route",  r"@(?:Get|Post|Put|Delete|Patch)Mapping\(['\"]([^'\"]+)['\"]"),
]


# ============================================================
# MAIN FUNCTION: analyze_project
# ============================================================
def analyze_project(extracted_path: str) -> dict:
    """
    Scan the extracted project directory and return a dict
    describing its architecture.

    Args:
        extracted_path : Absolute path to the extracted project folder.

    Returns:
        {
            "summary"   : str  — human-readable paragraph,
            "framework" : str  — detected framework name(s),
            "db_info"   : str  — detected database tech,
            "apis"      : list — detected API route strings,
            "structure" : str  — ASCII folder tree,
        }
    """

    logger.info(f"Analysing project at: {extracted_path}")

    # ---- Step 1: Collect all text file contents ----
    # We read file contents once and reuse them for all pattern checks.
    file_contents: dict[str, str] = _read_all_files(extracted_path)

    # ---- Step 2: Detect frameworks ----
    frameworks = _detect_patterns(file_contents, FRAMEWORK_PATTERNS)

    # ---- Step 3: Detect databases ----
    databases = _detect_patterns(file_contents, DATABASE_PATTERNS)

    # ---- Step 4: Extract API routes ----
    apis = _extract_routes(file_contents)

    # ---- Step 5: Build folder structure ----
    structure = _build_folder_tree(extracted_path, max_depth=3)

    # ---- Step 6: Compose a summary paragraph ----
    summary = _compose_summary(extracted_path, frameworks, databases, apis, file_contents)

    return {
        "summary":   summary,
        "framework": ", ".join(frameworks) if frameworks else "Unknown",
        "db_info":   ", ".join(databases) if databases else "Not detected",
        "apis":      apis[:50],    # Cap at 50 routes for DB storage
        "structure": structure,
    }


# ============================================================
# HELPER: _read_all_files
# ============================================================
def _read_all_files(root: str) -> dict[str, str]:
    """
    Read all text files under `root` into a dict {path: content}.
    Skips binary files and files larger than 500 KB.
    """
    from config import Config   # Import here to avoid circular imports

    contents: dict[str, str] = {}

    for dirpath, dirnames, filenames in os.walk(root):
        # Prune ignored directories in-place (same pattern as ingestion.py).
        dirnames[:] = [
            d for d in dirnames
            if d not in Config.IGNORED_DIRS and not d.startswith(".")
        ]

        for filename in filenames:
            _, ext = os.path.splitext(filename)
            if ext.lower() not in Config.SUPPORTED_EXTENSIONS:
                continue   # Skip unsupported types

            full_path = os.path.join(dirpath, filename)

            try:
                # Skip very large files to keep analysis fast.
                if os.path.getsize(full_path) > 500 * 1024:
                    continue

                with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                    contents[full_path] = f.read()

            except (IOError, OSError):
                pass   # Silently skip unreadable files

    return contents


# ============================================================
# HELPER: _detect_patterns
# ============================================================
def _detect_patterns(
    file_contents: dict[str, str],
    patterns: list[tuple[str, str]]
) -> list[str]:
    """
    Check all file contents against a list of (name, regex) patterns.
    Returns a list of matched names (deduplicated, ordered).
    """
    detected: list[str] = []

    for name, pattern in patterns:
        # re.IGNORECASE makes matching case-insensitive.
        regex = re.compile(pattern, re.IGNORECASE)

        # Check if ANY file contains this pattern.
        if any(regex.search(content) for content in file_contents.values()):
            detected.append(name)

    return detected


# ============================================================
# HELPER: _extract_routes
# ============================================================
def _extract_routes(file_contents: dict[str, str]) -> list[str]:
    """
    Extract API route strings from source files.

    For each ROUTE_PATTERNS entry, applies the regex to every file
    and collects matched route paths into a deduplicated list.
    """
    routes: list[str] = []
    seen: set[str] = set()   # Track duplicates (same route in multiple files)

    for _, pattern in ROUTE_PATTERNS:
        regex = re.compile(pattern, re.IGNORECASE)

        for file_path, content in file_contents.items():
            for match in regex.finditer(content):
                # The route path is typically in the last capture group.
                # groups() returns all captured groups as a tuple.
                groups = match.groups()
                # Pick the last non-None group as the route string.
                route = next(
                    (g for g in reversed(groups) if g),
                    match.group(0)   # fallback: use full match
                )
                if route and route not in seen:
                    seen.add(route)
                    routes.append(route)

    return sorted(routes)   # Sort for consistent ordering


# ============================================================
# HELPER: _build_folder_tree
# ============================================================
def _build_folder_tree(root: str, max_depth: int = 3) -> str:
    """
    Build an ASCII folder tree string (like the `tree` command).

    Args:
        root      : Root directory to start from.
        max_depth : Maximum directory depth to show.

    Returns:
        Multi-line string representing the folder structure.
    """
    lines: list[str] = []

    # Display just the folder name, not the full path.
    lines.append(os.path.basename(root) + "/")

    def _walk(path: str, prefix: str, depth: int):
        """Recursive helper that appends lines for each child."""
        if depth > max_depth:
            return   # Stop recursing beyond max depth

        # Get sorted directory entries.
        try:
            entries = sorted(os.listdir(path))
        except PermissionError:
            return

        # Filter out hidden and ignored directories.
        from config import Config
        entries = [
            e for e in entries
            if not e.startswith(".")
            and e not in Config.IGNORED_DIRS
        ]

        for i, entry in enumerate(entries):
            is_last = (i == len(entries) - 1)   # Is this the last entry?
            # "└── " for the last entry, "├── " for others.
            connector = "└── " if is_last else "├── "
            full_entry_path = os.path.join(path, entry)
            lines.append(f"{prefix}{connector}{entry}")

            if os.path.isdir(full_entry_path):
                # Extend prefix for children:
                # "    " (4 spaces) if last, "│   " otherwise.
                extension = "    " if is_last else "│   "
                _walk(full_entry_path, prefix + extension, depth + 1)

    _walk(root, "", 1)
    return "\n".join(lines)


# ============================================================
# HELPER: _compose_summary
# ============================================================
def _compose_summary(
    root: str,
    frameworks: list[str],
    databases: list[str],
    apis: list[str],
    file_contents: dict[str, str]
) -> str:
    """
    Compose a human-readable summary paragraph from detected info.
    """
    project_name = os.path.basename(root)
    file_count = len(file_contents)
    fw_str = ", ".join(frameworks) if frameworks else "an undetected framework"
    db_str = ", ".join(databases) if databases else "no detectable database"
    api_count = len(apis)

    summary = (
        f"This project ('{project_name}') contains {file_count} analysed source files. "
        f"It appears to use {fw_str} as its primary framework and {db_str} for data storage. "
        f"{api_count} API route(s) were detected. "
        f"Use the chat interface to ask detailed questions about any part of the codebase."
    )
    return summary

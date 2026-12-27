# ============================================================
# models/__init__.py
# ============================================================
# Marks the `models` directory as a Python package.
# Importing from `models` will trigger this file first.
#
# We expose `db` (the SQLAlchemy instance) here so that any
# module can do:
#   from models import db
# instead of having to import from models.database directly.
# ============================================================

from models.database import db   # Re-export the SQLAlchemy db instance

# __all__ controls what `from models import *` exposes.
__all__ = ["db"]

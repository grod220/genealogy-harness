"""Core genealogy research engine modules (archive-root-aware)."""

from pathlib import Path
import sys

_ENGINE_DIR = str(Path(__file__).resolve().parent)
if _ENGINE_DIR not in sys.path:
    sys.path.append(_ENGINE_DIR)

"""Local-first paper catalog."""

from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "paper_library_data"
if not DATA.is_dir():
    DATA = Path(__file__).resolve().parents[2]

"""Paths anchored to the checkout, independent of the working directory."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
CATS = ASSETS / "cats"
MODELS = ASSETS / "models"

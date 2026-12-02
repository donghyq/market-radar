"""Expose the standalone institutional classifier to direct script entry points."""
import sys
from pathlib import Path

root = str(Path(__file__).resolve().parents[1])
if root not in sys.path:
    sys.path.insert(0, root)
from rules.institutions.classifier import PARTITIONS, default_rules

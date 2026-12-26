#!/usr/bin/env python3
"""Compatibility entry point for the player build tools."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _player_tool import forward

forward(__name__, __file__)

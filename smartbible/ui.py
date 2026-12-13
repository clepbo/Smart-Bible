"""Entry point for the desktop app (kept for compatibility; the interface
lives in the ``smartbible.gui`` package)."""

from .gui.window import MainWindow, main

__all__ = ["MainWindow", "main"]

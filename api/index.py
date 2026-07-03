"""Vercel serverless entrypoint for the Flask API (@vercel/python).

Vercel's Python runtime auto-detects a module-level WSGI callable named ``app``
and serves it. All requests under ``/api/*`` are routed here by ``vercel.json``;
Flask then dispatches to ``/api/health`` and ``/api/generate`` internally.

The repo root is added to ``sys.path`` so the sibling modules (``app``,
``extractor``, ``pdf_template`` …) import cleanly regardless of the function's
working directory.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app  # noqa: E402  (WSGI application object Vercel serves)

# Expose under both names in case the platform looks for `handler`.
handler = app

__all__ = ["app", "handler"]

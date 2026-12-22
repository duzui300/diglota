"""Shared exception base classes with no internal package dependencies."""

from __future__ import annotations


class OperationCancelled(RuntimeError):
    """Base exception raised when a cooperative cancellation signal trips."""

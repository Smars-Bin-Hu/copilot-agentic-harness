"""Eval: fixed scenarios and `cli eval check`, which judges a finished run from its session log and the files it left."""

from .handler import NAME, handle

__all__ = ["NAME", "handle"]

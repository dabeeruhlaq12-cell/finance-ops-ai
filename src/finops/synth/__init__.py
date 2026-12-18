"""Synthetic, labelled AP data. Every party, GSTIN and amount is invented."""

from .generator import Dataset, Document, generate

__all__ = ["Dataset", "Document", "generate"]

"""Public re-export of isolated VectorClient."""

from app.modules.knowledge.infrastructure.vector_client import VectorClient, VectorUnavailable

__all__ = ["VectorClient", "VectorUnavailable"]

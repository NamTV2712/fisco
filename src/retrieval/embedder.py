"""
Module: embedder.py
Purpose: Create document and query embeddings with Nomic's required prefixes.
"""

import logging

import torch
from sentence_transformers import SentenceTransformer

from src.retrieval.model_revisions import NOMIC_CODE_REPOSITORY as CODE_REPOSITORY
from src.retrieval.model_revisions import NOMIC_CODE_REVISION as PINNED_CODE_REVISION
from src.retrieval.model_revisions import NOMIC_MODEL_NAME as MODEL_NAME
from src.retrieval.model_revisions import NOMIC_MODEL_REVISION as PINNED_MODEL_REVISION

logger = logging.getLogger(__name__)

DOCUMENT_PREFIX = "search_document: "
QUERY_PREFIX = "search_query: "
AUTO_DEVICE = "auto"


def resolve_torch_device(device: str = AUTO_DEVICE) -> str:
    """Resolve the torch device for neural retrieval models."""
    if device != AUTO_DEVICE:
        return device
    return "cuda" if torch.cuda.is_available() else "cpu"


class Embedder:
    def __init__(
        self,
        model_name: str = MODEL_NAME,
        device: str = AUTO_DEVICE,
        revision: str | None = None,
        code_revision: str | None = None,
    ):
        self.device = resolve_torch_device(device)
        self.model_name = model_name
        self.model_revision = revision
        resolved_code_revision = (
            PINNED_CODE_REVISION
            if code_revision is None and model_name == MODEL_NAME
            else code_revision
        )
        self.code_revision = resolved_code_revision
        self.normalize_embeddings = False
        self.embedding_dtype = "float32"
        logger.info(
            "Loading embedding model: %s (revision=%s, code_revision=%s) on %s",
            model_name,
            revision or "unversioned",
            resolved_code_revision or "unversioned",
            self.device,
        )
        kwargs: dict = {
            "revision": revision,
            "trust_remote_code": True,
            "device": self.device,
        }
        if resolved_code_revision is not None:
            kwargs["config_kwargs"] = {"code_revision": resolved_code_revision}
            kwargs["model_kwargs"] = {"code_revision": resolved_code_revision}
        self.model = SentenceTransformer(model_name, **kwargs)
        self.dimension = self.model.get_embedding_dimension()
        self.default_document_batch_size = 64 if self.device == "cuda" else 16

    def embed_documents(
        self,
        texts: list[str],
        batch_size: int | None = None,
        show_progress_bar: bool = True,
    ) -> list[list[float]]:
        """Embed chunks for storage in the vector index."""
        batch_size = batch_size or self.default_document_batch_size
        prefixed = [DOCUMENT_PREFIX + text for text in texts]
        embeddings = self.model.encode(
            prefixed,
            batch_size=batch_size,
            show_progress_bar=show_progress_bar,
            convert_to_numpy=True,
            normalize_embeddings=self.normalize_embeddings,
        )
        return embeddings.tolist()

    def embed_query(self, text: str) -> list[float]:
        """Embed a user query for retrieval."""
        embedding = self.model.encode(
            QUERY_PREFIX + text,
            convert_to_numpy=True,
            normalize_embeddings=self.normalize_embeddings,
        )
        return embedding.tolist()

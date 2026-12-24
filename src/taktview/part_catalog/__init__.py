"""Standalone v0.5 embedding catalog and consent-gated local dataset collector.

This package is independent of ``taktview.catalog`` (the existing photo catalog).
No model weights are bundled.
"""

from taktview.part_catalog.collector import (
    CollectorConsentError,
    CollectorMetadataError,
    CollectorPathError,
    LocalDatasetCollector,
)
from taktview.part_catalog.embeddings import (
    EmbeddingMatcher,
    ForbiddenModelError,
    MatchResult,
    OnnxEmbeddingBackend,
    OnnxRuntimeUnavailable,
    check_backend_config,
    l2_normalize,
)

__all__ = [
    "CollectorConsentError",
    "CollectorMetadataError",
    "CollectorPathError",
    "EmbeddingMatcher",
    "ForbiddenModelError",
    "LocalDatasetCollector",
    "MatchResult",
    "OnnxEmbeddingBackend",
    "OnnxRuntimeUnavailable",
    "check_backend_config",
    "l2_normalize",
]

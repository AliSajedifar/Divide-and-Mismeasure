"""Method-specific thin Adapter projections."""

from ..registry import validate_dispatch
from .data_centric import DataCentricAdapter
from .hierdec import HierDecAdapter
from .magnet import MagnetAdapter
from .mo2om import Mo2oMAdapter
from .monoembed import MonoEmbedAdapter
from .msextractor import MSExtractorAdapter
from .rldec import RLDecAdapter

ADAPTERS = {
    "rldec": RLDecAdapter,
    "mo2om": Mo2oMAdapter,
    "msextractor": MSExtractorAdapter,
    "hierdec": HierDecAdapter,
    "magnet": MagnetAdapter,
    "data-centric": DataCentricAdapter,
    "monoembed": MonoEmbedAdapter,
}
validate_dispatch(ADAPTERS)

__all__ = ["ADAPTERS"]

"""Atlas ingest: map a partner's export onto the Atlas data contract (with a clear report)."""

from atlas.ingest.mapping import (
    MappingError,
    apply_mapping,
    detect_date_format,
    detect_number_format,
    resolve_number_format,
    sniff_delimiter,
    suggest_mapping,
)

__all__ = [
    "MappingError",
    "apply_mapping",
    "detect_date_format",
    "detect_number_format",
    "resolve_number_format",
    "sniff_delimiter",
    "suggest_mapping",
]

"""Cellular Ambient-IoT composition contracts."""

from .readers import (
    CELLULAR_READER_SCHEMA_VERSION,
    CELLULAR_READER_INTENT_SCHEMA_VERSION,
    CELLULAR_READER_MODE,
    LEGACY_SENSOR_GATEWAY_MODE,
    cellular_reader_intent,
    composition_mode,
    resolve_cellular_readers,
    resolve_cellular_readers_for_deployment,
    validate_reader_binding_coverage,
)

__all__ = [
    "CELLULAR_READER_SCHEMA_VERSION",
    "CELLULAR_READER_INTENT_SCHEMA_VERSION",
    "CELLULAR_READER_MODE",
    "LEGACY_SENSOR_GATEWAY_MODE",
    "cellular_reader_intent",
    "composition_mode",
    "resolve_cellular_readers",
    "resolve_cellular_readers_for_deployment",
    "validate_reader_binding_coverage",
]

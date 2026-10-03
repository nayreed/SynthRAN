"""Live reader execution and transport-path contracts."""

__all__ = [
    "PATH_PLAN_SCHEMA_VERSION",
    "build_reader_path_plan",
    "prepare_path_plan_files",
    "LIVE_READER_EXECUTION_SCHEMA_VERSION",
    "build_path_expectation",
    "resolve_live_reader_executions",
]


def __getattr__(name):
    # Imported on first use, so running a submodule with ``python -m`` does not
    # import it twice.
    if name in __all__[:3]:
        from . import path as module
    elif name in __all__[3:]:
        from . import readers as module
    else:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__():
    return sorted({*globals(), *__all__})

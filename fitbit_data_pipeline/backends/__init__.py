"""Data-source backends. Both produce the same output files and columns."""
from .base import Backend, ApiError
from .fitbit_web import FitbitWebBackend
from .google_health import GoogleHealthBackend

BACKENDS = {"google": GoogleHealthBackend, "fitbit": FitbitWebBackend}


def get_backend(name: str = "google", scopes=None) -> Backend:
    """Return a backend by name: "google" (Google Health API, default) or "fitbit" (legacy Fitbit Web API)."""
    key = (name or "google").strip().lower()
    if key not in BACKENDS:
        raise ValueError(f"Unknown backend {name!r}; choose 'google' or 'fitbit'")
    return BACKENDS[key](scopes=scopes)


__all__ = ["Backend", "ApiError", "FitbitWebBackend", "GoogleHealthBackend", "BACKENDS", "get_backend"]

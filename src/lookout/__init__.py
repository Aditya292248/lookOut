"""Lookout: a product-watching service for AI assistants."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("lookout")
except PackageNotFoundError:  # running from a source tree without an install
    __version__ = "0.0.0"

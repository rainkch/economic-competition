"""Ensure unit tests run against in-process local SQLite store unless explicitly testing a live cluster."""
import os

if not os.getenv("PYTEST_LIVE_DOCKER"):
    os.environ["STORAGE_MODE"] = "local"

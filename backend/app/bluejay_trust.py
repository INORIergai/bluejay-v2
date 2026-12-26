"""Explicit internal CA bundle for managed HTTPS. Never disable verification."""
import os
import ssl


def verify():
    path = os.environ.get("BLUEJAY_INTERNAL_CA")
    return ssl.create_default_context(cafile=path) if path else True

"""Admission checks follow available resources, never a fixed dataset size."""

import io

import psutil

CHUNK = 4 * 1024**2


def available():
    return psutil.virtual_memory().available


def require_room(needed):
    if needed > available() * 0.80:
        raise ValueError(
            "Not enough free RAM for the next step. Close other applications or use a machine with more memory. No partial inspection was returned."
        )


def expand(stream, declared=0):
    """Check actual bytes as well as archive metadata, including concatenated gzip."""
    require_room(declared)
    result = io.BytesIO()
    while part := stream.read(CHUNK):
        require_room(result.tell() + len(part))
        result.write(part)
    return result.getvalue()


def check_table_size(rows, width):
    # A new contiguous grid of object references plus index and scratch space.
    if rows == 1 or rows % 4096 == 0:
        require_room(rows * (width * 16 + 32))

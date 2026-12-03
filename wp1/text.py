"""Helpers for values read from the database while it moves from bytes to str.

Today every string column comes back as bytes. Once text decoding is enabled
in wp1.db (#1200), text columns come back as str. Code that reads database
values should use these helpers so that it works in both modes. They are
removed once the migration is complete.
"""

from typing import overload


@overload
def to_str(value: bytes | str) -> str: ...
@overload
def to_str(value: None) -> None: ...
@overload
def to_str(value: bytes | str | None) -> str | None: ...
def to_str(value: bytes | str | None) -> str | None:
    """Returns value as str, decoding UTF-8 bytes. None passes through."""
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return value


@overload
def to_bytes(value: bytes | str) -> bytes: ...
@overload
def to_bytes(value: None) -> None: ...
@overload
def to_bytes(value: bytes | str | None) -> bytes | None: ...
def to_bytes(value: bytes | str | None) -> bytes | None:
    """Returns value as UTF-8 bytes, encoding str. None passes through."""
    if isinstance(value, str):
        return value.encode("utf-8")
    return value

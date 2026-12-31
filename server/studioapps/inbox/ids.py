"""Prefixed, time-sortable identifiers such as `mbx_01JD0Q5V8Z3K2M4N6P7R8S9T0V` (studioapps.common.ids)."""

from __future__ import annotations

from typing import Final

from studioapps.common import ids

PREFIXES: Final = {
    "user": "usr",
    "mailbox": "mbx",
    "alias": "als",
    "device": "dev",
    "job": "job",
    "rule": "rul",
    "export": "exp",
    "label": "lbl",
    "domain": "dom",
    "factor": "fac",
    "push": "psh",
}


def new_id(kind: str) -> str:
    return ids.new_id(PREFIXES[kind])


def has_prefix(value: str, kind: str) -> bool:
    return ids.has_prefix(value, PREFIXES[kind])

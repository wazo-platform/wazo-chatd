# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

from typing import Any
from uuid import UUID

from .uuids import parse_uuids


def parse_event_uuids(event_name: str, *values: Any) -> tuple[UUID, ...] | None:
    """Parse the uuids a bus event carries, in order.

    A null or malformed one is logged and the caller gets None, so the
    handler drops the event instead of passing it on.
    """
    return parse_uuids(f'event "{event_name}"', *values)

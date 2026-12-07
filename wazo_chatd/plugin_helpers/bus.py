# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

logger = logging.getLogger(__name__)


def parse_event_uuids(event_name: str, *values: Any) -> tuple[UUID, ...] | None:
    """Parse the uuids a bus event carries, in order.

    A null or malformed one is logged and the caller gets None, so the
    handler drops the event instead of passing it on.
    """
    parsed = []
    for value in values:
        if (uuid := _parse(value)) is None:
            logger.warning('Dropping event "%s": %r is not a uuid', event_name, value)
            return None
        parsed.append(uuid)
    return tuple(parsed)


def _parse(value: Any) -> UUID | None:
    if not isinstance(value, str):
        return None
    try:
        return UUID(value)
    except ValueError:
        return None

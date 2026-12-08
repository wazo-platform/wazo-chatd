# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

logger = logging.getLogger(__name__)


def parse_uuids(source: str, *values: Any) -> tuple[UUID, ...] | None:
    """Parse the uuids another service sent, in order.

    A null or malformed one is logged and the caller gets None, so it
    drops what it received instead of passing it on.
    """
    parsed = []
    for value in values:
        if (uuid := _parse(value)) is None:
            logger.warning('Dropping %s: %r is not a uuid', source, value)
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

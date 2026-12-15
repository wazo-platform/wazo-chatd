# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import unittest
from uuid import UUID

from wazo_chatd.plugin_helpers.uuids import parse_uuid

USER_UUID = '00000000-0000-4000-8000-000000000301'


class TestParseUuid(unittest.TestCase):
    def test_returns_a_uuid_string_as_uuid(self) -> None:
        assert parse_uuid(USER_UUID) == UUID(USER_UUID)

    def test_returns_none_on_a_null_or_malformed_value(self) -> None:
        for invalid in (None, '', 'not-a-uuid', 42, {'uuid': USER_UUID}):
            assert parse_uuid(invalid) is None

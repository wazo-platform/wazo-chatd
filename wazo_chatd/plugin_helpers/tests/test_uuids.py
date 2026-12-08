# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import unittest
from uuid import UUID

from wazo_chatd.plugin_helpers.uuids import parse_uuids

USER_UUID = '00000000-0000-4000-8000-000000000301'


class TestParseUuids(unittest.TestCase):
    def test_returns_each_value_as_uuid_in_order(self) -> None:
        assert parse_uuids('a session', USER_UUID) == (UUID(USER_UUID),)

    def test_a_null_or_malformed_value_logs_the_source_and_returns_none(self) -> None:
        for invalid in (None, 'not-a-uuid'):
            with self.assertLogs('wazo_chatd', level='DEBUG') as logs:
                result = parse_uuids('a session from wazo-auth', invalid)

            assert result is None
            assert logs.output == [
                f'WARNING:wazo_chatd.plugin_helpers.uuids:'
                f'Dropping a session from wazo-auth: {invalid!r} is not a uuid'
            ]

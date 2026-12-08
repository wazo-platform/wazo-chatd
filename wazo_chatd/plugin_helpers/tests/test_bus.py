# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import unittest
from uuid import UUID

from wazo_chatd.plugin_helpers.bus import parse_event_uuids

USER_UUID = '00000000-0000-4000-8000-000000000301'
TENANT_UUID = '00000000-0000-4000-8000-000000000201'


class TestParseEventUuids(unittest.TestCase):
    def test_returns_each_value_as_uuid_in_order(self) -> None:
        result = parse_event_uuids('user_created', USER_UUID, TENANT_UUID)

        assert result == (UUID(USER_UUID), UUID(TENANT_UUID))
        assert result is not None
        assert all(type(value) is UUID for value in result)

    def test_a_null_or_malformed_value_logs_one_line_and_returns_none(self) -> None:
        for invalid in (None, '', 'not-a-uuid', 42, {'uuid': USER_UUID}):
            with self.assertLogs('wazo_chatd', level='DEBUG') as logs:
                result = parse_event_uuids('user_created', USER_UUID, invalid)

            assert result is None
            assert len(logs.records) == 1
            assert logs.records[0].levelname == 'WARNING'
            assert 'user_created' in logs.output[0]

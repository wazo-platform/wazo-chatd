# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import unittest
from unittest.mock import Mock
from uuid import UUID

from wazo_chatd.plugins.connectors.bus_consume import BusEventHandler

TENANT_UUID = UUID('00000000-0000-4000-8000-000000001000')


class TestBusEventHandler(unittest.TestCase):
    subscribed_events = (
        'auth_external_auth_added',
        'auth_external_auth_updated',
        'auth_external_auth_deleted',
    )

    def test_on_external_auth_changed_invalidates_cache(self) -> None:
        router = Mock()
        handler = BusEventHandler(Mock(), router)
        payload = {
            'uuid': str(TENANT_UUID),
            'external_auth_name': 'sms_backend',
        }

        handler.on_external_auth_changed(payload)

        router.invalidate_backend_cache.assert_called_once_with(
            TENANT_UUID, 'sms_backend'
        )
        tenant_uuid = router.invalidate_backend_cache.call_args.args[0]
        assert type(tenant_uuid) is UUID

    def test_a_null_or_malformed_tenant_uuid_logs_one_line_and_calls_nothing(
        self,
    ) -> None:
        router = Mock()
        handler = BusEventHandler(Mock(), router)

        for invalid in (None, 'not-a-uuid'):
            payload = {'uuid': invalid, 'external_auth_name': 'sms_backend'}

            with self.assertLogs('wazo_chatd', level='DEBUG') as logs:
                handler.on_external_auth_changed(payload)

            assert len(logs.records) == 1
            assert logs.records[0].levelname == 'WARNING'
            for event in self.subscribed_events:
                assert event in logs.output[0]
        assert router.mock_calls == []

    def test_subscribe_registers_added_updated_and_deleted(self) -> None:
        bus = Mock()
        handler = BusEventHandler(bus, Mock())

        handler.subscribe()

        subscribed = {
            call.args[0]: call.args[1] for call in bus.subscribe.call_args_list
        }
        assert subscribed == {
            'auth_external_auth_added': handler.on_external_auth_changed,
            'auth_external_auth_updated': handler.on_external_auth_changed,
            'auth_external_auth_deleted': handler.on_external_auth_changed,
        }

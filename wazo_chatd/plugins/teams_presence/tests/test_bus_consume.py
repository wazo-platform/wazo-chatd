# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, Mock
from uuid import UUID

from wazo_chatd.plugins.teams_presence.bus_consume import BusEventHandler

USER_UUID = UUID('00000000-0000-4000-8000-000000000301')


class TestBusEventHandler(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.service = Mock()
        self.service.create_subscription = AsyncMock()
        self.service.delete_subscription = AsyncMock()
        self.handler = BusEventHandler(Mock(), Mock(), self.service)
        self.handlers = {
            'create_subscription': self.handler.on_external_auth_added,
            'delete_subscription': self.handler.on_external_auth_deleted,
        }

    async def test_a_string_user_uuid_reaches_the_service_as_uuid(self) -> None:
        for method, handler in self.handlers.items():
            with self.subTest(handler=handler.__name__):
                payload = {
                    'user_uuid': str(USER_UUID),
                    'external_auth_name': 'microsoft',
                }

                await handler(payload)

                service_method = getattr(self.service, method)
                service_method.assert_awaited_once_with(USER_UUID)
                assert type(service_method.await_args.args[0]) is UUID

    async def test_another_auth_is_ignored(self) -> None:
        for handler in self.handlers.values():
            payload = {'user_uuid': str(USER_UUID), 'external_auth_name': 'google'}

            await handler(payload)

        assert self.service.mock_calls == []

    async def test_a_null_or_malformed_user_uuid_logs_one_line_and_calls_nothing(
        self,
    ) -> None:
        for handler in self.handlers.values():
            for invalid in (None, 'not-a-uuid'):
                with self.subTest(handler=handler.__name__, value=invalid):
                    payload = {'user_uuid': invalid, 'external_auth_name': 'microsoft'}

                    with self.assertLogs('wazo_chatd', level='DEBUG') as logs:
                        await handler(payload)

                    assert len(logs.records) == 1
                    assert logs.records[0].levelname == 'WARNING'
        assert self.service.mock_calls == []

# Copyright 2023-2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch
from uuid import UUID

from ..bus_consume import BusEventHandler

USER_UUID = UUID('00000000-0000-4000-8000-000000000301')
TENANT_UUID = UUID('00000000-0000-4000-8000-000000000201')
SESSION_UUID = UUID('00000000-0000-4000-8000-000000000401')
LINE = {'id': 12, 'name': 'abcdef', 'protocol': 'sip'}


def _user_get_called(dao: Mock) -> None:
    dao.user.get.assert_called_once_with([TENANT_UUID], USER_UUID)


def _all(*checks: Callable[[Mock], Any]) -> Callable[[Mock], None]:
    def check(dao: Mock) -> None:
        for each in checks:
            each(dao)

    return check


def _created(model_call: Callable[[Mock], Mock], **expected: UUID):
    def check(dao: Mock) -> None:
        instance = model_call(dao).call_args.args[-1]
        for name, value in expected.items():
            assert getattr(instance, name) == value, name
            assert type(getattr(instance, name)) is UUID, name

    return check


# handler, payload of strings, the keys holding a uuid, the DAO calls expected
HANDLERS: list[tuple[str, dict[str, Any], list[tuple[str, ...]], Callable]] = [
    (
        '_user_created',
        {'uuid': str(USER_UUID), 'tenant_uuid': str(TENANT_UUID)},
        [('uuid',), ('tenant_uuid',)],
        _all(
            lambda dao: dao.tenant.find_or_create.assert_called_once_with(TENANT_UUID),
            _created(lambda d: d.user.create, uuid=USER_UUID),
        ),
    ),
    (
        '_user_deleted',
        {'uuid': str(USER_UUID), 'tenant_uuid': str(TENANT_UUID)},
        [('uuid',), ('tenant_uuid',)],
        _user_get_called,
    ),
    (
        '_tenant_created',
        {'uuid': str(TENANT_UUID)},
        [('uuid',)],
        _created(lambda d: d.tenant.create, uuid=TENANT_UUID),
    ),
    (
        '_tenant_deleted',
        {'uuid': str(TENANT_UUID)},
        [('uuid',)],
        lambda dao: dao.tenant.get.assert_called_once_with(TENANT_UUID),
    ),
    (
        '_session_created',
        {
            'uuid': str(SESSION_UUID),
            'tenant_uuid': str(TENANT_UUID),
            'user_uuid': str(USER_UUID),
            'mobile': False,
        },
        [('uuid',), ('tenant_uuid',), ('user_uuid',)],
        _all(
            _user_get_called,
            _created(
                lambda d: d.user.add_session, uuid=SESSION_UUID, user_uuid=USER_UUID
            ),
        ),
    ),
    (
        '_session_deleted',
        {
            'uuid': str(SESSION_UUID),
            'tenant_uuid': str(TENANT_UUID),
            'user_uuid': str(USER_UUID),
        },
        [('uuid',), ('tenant_uuid',), ('user_uuid',)],
        _all(
            _user_get_called,
            lambda dao: dao.session.get.assert_called_once_with(SESSION_UUID),
        ),
    ),
    (
        '_refresh_token_created',
        {
            'tenant_uuid': str(TENANT_UUID),
            'user_uuid': str(USER_UUID),
            'client_id': 'my-client',
            'mobile': True,
        },
        [('tenant_uuid',), ('user_uuid',)],
        _all(
            _user_get_called,
            _created(lambda d: d.user.add_refresh_token, user_uuid=USER_UUID),
        ),
    ),
    (
        '_refresh_token_deleted',
        {
            'tenant_uuid': str(TENANT_UUID),
            'user_uuid': str(USER_UUID),
            'client_id': 'my-client',
        },
        [('tenant_uuid',), ('user_uuid',)],
        _all(
            _user_get_called,
            lambda dao: dao.refresh_token.get.assert_called_once_with(
                USER_UUID, 'my-client'
            ),
        ),
    ),
    (
        '_user_line_associated',
        {
            'line': LINE,
            'user': {'uuid': str(USER_UUID), 'tenant_uuid': str(TENANT_UUID)},
        },
        [('user', 'uuid'), ('user', 'tenant_uuid')],
        _user_get_called,
    ),
    (
        '_user_line_dissociated',
        {
            'line': LINE,
            'user': {'uuid': str(USER_UUID), 'tenant_uuid': str(TENANT_UUID)},
        },
        [('user', 'uuid'), ('user', 'tenant_uuid')],
        _user_get_called,
    ),
    (
        '_user_dnd_updated',
        {
            'user_uuid': str(USER_UUID),
            'tenant_uuid': str(TENANT_UUID),
            'enabled': True,
        },
        [('user_uuid',), ('tenant_uuid',)],
        _user_get_called,
    ),
]


def _with(payload: dict[str, Any], path: tuple[str, ...], value: Any) -> dict:
    result = copy.deepcopy(payload)
    target = result
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return result


class TestBusEventHandler(TestCase):
    def setUp(self):
        self.dao = Mock()
        self.notifier = Mock()
        self.initiator_thread = Mock()
        self.handler = BusEventHandler(self.dao, self.notifier, self.initiator_thread)

    def test_on_device_state_change_ignored_on_hints(self):
        event = {
            'State': 'unavailable',
            'Device': 'Custom:*7351033***223',
        }
        self.handler._device_state_change(event)
        self.dao.endpoint.find_or_create.assert_not_called()

        event = {
            'State': 'unavailable',
            'Device': 'MWI:1001@internal',
        }
        self.handler._device_state_change(event)
        self.dao.endpoint.find_or_create.assert_not_called()

        event = {
            'State': 'unavailable',
            'Device': 'Queue:grp-01wazo-e0cc9e04-a40f-4d1d-ac51-58634b1cf5b3_avail',
        }
        self.handler._device_state_change(event)
        self.dao.endpoint.find_or_create.assert_not_called()


@patch('wazo_chatd.plugins.presences.bus_consume.session_scope', MagicMock())
class TestBusEventHandlerUuids(TestCase):
    def setUp(self) -> None:
        self.dao = Mock()
        self.handler = BusEventHandler(self.dao, Mock(), Mock())

    def test_string_payloads_reach_the_dao_as_uuid(self) -> None:
        for name, payload, _, expect in HANDLERS:
            with self.subTest(handler=name):
                self.dao.reset_mock()

                getattr(self.handler, name)(copy.deepcopy(payload))

                expect(self.dao)

    def test_a_null_or_malformed_uuid_logs_one_line_and_calls_nothing(self) -> None:
        for name, payload, paths, _ in HANDLERS:
            for path in paths:
                for invalid in (None, 'not-a-uuid'):
                    with self.subTest(handler=name, key=path, value=invalid):
                        self.dao.reset_mock()
                        event = _with(payload, path, invalid)

                        with self.assertLogs('wazo_chatd', level='DEBUG') as logs:
                            getattr(self.handler, name)(event)

                        assert len(logs.records) == 1
                        assert logs.records[0].levelname == 'WARNING'
                        assert self.dao.mock_calls == []

# Copyright 2025-2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from unittest import mock
from uuid import UUID

import pytest
from wazo_amid_client import Client as AmidClient
from wazo_auth_client import Client as AuthClient
from wazo_confd_client import Client as ConfdClient

from wazo_chatd.database.queries import DAO
from wazo_chatd.plugins.presences.initiator import (
    Initiator,
    extract_endpoint_from_line,
    extract_endpoint_from_line_presence_view,
)


@pytest.fixture
def initiator():
    return Initiator(
        dao=mock.create_autospec(DAO(), instance=True),
        auth=mock.create_autospec(AuthClient, instance=True),
        amid=mock.create_autospec(AmidClient, instance=True),
        confd=mock.create_autospec(ConfdClient, instance=True),
        token_expiration=10,
    )


@pytest.mark.parametrize(
    'protocol, expected',
    [
        ('sip', 'PJSIP/line-name'),
        ('sccp', 'SCCP/line-name'),
        ('custom', 'line-name'),
        ('unknown', None),
    ],
)
def test_extract_endpoint_from_line_presence_view(protocol, expected):
    line = {'name': 'line-name', 'protocol': protocol}
    assert extract_endpoint_from_line_presence_view(line) == expected


def test_extract_endpoint_from_line_presence_view_without_name():
    assert extract_endpoint_from_line_presence_view({'name': None}) is None


@pytest.mark.parametrize(
    'endpoint_key, expected',
    [
        ('endpoint_sip', 'PJSIP/line-name'),
        ('endpoint_sccp', 'SCCP/line-name'),
        ('endpoint_custom', 'line-name'),
    ],
)
def test_extract_endpoint_from_line(endpoint_key, expected):
    line = {'name': 'line-name', endpoint_key: {'id': 1}}
    assert extract_endpoint_from_line(line) == expected


def test_extract_endpoint_from_line_without_name():
    assert extract_endpoint_from_line({'name': None}) is None


def test_extract_endpoint_from_line_without_endpoint():
    assert extract_endpoint_from_line({'name': 'line-name'}) is None


def test_initiate_endpoints_dedupes_duplicate_devices(initiator: Initiator):
    events = [
        {'Event': 'DeviceStateChange', 'Device': 'PJSIP/abc', 'State': 'INUSE'},
        {'Event': 'DeviceStateChange', 'Device': 'PJSIP/abc', 'State': 'UNAVAILABLE'},
    ]

    with mock.patch('wazo_chatd.plugins.presences.initiator.session_scope'):
        initiator.initiate_endpoints(events)

    initiator._dao.endpoint.create_all.assert_called_once()
    (endpoints,) = initiator._dao.endpoint.create_all.call_args[0]
    assert len(endpoints) == 1
    assert endpoints[0].name == 'PJSIP/abc'
    assert endpoints[0].state == 'unavailable'


def test_initiate_channels_dedupes_duplicate_channels(initiator: Initiator):
    line = mock.Mock(id=42, endpoint_name='PJSIP/abc')
    initiator._dao.line.list_.return_value = [line]
    events = [
        {
            'Event': 'CoreShowChannel',
            'Channel': 'PJSIP/abc-00000001',
            'ChannelStateDesc': 'Up',
            'ChanVariable': {},
        },
        {
            'Event': 'CoreShowChannel',
            'Channel': 'PJSIP/abc-00000001',
            'ChannelStateDesc': 'Up',
            'ChanVariable': {},
        },
    ]

    with mock.patch('wazo_chatd.plugins.presences.initiator.session_scope'):
        initiator.initiate_channels(events)

    initiator._dao.channel.create_all.assert_called_once()
    (channels,) = initiator._dao.channel.create_all.call_args[0]
    assert len(channels) == 1
    assert channels[0].name == 'PJSIP/abc-00000001'
    assert channels[0].state == 'talking'
    assert channels[0].line_id == 42


def test_paginate_proxy(initiator: Initiator):
    def paginated_callback(recurse, limit, offset):
        return {
            'items': [{'id': offset + i} for i in range(1, limit + 1)],
            'total': limit * 5,
        }

    callback_mock = mock.Mock(side_effect=paginated_callback)
    results = initiator._paginate_proxy(callback_mock, limit=2)
    assert results == {
        'items': [
            {'id': 1},
            {'id': 2},
            {'id': 3},
            {'id': 4},
            {'id': 5},
            {'id': 6},
            {'id': 7},
            {'id': 8},
            {'id': 9},
            {'id': 10},
        ],
        'total': 10,
    }
    assert callback_mock.call_count == 5


def test_paginate_proxy_forwards_list_params(initiator: Initiator):
    def paginated_callback(recurse, limit, offset, view):
        return {
            'items': [{'id': offset + i} for i in range(1, limit + 1)],
            'total': limit * 3,
        }

    callback_mock = mock.Mock(side_effect=paginated_callback)
    initiator._paginate_proxy(callback_mock, limit=2, view='line_presence')

    assert callback_mock.call_count == 3
    for call in callback_mock.call_args_list:
        assert call.kwargs['view'] == 'line_presence'
        assert call.kwargs['recurse'] is True


def test_paginate_proxy_terminates_when_total_shrinks(initiator: Initiator):
    # First page reports total=6 and returns 2 items; the dataset then shrinks
    # so later pages come back empty. offset stays at 2 < 6, so a naive loop
    # never advances and spins forever.
    first_page = {'items': [{'id': 1}, {'id': 2}], 'total': 6}
    calls = 0

    def paginated_callback(recurse, limit, offset):
        nonlocal calls
        calls += 1
        if calls > 10:
            raise AssertionError('pagination did not terminate')
        if offset == 0:
            return first_page
        return {'items': [], 'total': 2}

    callback_mock = mock.Mock(side_effect=paginated_callback)
    result = initiator._paginate_proxy(callback_mock, limit=2)

    assert result['items'] == [{'id': 1}, {'id': 2}]


def test_initiate_fetches_users_with_line_presence_view(initiator: Initiator):
    initiator._auth = mock.MagicMock()
    initiator._amid = mock.MagicMock()
    initiator._confd = mock.MagicMock()
    initiator._auth.token.new.return_value = {'token': 'a-token'}

    for method_name in (
        'initiate_endpoints',
        'initiate_tenants',
        'initiate_users',
        'initiate_sessions',
        'initiate_refresh_tokens',
        'initiate_channels',
        'execute_post_hooks',
    ):
        setattr(initiator, method_name, mock.Mock())

    with mock.patch.object(
        initiator, '_paginate_proxy', return_value={'items': [], 'total': 0}
    ) as paginate_proxy_mock:
        initiator.initiate()

    users_calls = [
        call
        for call in paginate_proxy_mock.call_args_list
        if call.args and call.args[0] is initiator._confd.users.list
    ]
    assert len(users_calls) == 1
    assert users_calls[0].kwargs.get('view') == 'line_presence'


def test_add_and_remove_lines_reassigns_line_to_new_user(initiator: Initiator):
    tenant_uuid = UUID('00000000-0000-4000-8000-000000000201')
    user_a = UUID('00000000-0000-4000-8000-000000000301')
    user_b = UUID('00000000-0000-4000-8000-000000000302')
    line_id = 5

    cached_line = mock.Mock(id=line_id, user_uuid=user_a, tenant_uuid=tenant_uuid)
    initiator._dao.line.list_.return_value = [cached_line]
    initiator._dao.user.list_uuids.return_value = {user_a, user_b}

    users = [
        {'uuid': str(user_a), 'tenant_uuid': str(tenant_uuid), 'lines': []},
        {
            'uuid': str(user_b),
            'tenant_uuid': str(tenant_uuid),
            'lines': [{'id': line_id}],
        },
    ]

    with mock.patch('wazo_chatd.plugins.presences.initiator.session_scope'):
        initiator._add_and_remove_lines(users)

    deleted_ids = set()
    for call in initiator._dao.line.delete_by_ids.call_args_list:
        (ids,) = call.args
        deleted_ids.update(ids)

    created_ids: set = set()
    for call in initiator._dao.line.create_all.call_args_list:
        (lines,) = call.args
        created_ids.update(line.id for line in lines)

    # The line is still desired (moved to user B), so it must not be silently
    # lost: kept/reassigned (not deleted) or deleted and recreated.
    assert line_id not in deleted_ids or line_id in created_ids


TENANT_KEPT = UUID('00000000-0000-4000-8000-000000000201')
TENANT_NEW = UUID('00000000-0000-4000-8000-000000000202')
TENANT_GONE = UUID('00000000-0000-4000-8000-000000000203')
USER_KEPT = UUID('00000000-0000-4000-8000-000000000301')
USER_NEW = UUID('00000000-0000-4000-8000-000000000302')
USER_GONE = UUID('00000000-0000-4000-8000-000000000303')
SESSION_KEPT = UUID('00000000-0000-4000-8000-000000000401')
SESSION_NEW = UUID('00000000-0000-4000-8000-000000000402')
SESSION_GONE = UUID('00000000-0000-4000-8000-000000000403')


def _only_arg(dao_method: mock.Mock) -> list:
    (call,) = dao_method.call_args_list
    (arg,) = call.args
    return list(arg)


@pytest.fixture
def no_db_session():
    with mock.patch('wazo_chatd.plugins.presences.initiator.session_scope'):
        yield


@pytest.mark.usefixtures('no_db_session')
class TestReconcileStringsFromClientsWithUuidCache:
    def test_tenants(self, initiator: Initiator):
        initiator._dao.tenant.list_.return_value = [
            mock.Mock(uuid=TENANT_KEPT),
            mock.Mock(uuid=TENANT_GONE),
        ]

        initiator.initiate_tenants(
            [{'uuid': str(TENANT_KEPT)}, {'uuid': str(TENANT_NEW)}]
        )

        created = _only_arg(initiator._dao.tenant.create_all)
        assert [tenant.uuid for tenant in created] == [TENANT_NEW]
        assert _only_arg(initiator._dao.tenant.delete_by_uuids) == [TENANT_GONE]

    def test_users(self, initiator: Initiator):
        initiator._dao.user.list_uuids_with_tenant_uuids.return_value = [
            (USER_KEPT, TENANT_KEPT),
            (USER_GONE, TENANT_KEPT),
        ]
        initiator._dao.tenant.list_uuids.return_value = {TENANT_KEPT}

        initiator._add_and_remove_users(
            [
                {'uuid': str(USER_KEPT), 'tenant_uuid': str(TENANT_KEPT)},
                {'uuid': str(USER_NEW), 'tenant_uuid': str(TENANT_NEW)},
            ]
        )

        tenants = _only_arg(initiator._dao.tenant.create_all)
        assert [tenant.uuid for tenant in tenants] == [TENANT_NEW]
        users = _only_arg(initiator._dao.user.create_all)
        assert [(user.uuid, user.tenant_uuid) for user in users] == [
            (USER_NEW, TENANT_NEW)
        ]
        assert _only_arg(initiator._dao.user.delete_by_uuids) == [USER_GONE]

    def test_lines(self, initiator: Initiator):
        initiator._dao.line.list_.return_value = [
            mock.Mock(id=1, user_uuid=USER_KEPT, tenant_uuid=TENANT_KEPT),
            mock.Mock(id=3, user_uuid=USER_GONE, tenant_uuid=TENANT_KEPT),
        ]
        initiator._dao.user.list_uuids.return_value = {USER_KEPT, USER_NEW}
        users = [
            {'uuid': str(USER_KEPT), 'tenant_uuid': str(TENANT_KEPT), 'lines': [{'id': 1}]},
            {'uuid': str(USER_NEW), 'tenant_uuid': str(TENANT_KEPT), 'lines': [{'id': 2}]},
        ]  # fmt: skip

        initiator._add_and_remove_lines(users)

        assert _only_arg(initiator._dao.line.delete_by_ids) == [3]
        lines = _only_arg(initiator._dao.line.create_all)
        assert [(line.id, line.user_uuid) for line in lines] == [(2, USER_NEW)]

    def test_dnd(self, initiator: Initiator):
        initiator._dao.user.list_dnd.return_value = {USER_KEPT: True, USER_NEW: False}
        services = {'dnd': {'enabled': True}}

        initiator._update_services_users(
            [
                {'uuid': str(USER_KEPT), 'services': services},
                {'uuid': str(USER_NEW), 'services': services},
            ]
        )

        assert _only_arg(initiator._dao.user.update_dnd) == [(USER_NEW, True)]

    def test_sessions(self, initiator: Initiator):
        initiator._dao.session.list_.return_value = [
            mock.Mock(uuid=SESSION_KEPT, user_uuid=USER_KEPT, tenant_uuid=TENANT_KEPT),
            mock.Mock(uuid=SESSION_GONE, user_uuid=USER_KEPT, tenant_uuid=TENANT_KEPT),
        ]
        initiator._dao.user.list_uuids.return_value = {USER_KEPT}

        initiator._add_and_remove_sessions(
            [
                {
                    'uuid': str(uuid),
                    'user_uuid': str(USER_KEPT),
                    'tenant_uuid': str(TENANT_KEPT),
                }
                for uuid in (SESSION_KEPT, SESSION_NEW)
            ]
        )

        sessions = _only_arg(initiator._dao.session.create_all)
        assert [(s.uuid, s.user_uuid) for s in sessions] == [(SESSION_NEW, USER_KEPT)]
        assert _only_arg(initiator._dao.session.delete_by_uuids) == [SESSION_GONE]

    def test_session_updates(self, initiator: Initiator):
        initiator._dao.session.list_.return_value = [
            mock.Mock(uuid=SESSION_KEPT, mobile=False),
            mock.Mock(uuid=SESSION_GONE, mobile=False),
        ]

        initiator._update_sessions([{'uuid': str(SESSION_KEPT), 'mobile': True}])

        updates = _only_arg(initiator._dao.session.update_all)
        assert updates == [{'uuid': SESSION_KEPT, 'mobile': True}]

    def test_refresh_tokens(self, initiator: Initiator):
        initiator._dao.refresh_token.list_.return_value = [
            mock.Mock(client_id='kept', user_uuid=USER_KEPT, tenant_uuid=TENANT_KEPT),
            mock.Mock(client_id='gone', user_uuid=USER_KEPT, tenant_uuid=TENANT_KEPT),
        ]
        initiator._dao.user.list_uuids.return_value = {USER_KEPT}

        initiator._add_and_remove_refresh_tokens(
            [
                {
                    'client_id': client_id,
                    'user_uuid': str(USER_KEPT),
                    'tenant_uuid': str(TENANT_KEPT),
                }
                for client_id in ('kept', 'new')
            ]
        )

        tokens = _only_arg(initiator._dao.refresh_token.create_all)
        assert [(t.client_id, t.user_uuid) for t in tokens] == [('new', USER_KEPT)]
        expired = _only_arg(initiator._dao.refresh_token.delete_by_keys)
        assert expired == [('gone', USER_KEPT)]

    def test_refresh_token_updates(self, initiator: Initiator):
        initiator._dao.refresh_token.list_.return_value = [
            mock.Mock(client_id='kept', user_uuid=USER_KEPT, mobile=False),
        ]

        initiator._update_refresh_tokens(
            [{'client_id': 'kept', 'user_uuid': str(USER_KEPT), 'mobile': True}]
        )

        updates = _only_arg(initiator._dao.refresh_token.update_all)
        assert updates == [
            {'client_id': 'kept', 'user_uuid': USER_KEPT, 'mobile': True}
        ]


@pytest.mark.usefixtures('no_db_session')
class TestDropAuthEntriesWithoutAValidUuid:
    invalid_values = (None, 'not-a-uuid')

    def test_sessions(self, initiator: Initiator, caplog):
        initiator._dao.session.list_.return_value = []
        initiator._dao.user.list_uuids.return_value = {USER_KEPT}
        valid = {
            'uuid': str(SESSION_NEW),
            'user_uuid': str(USER_KEPT),
            'tenant_uuid': str(TENANT_KEPT),
        }
        invalid = [{**valid, 'user_uuid': value} for value in self.invalid_values]

        with caplog.at_level('WARNING', logger='wazo_chatd'):
            initiator._add_and_remove_sessions([*invalid, valid])

        sessions = _only_arg(initiator._dao.session.create_all)
        assert [(s.uuid, s.user_uuid) for s in sessions] == [(SESSION_NEW, USER_KEPT)]
        assert len(caplog.records) == len(self.invalid_values)

    def test_session_updates(self, initiator: Initiator, caplog):
        initiator._dao.session.list_.return_value = [
            mock.Mock(uuid=SESSION_KEPT, mobile=False),
        ]
        sessions = [{'uuid': value, 'mobile': True} for value in self.invalid_values]

        with caplog.at_level('WARNING', logger='wazo_chatd'):
            initiator._update_sessions(
                [*sessions, {'uuid': str(SESSION_KEPT), 'mobile': True}]
            )

        updates = _only_arg(initiator._dao.session.update_all)
        assert updates == [{'uuid': SESSION_KEPT, 'mobile': True}]
        assert len(caplog.records) == len(self.invalid_values)

    def test_refresh_tokens(self, initiator: Initiator, caplog):
        initiator._dao.refresh_token.list_.return_value = []
        initiator._dao.user.list_uuids.return_value = {USER_KEPT}
        valid = {
            'client_id': 'new',
            'user_uuid': str(USER_KEPT),
            'tenant_uuid': str(TENANT_KEPT),
        }
        invalid = [{**valid, 'user_uuid': value} for value in self.invalid_values]

        with caplog.at_level('WARNING', logger='wazo_chatd'):
            initiator._add_and_remove_refresh_tokens([*invalid, valid])

        tokens = _only_arg(initiator._dao.refresh_token.create_all)
        assert [(t.client_id, t.user_uuid) for t in tokens] == [('new', USER_KEPT)]
        assert len(caplog.records) == len(self.invalid_values)

    def test_refresh_token_updates(self, initiator: Initiator, caplog):
        initiator._dao.refresh_token.list_.return_value = [
            mock.Mock(client_id='kept', user_uuid=USER_KEPT, mobile=False),
        ]
        tokens = [
            {'client_id': 'kept', 'user_uuid': value, 'mobile': True}
            for value in self.invalid_values
        ]

        with caplog.at_level('WARNING', logger='wazo_chatd'):
            initiator._update_refresh_tokens(
                [
                    *tokens,
                    {'client_id': 'kept', 'user_uuid': str(USER_KEPT), 'mobile': True},
                ]
            )

        updates = _only_arg(initiator._dao.refresh_token.update_all)
        assert updates == [
            {'client_id': 'kept', 'user_uuid': USER_KEPT, 'mobile': True}
        ]
        assert len(caplog.records) == len(self.invalid_values)

# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import unittest
from unittest.mock import Mock, patch
from uuid import UUID

import pytest
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import HTTPError

from wazo_chatd.database.models import UserIdentity
from wazo_chatd.exceptions import UnknownUserException
from wazo_chatd.plugin_helpers.tenant import make_uuid5
from wazo_chatd.plugins.connectors.exceptions import (
    AuthServiceUnavailableException,
    InvalidIdentityFormatException,
    UnknownBackendException,
)
from wazo_chatd.plugins.connectors.registry import ConnectorRegistry
from wazo_chatd.plugins.connectors.services import ConnectorService

TENANT_A = UUID('00000000-0000-4000-8000-000000001000')
USER_UUID = UUID('00000000-0000-4000-8000-000000001001')
IDENTITY_UUID = UUID('00000000-0000-4000-8000-000000001002')
UNREG_UUID = UUID('00000000-0000-4000-8000-000000001003')
USER_UUID_1 = UUID('00000000-0000-4000-8000-000000001004')
TENANT_UUID = UUID('00000000-0000-4000-8000-000000001005')
RESOLVED_UUID = UUID('00000000-0000-4000-8000-000000001006')
EXISTING_UUID = UUID('00000000-0000-4000-8000-000000001007')


BACKEND = 'test-backend'


def _make_identity(
    identity_uuid: UUID = IDENTITY_UUID,
    user_uuid: UUID = USER_UUID,
    tenant_uuid: UUID = TENANT_A,
    backend: str = BACKEND,
    identity: str = '+15551234',
) -> UserIdentity:
    obj = UserIdentity(
        user_uuid=user_uuid,
        tenant_uuid=tenant_uuid,
        backend=backend,
        identity=identity,
    )
    obj.uuid = identity_uuid  # type: ignore[assignment]
    return obj


class _StubConnector:
    backend = BACKEND
    supported_types = ('sms',)

    @classmethod
    def normalize_identity(cls, raw_identity: str) -> str:
        return raw_identity


def _build_service_with_stub_backend() -> ConnectorService:
    dao = Mock()
    registry = ConnectorRegistry()
    registry.register_backend(_StubConnector)  # type: ignore[arg-type]
    return ConnectorService(dao, registry, Mock(), Mock())


class TestConnectorServiceIdentityCRUD(unittest.TestCase):
    def _build_service(self) -> ConnectorService:
        return _build_service_with_stub_backend()

    def test_list_identities(self) -> None:
        service = self._build_service()
        identity = _make_identity()
        service._dao.user_identity.list_.return_value = [identity]

        result = service.list_identities([TENANT_A], USER_UUID)

        assert result == [identity]
        service._dao.user_identity.list_.assert_called_once_with(
            tenant_uuids=[TENANT_A], user_uuid=USER_UUID
        )

    def test_list_identities_default_returns_unregistered_backends(self) -> None:
        service = self._build_service()
        unregistered = _make_identity(
            identity_uuid=UNREG_UUID, backend='unregistered-backend'
        )
        registered = _make_identity()
        service._dao.user_identity.list_.return_value = [
            unregistered,
            registered,
        ]

        result = service.list_identities([TENANT_A], USER_UUID)

        assert result == [unregistered, registered]

    def test_list_identities_only_registered_filters_unregistered_backends(
        self,
    ) -> None:
        service = self._build_service()
        unregistered = _make_identity(
            identity_uuid=UNREG_UUID, backend='unregistered-backend'
        )
        registered = _make_identity()
        service._dao.user_identity.list_.return_value = [
            unregistered,
            registered,
        ]

        result = service.list_identities([TENANT_A], USER_UUID, only_registered=True)

        assert result == [registered]

    def test_get_identity(self) -> None:
        service = self._build_service()
        identity = _make_identity()
        service._dao.user_identity.get.return_value = identity

        result = service.get_identity([TENANT_A], IDENTITY_UUID, user_uuid=USER_UUID)

        assert result is identity

    def test_create_identity(self) -> None:
        service = self._build_service()
        identity = _make_identity()
        service._dao.user_identity.create.return_value = identity

        result = service.create_identity(identity)

        assert result is identity
        service._dao.user_identity.create.assert_called_once_with(identity)

    def test_update_identity(self) -> None:
        service = self._build_service()
        identity = _make_identity()

        result = service.update_identity(identity)

        assert result is identity
        service._dao.user_identity.update.assert_called_once_with(identity)

    def test_create_identity_normalizes_value(self) -> None:
        service = self._build_service()
        identity = _make_identity(identity='  +15551234  ')
        service._dao.user_identity.create.return_value = identity

        with patch.object(
            _StubConnector, 'normalize_identity', return_value='+15551234'
        ):
            service.create_identity(identity)

        assert identity.identity == '+15551234'

    def test_create_identity_invalid_format_raises(self) -> None:
        service = self._build_service()
        identity = _make_identity(identity='not-valid')

        with patch.object(
            _StubConnector, 'normalize_identity', side_effect=ValueError('bad format')
        ):
            with pytest.raises(InvalidIdentityFormatException):
                service.create_identity(identity)

    def test_create_identity_unknown_backend_raises(self) -> None:
        service = self._build_service()
        identity = _make_identity(backend='nonexistent')

        with pytest.raises(UnknownBackendException):
            service.create_identity(identity)

    def test_update_identity_normalizes_value(self) -> None:
        service = self._build_service()
        identity = _make_identity(identity='  +15551234  ')

        with patch.object(
            _StubConnector, 'normalize_identity', return_value='+15551234'
        ):
            service.update_identity(identity)

        assert identity.identity == '+15551234'

    def test_delete_identity(self) -> None:
        service = self._build_service()
        identity = _make_identity()

        service.delete_identity(identity)

        service._dao.user_identity.delete.assert_called_once_with(identity)


class TestConnectorServiceGetUserTenantUuid(unittest.TestCase):
    def _build_service(self) -> ConnectorService:
        dao = Mock()
        dao.user.get.side_effect = UnknownUserException(USER_UUID)
        registry = ConnectorRegistry()
        return ConnectorService(dao, registry, Mock(), Mock())

    def _http_error(self, status: int) -> HTTPError:
        response = Mock(status_code=status)
        return HTTPError(response=response)

    def test_auth_string_tenant_is_returned_as_uuid(self) -> None:
        service = self._build_service()
        service._auth_client.users.get.return_value = {'tenant_uuid': str(TENANT_A)}

        tenant_uuid = service.get_user_tenant_uuid([TENANT_A], USER_UUID)

        assert tenant_uuid == TENANT_A
        assert type(tenant_uuid) is UUID
        service._auth_client.users.get.assert_called_once_with(str(USER_UUID))

    def test_a_malformed_auth_tenant_is_logged_and_raises_unknown_user(self) -> None:
        for user_data, tenant in (
            ({'tenant_uuid': 'not-a-uuid'}, 'not-a-uuid'),
            ({'tenant_uuid': ''}, ''),
            ({'tenant_uuid': None}, None),
            ({'tenant_uuid': 42}, 42),
            ({}, None),
            ([], None),
            (None, None),
        ):
            with self.subTest(user_data=user_data):
                service = self._build_service()
                service._auth_client.users.get.return_value = user_data

                with (
                    self.assertLogs('wazo_chatd', level='DEBUG') as logs,
                    pytest.raises(UnknownUserException),
                ):
                    service.get_user_tenant_uuid([TENANT_A], USER_UUID)

                assert logs.output[-1] == (
                    'WARNING:wazo_chatd.plugin_helpers.uuids:'
                    f'Dropping the tenant of user {USER_UUID} from wazo-auth: '
                    f'{tenant!r} is not a uuid'
                )
                service._dao.user_identity.ensure_tenant_and_user_exist.assert_not_called()

    def test_404_from_auth_raises_unknown_user(self) -> None:
        service = self._build_service()
        service._auth_client.users.get.side_effect = self._http_error(404)

        with pytest.raises(UnknownUserException):
            service.get_user_tenant_uuid([TENANT_A], USER_UUID)

    def test_500_from_auth_raises_auth_unavailable(self) -> None:
        service = self._build_service()
        service._auth_client.users.get.side_effect = self._http_error(500)

        with pytest.raises(AuthServiceUnavailableException):
            service.get_user_tenant_uuid([TENANT_A], USER_UUID)

    def test_401_from_auth_raises_auth_unavailable(self) -> None:
        service = self._build_service()
        service._auth_client.users.get.side_effect = self._http_error(401)

        with pytest.raises(AuthServiceUnavailableException):
            service.get_user_tenant_uuid([TENANT_A], USER_UUID)

    def test_connection_error_raises_auth_unavailable(self) -> None:
        service = self._build_service()
        service._auth_client.users.get.side_effect = RequestsConnectionError()

        with pytest.raises(AuthServiceUnavailableException):
            service.get_user_tenant_uuid([TENANT_A], USER_UUID)


class TestConnectorServiceResolveRoomParticipants(unittest.TestCase):
    def _build_service(self) -> ConnectorService:
        return _build_service_with_stub_backend()

    def test_uuid_only_participant_unchanged(self) -> None:
        service = self._build_service()
        body = {'users': [{'uuid': USER_UUID_1}]}

        service.resolve_room_participants(body, TENANT_UUID)

        assert body['users'] == [{'uuid': USER_UUID_1}]

    def test_identity_resolved_to_wazo_user(self) -> None:
        service = self._build_service()
        wazo_user = Mock(uuid=RESOLVED_UUID)
        service._dao.user_identity.resolve_users_by_identities.return_value = {
            '+15551234': wazo_user
        }
        body = {'users': [{'identity': '+15551234'}]}

        service.resolve_room_participants(body, TENANT_UUID)

        assert body['users'] == [{'uuid': RESOLVED_UUID}]

    def test_identity_not_resolved_gets_uuid5(self) -> None:
        service = self._build_service()
        service._dao.user_identity.resolve_users_by_identities.return_value = {}
        body = {'users': [{'identity': '+15559876'}]}

        service.resolve_room_participants(body, TENANT_UUID)

        expected_uuid = make_uuid5(TENANT_UUID, '+15559876')
        assert body['users'] == [{'uuid': expected_uuid, 'identity': '+15559876'}]

    def test_mixed_participants(self) -> None:
        service = self._build_service()
        wazo_user = Mock(uuid=RESOLVED_UUID)
        service._dao.user_identity.resolve_users_by_identities.return_value = {
            '+15551234': wazo_user
        }
        body = {
            'users': [
                {'uuid': str(EXISTING_UUID)},
                {'identity': '+15551234'},
                {'identity': '+15559876'},
            ]
        }

        service.resolve_room_participants(body, TENANT_UUID)

        assert body['users'][0] == {'uuid': str(EXISTING_UUID)}
        assert body['users'][1] == {'uuid': RESOLVED_UUID}
        assert 'identity' not in body['users'][1]
        assert body['users'][2]['uuid'] is not None
        assert body['users'][2]['identity'] == '+15559876'

    def test_no_users_key_does_nothing(self) -> None:
        service = self._build_service()
        body: dict = {}

        service.resolve_room_participants(body, TENANT_UUID)

        assert body == {}

    def test_resolution_scoped_to_requester_tenant(self) -> None:
        service = self._build_service()
        service._dao.user_identity.resolve_users_by_identities.return_value = {}
        body = {'users': [{'identity': '+15559876'}]}

        service.resolve_room_participants(body, TENANT_UUID)

        service._dao.user_identity.resolve_users_by_identities.assert_called_once_with(
            {'+15559876'}, tenant_uuid=TENANT_UUID
        )

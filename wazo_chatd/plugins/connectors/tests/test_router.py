# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import json
import unittest
import uuid
from typing import ClassVar
from unittest.mock import Mock
from uuid import UUID

import pytest

from wazo_chatd.plugin_helpers.dependencies import MessageContext
from wazo_chatd.plugins.connectors.exceptions import (
    AuthServiceUnavailableException,
    BackendNotConfiguredException,
    ConnectorAuthException,
    ConnectorIdentitiesNotSupportedException,
    ConnectorIdentitiesUnavailableException,
    ConnectorParseError,
    ConnectorTransientError,
    MessageIdentityRequiredException,
    NoSuchConnectorException,
)
from wazo_chatd.plugins.connectors.registry import ConnectorRegistry
from wazo_chatd.plugins.connectors.router import ConnectorRouter
from wazo_chatd.plugins.connectors.types import (
    BackendIdentity,
    InboundMessage,
    StatusUpdate,
    TransportData,
    WebhookData,
)

USER_UUID = UUID('00000000-0000-4000-8000-000000001000')
TENANT_UUID = UUID('00000000-0000-4000-8000-000000001001')
EXT_UUID = UUID('00000000-0000-4000-8000-000000001002')


class _SmsConnector:
    backend: ClassVar[str] = 'sms_backend'
    supported_types: ClassVar[tuple[str, ...]] = ('sms', 'mms')

    @classmethod
    def normalize_identity(cls, raw_identity: str) -> str:
        if raw_identity.startswith('+'):
            return raw_identity
        raise ValueError(f'Not a phone number: {raw_identity}')

    @classmethod
    def can_handle(cls, data: TransportData) -> bool:
        return True

    @classmethod
    def on_event(cls, data: TransportData) -> InboundMessage | StatusUpdate | None:
        match data:
            case WebhookData(body=body) if body.get('Body'):
                return InboundMessage(
                    sender=body.get('From', ''),
                    recipient=body.get('To', ''),
                    body=body['Body'],
                    backend=cls.backend,
                    message_type='sms',
                    external_id=body.get('MessageSid', ''),
                )
            case _:
                return None


class _EmailConnector:
    backend: ClassVar[str] = 'email_backend'
    supported_types: ClassVar[tuple[str, ...]] = ('email',)

    @classmethod
    def normalize_identity(cls, raw_identity: str) -> str:
        if '@' in raw_identity:
            return raw_identity.lower()
        raise ValueError(f'Not an email: {raw_identity}')

    @classmethod
    def can_handle(cls, data: TransportData) -> bool:
        match data:
            case WebhookData(body=body):
                return 'X-Mailgun-Signature' in body
            case _:
                return False

    @classmethod
    def on_event(cls, data: TransportData) -> InboundMessage | StatusUpdate | None:
        return None


def _make_room_user(
    uuid: UUID = USER_UUID,
    identity: str | None = None,
) -> Mock:
    user = Mock()
    user.uuid = uuid
    user.identity = identity
    return user


def _make_room(users: list[Mock] | None = None) -> Mock:
    room = Mock()
    room.users = users or []
    return room


def _build_registry() -> ConnectorRegistry:
    registry = ConnectorRegistry()
    registry.register_backend(_SmsConnector)  # type: ignore[arg-type]
    registry.register_backend(_EmailConnector)  # type: ignore[arg-type]
    return registry


def _build_router(
    config: dict | None = None,
    registry: ConnectorRegistry | None = None,
    service: Mock | None = None,
    auth_client: Mock | None = None,
    dao: Mock | None = None,
) -> ConnectorRouter:
    with unittest.mock.patch('wazo_chatd.plugins.connectors.router.DeliveryRunner'):
        return ConnectorRouter(
            config=config or {},
            registry=registry if registry is not None else _build_registry(),
            service=service or Mock(),
            auth_client=auth_client or Mock(),
            dao=dao or Mock(),
        )


class TestConnectorRouterDispatchWebhook(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = ConnectorRegistry()
        self.dao = Mock()
        self.dao.user_identity.find_tenant_by_identity.return_value = TENANT_UUID
        self.dao.room.find_tenant_by_external_id.return_value = TENANT_UUID
        self.router = _build_router(registry=self.registry, dao=self.dao)
        instance = Mock()
        instance.verify_signature.return_value = True
        self.router._store = Mock()
        self.router._store.find.return_value = instance
        self.manager = self.router._delivery_runner = Mock()

    def test_dispatch_enqueues_inbound_message(self) -> None:
        self.registry.register_backend(_SmsConnector)  # type: ignore[arg-type]
        data = WebhookData(
            body={'From': '+15559876', 'Body': 'hello', 'MessageSid': 'msg-123'}
        )

        self.router.dispatch_webhook(data, backend='sms_backend')

        self.manager.enqueue_message.assert_called_once()
        result = self.manager.enqueue_message.call_args[0][0]
        assert isinstance(result, InboundMessage)
        assert result.body == 'hello'

    def test_dispatch_without_backend_hint(self) -> None:
        self.registry.register_backend(_SmsConnector)  # type: ignore[arg-type]
        data = WebhookData(
            body={'From': '+15559876', 'Body': 'hi', 'MessageSid': 'msg-1'}
        )

        self.router.dispatch_webhook(data)

        self.manager.enqueue_message.assert_called_once()

    def test_dispatch_skips_connector_that_cannot_handle(self) -> None:
        self.registry.register_backend(_EmailConnector)  # type: ignore[arg-type]
        self.registry.register_backend(_SmsConnector)  # type: ignore[arg-type]
        data = WebhookData(
            body={'From': '+15559876', 'Body': 'hello', 'MessageSid': 'msg-1'}
        )

        self.router.dispatch_webhook(data)

        self.manager.enqueue_message.assert_called_once()
        result = self.manager.enqueue_message.call_args[0][0]
        assert result.backend == 'sms_backend'

    def test_dispatch_skips_buggy_can_handle_and_tries_next(self) -> None:
        class _BuggyConnector:
            backend: ClassVar[str] = 'buggy'
            supported_types: ClassVar[tuple[str, ...]] = ('sms',)

            @classmethod
            def normalize_identity(cls, raw_identity: str) -> str:
                return raw_identity

            @classmethod
            def can_handle(cls, data: TransportData) -> bool:
                raise RuntimeError('backend explodes')

            @classmethod
            def on_event(
                cls, data: TransportData
            ) -> InboundMessage | StatusUpdate | None:
                return None

        self.registry.register_backend(_BuggyConnector)  # type: ignore[arg-type]
        self.registry.register_backend(_SmsConnector)  # type: ignore[arg-type]
        data = WebhookData(
            body={'From': '+15559876', 'Body': 'hello', 'MessageSid': 'msg-1'}
        )

        self.router.dispatch_webhook(data)

        self.manager.enqueue_message.assert_called_once()
        result = self.manager.enqueue_message.call_args[0][0]
        assert result.backend == 'sms_backend'

    def test_dispatch_skips_none_events(self) -> None:
        self.registry.register_backend(_SmsConnector)  # type: ignore[arg-type]
        data = WebhookData(body={'no_body_or_status': True})

        with pytest.raises(ConnectorParseError):
            self.router.dispatch_webhook(data)

        self.manager.enqueue_message.assert_not_called()

    def test_dispatch_no_backends_raises(self) -> None:
        with pytest.raises(ConnectorParseError):
            self.router.dispatch_webhook(WebhookData(body={}))

    def test_dispatch_unknown_backend_hint_raises(self) -> None:
        self.registry.register_backend(_SmsConnector)  # type: ignore[arg-type]
        data = WebhookData(
            body={'From': '+15559876', 'Body': 'hello', 'MessageSid': 'msg-1'}
        )

        with pytest.raises(ConnectorParseError):
            self.router.dispatch_webhook(data, backend='vonage')

        self.manager.enqueue_message.assert_not_called()

    def test_dispatch_hint_restricts_to_that_backend(self) -> None:
        self.registry.register_backend(_SmsConnector)  # type: ignore[arg-type]
        self.registry.register_backend(_EmailConnector)  # type: ignore[arg-type]
        data = WebhookData(
            body={'From': '+15559876', 'Body': 'hello', 'MessageSid': 'msg-1'}
        )

        self.router.dispatch_webhook(data, backend='sms_backend')

        result = self.manager.enqueue_message.call_args[0][0]
        assert result.backend == 'sms_backend'


class TestConnectorRouterWebhookVerify(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = ConnectorRegistry()
        self.registry.register_backend(_SmsConnector)  # type: ignore[arg-type]
        self.dao = Mock()
        self.dao.user_identity.find_tenant_by_identity.return_value = TENANT_UUID
        self.dao.room.find_tenant_by_external_id.return_value = TENANT_UUID

        self.instance = Mock()
        self.instance.verifies_signatures = True
        self.instance.verify_signature.return_value = True

        self.router = _build_router(registry=self.registry, dao=self.dao)
        self.router._store = Mock()
        self.router._store.get.return_value = self.instance
        self.manager = self.router._delivery_runner = Mock()

    def _webhook(self) -> WebhookData:
        return WebhookData(
            body={'From': '+15559876', 'Body': 'hello', 'MessageSid': 'msg-1'}
        )

    def test_valid_signature_resolves_tenant_by_recipient_and_enqueues(self) -> None:
        data = WebhookData(
            body={
                'From': '+15559876',
                'To': '+15551234',
                'Body': 'hi',
                'MessageSid': 'msg-1',
            }
        )

        self.router.dispatch_webhook(data, backend='sms_backend')

        self.dao.user_identity.find_tenant_by_identity.assert_called_once_with(
            '+15551234', 'sms_backend'
        )
        self.router._store.get.assert_called_once_with('sms_backend', TENANT_UUID)
        self.instance.verify_signature.assert_called_once_with(data)
        self.manager.enqueue_message.assert_called_once()

    def test_invalid_signature_raises_401_and_skips_enqueue(self) -> None:
        self.instance.verify_signature.return_value = False

        with pytest.raises(ConnectorAuthException):
            self.router.dispatch_webhook(self._webhook(), backend='sms_backend')

        self.manager.enqueue_message.assert_not_called()

    def test_unknown_recipient_raises_parse_error(self) -> None:
        self.dao.user_identity.find_tenant_by_identity.return_value = None

        with pytest.raises(ConnectorParseError):
            self.router.dispatch_webhook(self._webhook(), backend='sms_backend')

        self.manager.enqueue_message.assert_not_called()

    def test_unknown_backend_raises_parse_error(self) -> None:
        self.router._store.get.side_effect = BackendNotConfiguredException(
            'sms_backend', TENANT_UUID
        )

        with pytest.raises(ConnectorParseError):
            self.router.dispatch_webhook(self._webhook(), backend='sms_backend')

        self.manager.enqueue_message.assert_not_called()

    def test_auth_unavailable_raises_transient_error(self) -> None:
        self.router._store.get.side_effect = AuthServiceUnavailableException()

        with pytest.raises(ConnectorTransientError):
            self.router.dispatch_webhook(self._webhook(), backend='sms_backend')

        self.manager.enqueue_message.assert_not_called()

    def test_verifies_signatures_false_skips_check(self) -> None:
        instance = Mock()
        instance.verifies_signatures = False
        self.router._store.get.return_value = instance

        self.router.dispatch_webhook(self._webhook(), backend='sms_backend')

        instance.verify_signature.assert_not_called()
        self.manager.enqueue_message.assert_called_once()


class TestConnectorRouterValidateOutbound(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = _build_registry()
        self.service = Mock()
        self.router = _build_router(registry=self.registry, service=self.service)

    def test_internal_room_without_sender_identity_uuid_passes(self) -> None:
        room = _make_room([_make_room_user('user-a'), _make_room_user('user-b')])
        ctx = MessageContext(room, Mock(), sender_identity_uuid=None)

        self.router.prepare_outbound(ctx)

        self.service.validate_identity_reachability.assert_not_called()

    def test_external_room_without_sender_identity_uuid_raises_409(self) -> None:
        room = _make_room(
            [
                _make_room_user('user-a'),
                _make_room_user(EXT_UUID, identity='+15559876'),
            ]
        )
        ctx = MessageContext(room, Mock(), sender_identity_uuid=None)

        with pytest.raises(MessageIdentityRequiredException):
            self.router.prepare_outbound(ctx)

    def test_sender_identity_uuid_validates_and_prepares_delivery(self) -> None:
        room = _make_room([_make_room_user('user-a'), _make_room_user('user-b')])
        identity_uuid = uuid.uuid4()
        identity = Mock()
        self.service.validate_identity_reachability.return_value = identity
        message = Mock(user_uuid='user-a')
        ctx = MessageContext(room, message, sender_identity_uuid=identity_uuid)

        self.router.prepare_outbound(ctx)

        self.service.validate_identity_reachability.assert_called_once_with(
            room, 'user-a', identity_uuid
        )
        self.service.prepare_outbound_delivery.assert_called_once_with(
            room, message, identity
        )
        assert ctx.resolved_sender_identity is identity


class TestConnectorRouterValidateRoomCreation(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = _build_registry()
        self.service = Mock()
        self.router = _build_router(registry=self.registry, service=self.service)

    def test_delegates_to_service(self) -> None:
        room = _make_room([_make_room_user('user-a'), _make_room_user('user-b')])

        self.router.validate_room_creation(room)

        self.service.validate_room_reachability.assert_called_once_with(room)


class TestConnectorRouterListConnectors(unittest.TestCase):
    def setUp(self) -> None:
        self.router = _build_router(registry=_build_registry())
        self.router._store = Mock()

    def test_batch_find_called_with_all_uncached_pairs(self) -> None:
        self.router._store.peek.return_value = None

        self.router.list_connectors(TENANT_UUID)

        self.router._store.batch_find.assert_called_once()
        pairs = self.router._store.batch_find.call_args[0][0]
        assert set(pairs) == {
            (TENANT_UUID, 'sms_backend'),
            (TENANT_UUID, 'email_backend'),
        }

    def test_all_cached_skips_batch_and_reports_configured(self) -> None:
        self.router._store.peek.return_value = Mock()

        result = self.router.list_connectors(TENANT_UUID)

        self.router._store.batch_find.assert_not_called()
        assert all(item['configured'] for item in result)

    def test_includes_backend_mode(self) -> None:
        registry = ConnectorRegistry()
        registry.register_backend(_SmsConnector, mode='poll')  # type: ignore[arg-type]
        registry.register_backend(_EmailConnector)  # type: ignore[arg-type]
        router = _build_router(registry=registry)
        router._store = Mock()
        router._store.peek.return_value = Mock()

        result = router.list_connectors(TENANT_UUID)

        modes = {item['name']: item['mode'] for item in result}
        assert modes == {'sms_backend': 'poll', 'email_backend': 'webhook'}

    def test_returns_configured_false_when_peek_returns_none(self) -> None:
        self.router._store.peek.return_value = None

        result = self.router.list_connectors(TENANT_UUID)

        assert not any(item['configured'] for item in result)

    def test_none_scope_backend_reports_configured_true(self) -> None:
        class _ZeroConfigConnector:
            backend: ClassVar[str] = 'zero_cfg'
            supported_types: ClassVar[tuple[str, ...]] = ('internal',)
            auth_scope: ClassVar[str] = 'none'
            auth_schema: ClassVar[tuple] = ()

        self.router._registry.register_backend(_ZeroConfigConnector)  # type: ignore[arg-type]
        self.router._store.peek.return_value = None

        result = self.router.list_connectors(TENANT_UUID)

        zero = next(item for item in result if item['name'] == 'zero_cfg')
        assert zero['configured'] is True

    def test_none_scope_backend_skipped_from_batch_find(self) -> None:
        class _ZeroConfigConnector:
            backend: ClassVar[str] = 'zero_cfg'
            supported_types: ClassVar[tuple[str, ...]] = ('internal',)
            auth_scope: ClassVar[str] = 'none'
            auth_schema: ClassVar[tuple] = ()

        self.router._registry.register_backend(_ZeroConfigConnector)  # type: ignore[arg-type]
        self.router._store.peek.return_value = None

        self.router.list_connectors(TENANT_UUID)

        pairs = self.router._store.batch_find.call_args[0][0]
        assert (TENANT_UUID, 'zero_cfg') not in pairs


class TestConnectorRouterGetAuthSchema(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = _build_registry()
        self.router = _build_router(registry=self.registry)

    def test_returns_body_and_etag_from_registry(self) -> None:
        body, etag = self.router.get_auth_schema('sms_backend')

        assert json.loads(body) == {'scope': 'tenant', 'fields': []}
        assert etag

    def test_unknown_backend_raises(self) -> None:
        with pytest.raises(NoSuchConnectorException):
            self.router.get_auth_schema('nonexistent')


class TestConnectorRouterValidateTenantBackend(unittest.TestCase):
    def setUp(self) -> None:
        self.router = _build_router()
        self.router._store = Mock()

    def test_delegates_to_store_get(self) -> None:
        self.router.validate_tenant_backend(TENANT_UUID, 'sms_backend')

        self.router._store.get.assert_called_once_with('sms_backend', TENANT_UUID)

    def test_propagates_get_exceptions(self) -> None:
        self.router._store.get.side_effect = RuntimeError('boom')

        with self.assertRaises(RuntimeError):
            self.router.validate_tenant_backend(TENANT_UUID, 'sms_backend')


class TestConnectorRouterReconcileAfterCreate(unittest.TestCase):
    def setUp(self) -> None:
        self.dao = Mock()
        self.router = _build_router(dao=self.dao)
        self.router._store = Mock()
        self.router._listener_runner = Mock()

    def test_does_not_query_for_remaining_identities(self) -> None:
        self.router.reconcile_after_create()

        self.dao.user_identity.has_identities_for_backend.assert_not_called()
        self.router._store.peek.assert_not_called()
        self.router._store.drop.assert_not_called()

    def test_resyncs_pollers_and_listeners(self) -> None:
        self.router.reconcile_after_create()

        self.router._delivery_runner.resync_pollers.assert_called_once()
        self.router._listener_runner.resync.assert_called_once()


class TestConnectorRouterReconcileAfterDelete(unittest.TestCase):
    def setUp(self) -> None:
        self.dao = Mock()
        self.router = _build_router(dao=self.dao)
        self.router._store = Mock()
        self.router._listener_runner = Mock()

    def test_drops_when_no_identity_and_store_has_entry(self) -> None:
        self.dao.user_identity.has_identities_for_backend.return_value = False
        self.router._store.peek.return_value = Mock()

        self.router.reconcile_after_delete(TENANT_UUID, 'sms_backend')

        self.router._store.drop.assert_called_once_with('sms_backend', TENANT_UUID)

    def test_noop_when_no_identity_and_store_empty(self) -> None:
        self.dao.user_identity.has_identities_for_backend.return_value = False
        self.router._store.peek.return_value = None

        self.router.reconcile_after_delete(TENANT_UUID, 'sms_backend')

        self.router._store.drop.assert_not_called()

    def test_noop_when_identity_exists(self) -> None:
        self.dao.user_identity.has_identities_for_backend.return_value = True
        self.router._store.peek.return_value = Mock()

        self.router.reconcile_after_delete(TENANT_UUID, 'sms_backend')

        self.router._store.drop.assert_not_called()

    def test_always_resyncs_pollers_and_listeners(self) -> None:
        self.dao.user_identity.has_identities_for_backend.return_value = False
        self.router._store.peek.return_value = None

        self.router.reconcile_after_delete(TENANT_UUID, 'sms_backend')

        self.router._delivery_runner.resync_pollers.assert_called_once()
        self.router._listener_runner.resync.assert_called_once()


class TestConnectorRouterInvalidateBackendCache(unittest.TestCase):
    def setUp(self) -> None:
        self.router = _build_router()
        self.router._store = Mock()
        self.router._listener_runner = Mock()

    def test_drops_and_resyncs_when_cached(self) -> None:
        self.router._store.peek.return_value = Mock()

        self.router.invalidate_backend_cache(TENANT_UUID, 'sms_backend')

        self.router._store.drop.assert_called_once_with('sms_backend', TENANT_UUID)
        self.router._delivery_runner.resync_pollers.assert_called_once()
        self.router._listener_runner.resync.assert_called_once()

    def test_noop_when_not_cached(self) -> None:
        self.router._store.peek.return_value = None

        self.router.invalidate_backend_cache(TENANT_UUID, 'sms_backend')

        self.router._store.drop.assert_not_called()
        self.router._delivery_runner.resync_pollers.assert_not_called()
        self.router._listener_runner.resync.assert_not_called()


class TestConnectorRouterEmptyRegistry(unittest.TestCase):
    def test_empty_registry_skips_runner_construction(self) -> None:
        with (
            unittest.mock.patch(
                'wazo_chatd.plugins.connectors.router.DeliveryRunner'
            ) as delivery_mock,
            unittest.mock.patch(
                'wazo_chatd.plugins.connectors.router.ListenerRunner'
            ) as listener_mock,
        ):
            router = ConnectorRouter(
                config={},
                registry=ConnectorRegistry(),
                service=Mock(),
                auth_client=Mock(),
                dao=Mock(),
            )

            delivery_mock.assert_not_called()
            listener_mock.assert_not_called()
            assert router._delivery_runner is router._listener_runner

    def test_empty_registry_lifecycle_methods_do_not_raise(self) -> None:
        router = _build_router(registry=ConnectorRegistry())

        router.start()
        router.stop()
        router.reconcile_after_create()
        router.reconcile_after_delete(TENANT_UUID, 'sms_backend')

    def test_empty_registry_provide_status_reports_ok(self) -> None:
        router = _build_router(registry=ConnectorRegistry())
        router._store = Mock()
        router._store.__len__ = Mock(return_value=0)

        status: dict = {}
        router.provide_status(status)

        assert status['connectors']['status'] == 'ok'
        assert status['connectors']['in_flight'] == 0
        assert status['connectors']['backends_registered'] == 0

    def test_non_empty_registry_constructs_runners(self) -> None:
        with (
            unittest.mock.patch(
                'wazo_chatd.plugins.connectors.router.DeliveryRunner'
            ) as delivery_mock,
            unittest.mock.patch(
                'wazo_chatd.plugins.connectors.router.ListenerRunner'
            ) as listener_mock,
        ):
            router = ConnectorRouter(
                config={},
                registry=_build_registry(),
                service=Mock(),
                auth_client=Mock(),
                dao=Mock(),
            )

            delivery_mock.assert_called_once()
            listener_mock.assert_called_once()
            assert router._delivery_runner is not router._listener_runner


class TestConnectorRouterListConnectorIdentities(unittest.TestCase):
    def setUp(self) -> None:
        self.dao = Mock()
        self.dao.user_identity.list_.return_value = []
        self.router = _build_router(dao=self.dao)
        self.router._store = Mock()

    def test_unknown_backend_raises_no_such_connector(self) -> None:
        with pytest.raises(NoSuchConnectorException):
            self.router.list_connector_identities(TENANT_UUID, 'nonexistent')

    def test_backend_missing_list_method_raises_identities_not_supported(self) -> None:
        class _MinimalConnector:
            backend = 'sms_backend'

        self.router._store.get.return_value = _MinimalConnector()

        with pytest.raises(ConnectorIdentitiesNotSupportedException):
            self.router.list_connector_identities(TENANT_UUID, 'sms_backend')

    def test_backend_raising_not_implemented_raises_identities_not_supported(
        self,
    ) -> None:
        connector = Mock()
        connector.list_backend_identities.side_effect = NotImplementedError()
        self.router._store.get.return_value = connector

        with pytest.raises(ConnectorIdentitiesNotSupportedException):
            self.router.list_connector_identities(TENANT_UUID, 'sms_backend')

    def test_backend_raising_unexpected_error_raises_identities_unavailable(
        self,
    ) -> None:
        connector = Mock()
        connector.list_backend_identities.side_effect = RuntimeError('backend down')
        self.router._store.get.return_value = connector

        with pytest.raises(ConnectorIdentitiesUnavailableException):
            self.router.list_connector_identities(TENANT_UUID, 'sms_backend')

    def test_tenant_without_external_config_propagates_backend_not_configured(
        self,
    ) -> None:
        self.router._store.get.side_effect = BackendNotConfiguredException(
            'sms_backend', TENANT_UUID
        )

        with pytest.raises(BackendNotConfiguredException):
            self.router.list_connector_identities(TENANT_UUID, 'sms_backend')

    def test_returns_backend_identities_with_null_binding_when_unbound(self) -> None:
        connector = Mock()
        connector.supported_types = ('sms',)
        connector.list_backend_identities.return_value = [
            BackendIdentity(identity='+15551234', capabilities=('sms', 'voice')),
        ]
        self.router._store.get.return_value = connector

        result = self.router.list_connector_identities(TENANT_UUID, 'sms_backend')

        assert result == [
            {'identity': '+15551234', 'capabilities': ['sms'], 'binding': None},
        ]

    def test_returns_backend_identities_with_binding_when_bound(self) -> None:
        connector = Mock()
        connector.supported_types = ('sms',)
        connector.list_backend_identities.return_value = [
            BackendIdentity(identity='+15551234', capabilities=('sms',)),
            BackendIdentity(identity='+15555678', capabilities=('sms',)),
        ]
        self.router._store.get.return_value = connector

        bound = Mock()
        bound.identity = '+15551234'
        bound.uuid = uuid.UUID('00000000-0000-0000-0000-000000000001')
        bound.user_uuid = uuid.UUID('00000000-0000-0000-0000-000000000002')
        self.dao.user_identity.list_.return_value = [bound]

        result = self.router.list_connector_identities(TENANT_UUID, 'sms_backend')

        assert result == [
            {
                'identity': '+15551234',
                'capabilities': ['sms'],
                'binding': {
                    'identity_uuid': str(bound.uuid),
                    'user_uuid': str(bound.user_uuid),
                },
            },
            {'identity': '+15555678', 'capabilities': ['sms'], 'binding': None},
        ]

    def test_drops_identities_with_no_supported_capabilities(self) -> None:
        connector = Mock()
        connector.supported_types = ('sms',)
        connector.list_backend_identities.return_value = [
            BackendIdentity(identity='+15551234', capabilities=('sms',)),
            BackendIdentity(identity='+15555678', capabilities=('voice',)),
        ]
        self.router._store.get.return_value = connector

        result = self.router.list_connector_identities(TENANT_UUID, 'sms_backend')

        assert result == [
            {'identity': '+15551234', 'capabilities': ['sms'], 'binding': None},
        ]

    def test_binding_query_scoped_to_tenant_and_backend(self) -> None:
        connector = Mock()
        connector.supported_types = ('sms',)
        connector.list_backend_identities.return_value = []
        self.router._store.get.return_value = connector

        self.router.list_connector_identities(TENANT_UUID, 'sms_backend')

        self.dao.user_identity.list_.assert_called_once_with(
            tenant_uuids=[TENANT_UUID], backends=['sms_backend']
        )

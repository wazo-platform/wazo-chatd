# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import time
import unittest
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from typing import Any, ClassVar
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from sqlalchemy.exc import OperationalError

from wazo_chatd.database.async_helpers import _current_session
from wazo_chatd.database.delivery import DeliveryStatus
from wazo_chatd.database.models import DeliveryRecord
from wazo_chatd.exceptions import DuplicateExternalIdException
from wazo_chatd.plugin_helpers.tenant import make_uuid5
from wazo_chatd.plugins.connectors.exceptions import (
    ConnectorRateLimited,
    ConnectorSendError,
)
from wazo_chatd.plugins.connectors.executor import (
    INBOUND_RETRY_DELAYS,
    OUTBOUND_MAX_RETRIES,
    OUTBOUND_RETRY_DELAYS,
    DeliveryExecutor,
)
from wazo_chatd.plugins.connectors.helpers import generate_message_signature
from wazo_chatd.plugins.connectors.registry import ConnectorRegistry
from wazo_chatd.plugins.connectors.store import ConnectorStore
from wazo_chatd.plugins.connectors.types import (
    InboundMessage,
    OutboundMessage,
    StatusUpdate,
    TransportData,
)

FIXED_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)

TENANT_UUID = UUID('00000000-0000-4000-8000-000000000001')
OTHER_TENANT_UUID = UUID('00000000-0000-4000-8000-000000000002')
ROOM_UUID = UUID('00000000-0000-4000-8000-000000000101')
MESSAGE_UUID = UUID('00000000-0000-4000-8000-000000000201')
ORIGINAL_MESSAGE_UUID = UUID('00000000-0000-4000-8000-000000000202')
SENDER_UUID = UUID('00000000-0000-4000-8000-000000000301')
RECIPIENT_UUID = UUID('00000000-0000-4000-8000-000000000302')
USER_UUID = UUID('00000000-0000-4000-8000-000000000303')
WAZO_USER_UUID = UUID('00000000-0000-4000-8000-000000000304')
SENDER_WAZO_UUID = UUID('00000000-0000-4000-8000-000000000305')
WAZO_UUID = UUID('00000000-0000-4000-8000-0000000c4a7d')


def _mock_add_delivery_record() -> AsyncMock:
    async def _side_effect(delivery, status, reason=None):
        return DeliveryRecord(
            delivery_id=delivery.id,
            status=status.value,
            reason=reason,
            timestamp=FIXED_NOW,
        )

    return AsyncMock(side_effect=_side_effect)


def _make_outbound(message_uuid: str = 'delivery-1') -> OutboundMessage:
    return OutboundMessage(
        room_uuid='room-uuid',
        message_uuid=message_uuid,
        sender_uuid='user-uuid',
        body='hello',
        message_type='sms',
        sender_identity='+15551234',
        recipient_identity='+15559876',
        metadata={'idempotency_key': 'key-1'},
    )


class _FakeConnector:
    backend: ClassVar[str] = 'sms_backend'
    supported_types: ClassVar[tuple[str, ...]] = ('sms',)
    status_map: ClassVar[dict[str, DeliveryStatus]] = {}

    def __init__(
        self,
        provider_config: Mapping[str, Any] | None = None,
        connector_config: Mapping[str, Any] | None = None,
    ) -> None:
        self.send_return = 'ext-msg-id-123'
        self.send_side_effect: Exception | None = None
        self.last_sent: OutboundMessage | None = None

    def send(self, message: OutboundMessage) -> str:
        self.last_sent = message
        if self.send_side_effect:
            raise self.send_side_effect
        return self.send_return

    @classmethod
    def can_handle(cls, data: TransportData) -> bool:
        return True

    @classmethod
    def on_event(cls, data: TransportData) -> InboundMessage | StatusUpdate | None:
        return None

    def listen(self, on_message: Callable[[InboundMessage], None]) -> None:
        pass

    def stop(self) -> None:
        pass

    @classmethod
    def normalize_identity(cls, raw_identity: str) -> str:
        return raw_identity


class TestDeliveryExecutorOutboundSend(unittest.IsolatedAsyncioTestCase):
    """Covers the send + record-outcome path of route_outbound_delivery.

    Tests build a fully-resolved meta (with recipient identity already
    known) so they exercise the connector dispatch + retry decision in
    isolation from the recipient-resolution code path.
    """

    def setUp(self) -> None:
        self.session = AsyncMock()
        self.session.add = Mock()
        self.token = _current_session.set(self.session)

        self.registry = Mock()
        self.connector = _FakeConnector()
        self.notifier = AsyncMock()
        self.executor = DeliveryExecutor(
            config={'uuid': str(WAZO_UUID)},
            registry=self.registry,
            notifier=self.notifier,
            store=ConnectorStore(Mock(), ConnectorRegistry()),
        )
        self.executor._store._cache[(TENANT_UUID, 'sms_backend')] = self.connector  # type: ignore[assignment]
        self.executor._store._expires_at[(TENANT_UUID, 'sms_backend')] = (
            time.monotonic() + 300.0
        )
        self.executor._dao.room.add_delivery_record = _mock_add_delivery_record()

        sender_record = Mock(
            identity='+15551234',
            tenant_uuid=TENANT_UUID,
            backend='sms_backend',
            type_='sms',
        )
        recipient_user = Mock(uuid=RECIPIENT_UUID, identity='+15559876')
        sender_user = Mock(uuid=SENDER_UUID, identity=None)
        room = Mock(uuid=ROOM_UUID, users=[sender_user, recipient_user])
        message = Mock(uuid=MESSAGE_UUID, user_uuid=SENDER_UUID, content='hello')
        message.room = room

        self.delivery = Mock(
            id=1,
            recipient_identity='+15559876',
            external_id=None,
            retry_count=0,
            records=[],
            status=DeliveryStatus.PENDING.value,
        )
        self.meta = Mock()
        self.meta.message_uuid = MESSAGE_UUID
        self.meta.backend = 'sms_backend'
        self.meta.sender_identity = sender_record
        self.meta.message = message
        self.meta.extra = {}
        self.meta.deliveries = [self.delivery]
        self.delivery.meta = self.meta
        self.executor._dao.room.get_message_delivery = AsyncMock(
            return_value=self.delivery
        )

    def tearDown(self) -> None:
        _current_session.reset(self.token)

    async def test_success_writes_external_id(self) -> None:
        await self.executor.route_outbound_delivery('1')

        assert self.delivery.external_id == 'ext-msg-id-123'

    async def test_outbound_message_holds_the_uuids_as_strings(self) -> None:
        await self.executor.route_outbound_delivery('1')

        sent = self.connector.last_sent
        assert sent is not None
        assert sent.room_uuid == str(ROOM_UUID)
        assert sent.message_uuid == str(MESSAGE_UUID)
        assert sent.sender_uuid == str(SENDER_UUID)
        assert sent.metadata == {'idempotency_key': str(MESSAGE_UUID)}

    async def test_success_writes_accepted_only(self) -> None:
        await self.executor.route_outbound_delivery('1')

        dao_mock = self.executor._dao.room.add_delivery_record
        statuses = [call.args[1].value for call in dao_mock.call_args_list]
        assert statuses == [DeliveryStatus.ACCEPTED.value]

    async def test_failure_increments_retry(self) -> None:
        self.connector.send_side_effect = ConnectorSendError('timeout')

        await self.executor.route_outbound_delivery('1')

        assert self.delivery.retry_count == 1

    async def test_max_retries_sets_dead_letter(self) -> None:
        self.connector.send_side_effect = ConnectorSendError('timeout')
        self.delivery.retry_count = OUTBOUND_MAX_RETRIES

        await self.executor.route_outbound_delivery('1')

        dao_mock = self.executor._dao.room.add_delivery_record
        statuses = [call.args[1].value for call in dao_mock.call_args_list]
        assert DeliveryStatus.DEAD_LETTER.value in statuses

    async def test_final_retry_uses_last_delay_slot(self) -> None:
        self.connector.send_side_effect = ConnectorSendError('timeout')
        self.delivery.retry_count = OUTBOUND_MAX_RETRIES - 1

        result = await self.executor.route_outbound_delivery('1')

        assert result == float(OUTBOUND_RETRY_DELAYS[-1])
        dao_mock = self.executor._dao.room.add_delivery_record
        statuses = [call.args[1].value for call in dao_mock.call_args_list]
        assert DeliveryStatus.RETRYING.value in statuses
        assert DeliveryStatus.DEAD_LETTER.value not in statuses

    async def test_publishes_status_event(self) -> None:
        await self.executor.route_outbound_delivery('1')

        self.notifier.delivery_status_updated.assert_awaited_once()

    async def test_unexpected_error_treated_as_failure(self) -> None:
        self.connector.send_side_effect = RuntimeError('SDK crashed')

        await self.executor.route_outbound_delivery('1')

        assert self.delivery.retry_count == 1
        dao_mock = self.executor._dao.room.add_delivery_record
        statuses = [call.args[1].value for call in dao_mock.call_args_list]
        assert DeliveryStatus.RETRYING.value in statuses

    async def test_success_returns_no_retry(self) -> None:
        result = await self.executor.route_outbound_delivery('1')

        assert result is None

    async def test_retrying_returns_next_retry_delay(self) -> None:
        self.connector.send_side_effect = ConnectorSendError('timeout')

        result = await self.executor.route_outbound_delivery('1')

        assert result == pytest.approx(30.0)

    async def test_rate_limited_returns_backend_retry_after(self) -> None:
        self.connector.send_side_effect = ConnectorRateLimited(
            'rate limited', retry_after=42.0
        )

        result = await self.executor.route_outbound_delivery('1')

        assert result == pytest.approx(42.0)

    async def test_rate_limited_caps_retry_after_at_max(self) -> None:
        self.connector.send_side_effect = ConnectorRateLimited(
            'rate limited', retry_after=999_999.0
        )

        result = await self.executor.route_outbound_delivery('1')

        assert result == pytest.approx(3600.0)

    async def test_rate_limited_still_increments_retry_count(self) -> None:
        self.connector.send_side_effect = ConnectorRateLimited(
            'rate limited', retry_after=10.0
        )

        await self.executor.route_outbound_delivery('1')

        assert self.delivery.retry_count == 1

    async def test_rate_limited_writes_retrying_status(self) -> None:
        self.connector.send_side_effect = ConnectorRateLimited(
            'rate limited', retry_after=10.0
        )

        await self.executor.route_outbound_delivery('1')

        dao_mock = self.executor._dao.room.add_delivery_record
        statuses = [call.args[1].value for call in dao_mock.call_args_list]
        assert DeliveryStatus.RETRYING.value in statuses

    async def test_dead_letter_returns_no_retry(self) -> None:
        self.connector.send_side_effect = ConnectorSendError('timeout')
        self.delivery.retry_count = OUTBOUND_MAX_RETRIES

        result = await self.executor.route_outbound_delivery('1')

        assert result is None

    async def test_missing_sender_identity_dead_letters_delivery(self) -> None:
        self.meta.sender_identity = None

        result = await self.executor.route_outbound_delivery('1')

        assert result is None
        dao_mock = self.executor._dao.room.add_delivery_record
        statuses = [call.args[1].value for call in dao_mock.call_args_list]
        assert DeliveryStatus.DEAD_LETTER.value in statuses


class TestDeliveryExecutorRouteOutbound(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.session = AsyncMock()
        self.session.add = Mock()
        self.token = _current_session.set(self.session)

        self.registry = Mock()
        self.registry.resolve_reachable_types.return_value = {'sms'}

        self.connector = _FakeConnector()
        self.store = ConnectorStore(Mock(), ConnectorRegistry())
        self.executor = DeliveryExecutor(
            config={'uuid': str(WAZO_UUID)},
            registry=self.registry,
            notifier=AsyncMock(),
            store=self.store,
        )
        self.store._cache[(TENANT_UUID, 'sms_backend')] = self.connector  # type: ignore[assignment]
        self.store._expires_at[(TENANT_UUID, 'sms_backend')] = time.monotonic() + 300.0
        self.executor._dao.room.add_delivery_record = _mock_add_delivery_record()

    def tearDown(self) -> None:
        _current_session.reset(self.token)

    async def test_route_outbound_delivery_uses_persisted_recipient_identity(
        self,
    ) -> None:
        sender_identity = Mock(
            identity='+15551234',
            tenant_uuid=TENANT_UUID,
            backend='sms_backend',
            type_='sms',
        )
        recipient_user = Mock(uuid=RECIPIENT_UUID, identity=None)
        sender_user = Mock(uuid=SENDER_UUID, identity=None)
        room = Mock(uuid=ROOM_UUID, users=[sender_user, recipient_user])
        message = Mock(uuid=MESSAGE_UUID, user_uuid=SENDER_UUID, content='hello')

        delivery = Mock(
            id=1,
            recipient_identity='+15559876',
            external_id=None,
            retry_count=0,
            records=[],
            status=DeliveryStatus.PENDING.value,
        )
        meta = Mock()
        meta.message_uuid = MESSAGE_UUID
        meta.sender_identity = sender_identity
        meta.message = message
        meta.message.room = room
        meta.extra = {}
        meta.deliveries = [delivery]
        delivery.meta = meta
        self.executor._dao.room.get_message_delivery = AsyncMock(return_value=delivery)

        await self.executor.route_outbound_delivery('1')

        sent = self.connector.last_sent
        assert sent is not None
        assert sent.recipient_identity == '+15559876'


def _make_inbound(
    idempotency_key: str | None = None,
) -> InboundMessage:
    metadata: dict[str, str] = {}
    if idempotency_key:
        metadata['idempotency_key'] = idempotency_key
    return InboundMessage(
        sender='+15559876',
        recipient='+15551234',
        body='hello from outside',
        backend='sms_backend',
        message_type='sms',
        external_id='ext-123',
        metadata=metadata,
    )


class TestDeliveryExecutorRouteInbound(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.session = AsyncMock()
        self.session.add = Mock()
        self.token = _current_session.set(self.session)

        self.registry = Mock()
        self.registry.get_backend.side_effect = KeyError
        self.notifier = AsyncMock()
        self.executor = DeliveryExecutor(
            config={'uuid': str(WAZO_UUID)},
            registry=self.registry,
            notifier=self.notifier,
            store=ConnectorStore(Mock(), ConnectorRegistry()),
        )

    def tearDown(self) -> None:
        _current_session.reset(self.token)

    def _stub_inbound(self, resolved: dict[str, Mock], room: Mock) -> None:
        self.executor._dao.user_identity.resolve_users_by_identities = AsyncMock(
            return_value=resolved
        )
        self.executor._dao.room.find_room = AsyncMock(return_value=room)
        self.executor._dao.room.create_room = AsyncMock()
        self.executor._dao.room.find_matching_signature = AsyncMock(return_value=None)
        self.executor._dao.room.add_message = AsyncMock()

    async def test_route_inbound_dedup_skips_duplicate(self) -> None:
        inbound = _make_inbound(idempotency_key='existing-key')

        self.executor._dao.room.check_duplicate_idempotency_key = AsyncMock(
            return_value=True
        )

        await self.executor.route_inbound(inbound)

        self.session.add.assert_not_called()

    async def test_route_inbound_dedup_scoped_to_recipient_and_backend(self) -> None:
        inbound = _make_inbound(idempotency_key='existing-key')

        self.executor._dao.room.check_duplicate_idempotency_key = AsyncMock(
            return_value=True
        )

        await self.executor.route_inbound(inbound)

        self.executor._dao.room.check_duplicate_idempotency_key.assert_awaited_once()
        call = self.executor._dao.room.check_duplicate_idempotency_key.call_args
        assert call.args[0] == 'existing-key'
        assert call.kwargs['recipient'] == inbound.recipient
        assert call.kwargs['backend'] == 'sms_backend'
        assert call.kwargs['message_type'] == inbound.message_type
        assert call.kwargs['window_seconds'] > 0

    async def test_route_inbound_no_dedup_key_skips_dedup_check(self) -> None:
        inbound = _make_inbound()

        self.executor._dao.room.check_duplicate_idempotency_key = AsyncMock()
        self.executor._dao.user_identity.resolve_users_by_identities = AsyncMock(
            return_value={}
        )

        await self.executor.route_inbound(inbound)

        self.executor._dao.room.check_duplicate_idempotency_key.assert_not_awaited()

    async def test_route_inbound_unknown_recipient_logs_and_returns(self) -> None:
        inbound = _make_inbound()

        self.executor._dao.user_identity.resolve_users_by_identities = AsyncMock(
            return_value={}
        )

        await self.executor.route_inbound(inbound)

        self.session.add.assert_not_called()

    async def test_route_inbound_creates_message_and_meta(self) -> None:
        recipient = Mock(uuid=WAZO_USER_UUID, tenant_uuid=TENANT_UUID)
        room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        room.users = [Mock(uuid=WAZO_USER_UUID)]

        inbound = _make_inbound()

        self.executor._dao.user_identity.resolve_users_by_identities = AsyncMock(
            return_value={'+15551234': recipient}
        )
        self.executor._dao.room.find_room = AsyncMock(return_value=room)
        self.executor._dao.room.create_room = AsyncMock()
        self.executor._dao.room.add_message = AsyncMock()

        await self.executor.route_inbound(inbound)

        self.executor._dao.room.add_message.assert_awaited_once()
        message = self.executor._dao.room.add_message.call_args[0][1]
        assert message.meta is not None
        assert message.meta.backend == 'sms_backend'

    async def test_route_inbound_publishes_message_event(self) -> None:
        recipient = Mock(uuid=WAZO_USER_UUID, tenant_uuid=TENANT_UUID)
        room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        room.users = [Mock(uuid=WAZO_USER_UUID)]

        inbound = _make_inbound()

        self.executor._dao.user_identity.resolve_users_by_identities = AsyncMock(
            return_value={'+15551234': recipient}
        )
        self.executor._dao.room.find_room = AsyncMock(return_value=room)
        self.executor._dao.room.create_room = AsyncMock()
        self.executor._dao.room.add_message = AsyncMock()

        await self.executor.route_inbound(inbound)

        self.notifier.message_created.assert_awaited_once()

    async def test_route_inbound_publishes_room_created_event_for_new_room(
        self,
    ) -> None:
        recipient = Mock(uuid=WAZO_USER_UUID, tenant_uuid=TENANT_UUID)
        room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        room.users = [Mock(uuid=WAZO_USER_UUID)]

        inbound = _make_inbound()

        self.executor._dao.user_identity.resolve_users_by_identities = AsyncMock(
            return_value={'+15551234': recipient}
        )
        self.executor._dao.room.find_room = AsyncMock(return_value=None)
        self.executor._dao.room.create_room = AsyncMock(return_value=room)
        self.executor._dao.room.add_message = AsyncMock()

        await self.executor.route_inbound(inbound)

        self.notifier.room_created.assert_awaited_once_with(room)

    async def test_route_inbound_does_not_publish_room_created_for_existing_room(
        self,
    ) -> None:
        recipient = Mock(uuid=WAZO_USER_UUID, tenant_uuid=TENANT_UUID)
        room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        room.users = [Mock(uuid=WAZO_USER_UUID)]

        inbound = _make_inbound()

        self.executor._dao.user_identity.resolve_users_by_identities = AsyncMock(
            return_value={'+15551234': recipient}
        )
        self.executor._dao.room.find_room = AsyncMock(return_value=room)
        self.executor._dao.room.create_room = AsyncMock()
        self.executor._dao.room.add_message = AsyncMock()

        await self.executor.route_inbound(inbound)

        self.notifier.room_created.assert_not_awaited()
        self.executor._dao.room.create_room.assert_not_awaited()

    async def test_route_inbound_concurrent_serializes_room_creation(self) -> None:
        recipient = Mock(uuid=WAZO_USER_UUID, tenant_uuid=TENANT_UUID)
        room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        room.users = [Mock(uuid=WAZO_USER_UUID)]

        find_results: list[Mock | None] = [None, room]

        async def fake_find(*_a: object, **_kw: object) -> Mock | None:
            return find_results.pop(0)

        self.executor._dao.user_identity.resolve_users_by_identities = AsyncMock(
            return_value={'+15551234': recipient}
        )
        self.executor._dao.room.find_room = AsyncMock(side_effect=fake_find)
        self.executor._dao.room.create_room = AsyncMock(return_value=room)
        self.executor._dao.room.add_message = AsyncMock()

        import asyncio

        await asyncio.gather(
            self.executor.route_inbound(_make_inbound()),
            self.executor.route_inbound(_make_inbound()),
        )

        assert self.executor._dao.room.create_room.await_count == 1
        self.notifier.room_created.assert_awaited_once_with(room)

    async def test_route_inbound_resolves_sender_to_wazo_user(self) -> None:
        recipient = Mock(uuid=RECIPIENT_UUID, tenant_uuid=TENANT_UUID)
        sender = Mock(uuid=SENDER_WAZO_UUID, tenant_uuid=TENANT_UUID)
        room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        room.users = [Mock(uuid=RECIPIENT_UUID), Mock(uuid=SENDER_WAZO_UUID)]

        self._stub_inbound({'+15551234': recipient, '+15559876': sender}, room)

        await self.executor.route_inbound(_make_inbound())

        participants = self.executor._dao.room.find_room.call_args.args[1]
        sender_participant = [p for p in participants if p.uuid == SENDER_WAZO_UUID][0]
        assert sender_participant.identity is None

    async def test_route_inbound_participants_hold_the_config_wazo_uuid_as_uuid(
        self,
    ) -> None:
        recipient = Mock(uuid=RECIPIENT_UUID, tenant_uuid=TENANT_UUID)
        room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        room.users = [Mock(uuid=RECIPIENT_UUID)]

        self._stub_inbound({'+15551234': recipient}, room)

        await self.executor.route_inbound(_make_inbound())

        participants = self.executor._dao.room.find_room.call_args.args[1]
        assert [p.wazo_uuid for p in participants] == [WAZO_UUID, WAZO_UUID]
        assert all(type(p.wazo_uuid) is UUID for p in participants)

    async def test_route_inbound_cross_tenant_sender_stays_external(self) -> None:
        recipient = Mock(uuid=RECIPIENT_UUID, tenant_uuid=TENANT_UUID)
        sender = Mock(uuid=SENDER_WAZO_UUID, tenant_uuid=OTHER_TENANT_UUID)
        room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        room.users = [Mock(uuid=RECIPIENT_UUID)]

        self._stub_inbound({'+15551234': recipient, '+15559876': sender}, room)

        await self.executor.route_inbound(_make_inbound())

        participants = self.executor._dao.room.find_room.call_args.args[1]
        sender_participant = [p for p in participants if p.identity is not None][0]
        assert sender_participant.identity == '+15559876'
        assert sender_participant.tenant_uuid == TENANT_UUID
        assert sender_participant.uuid == make_uuid5(TENANT_UUID, '+15559876')
        assert sender_participant.uuid != SENDER_WAZO_UUID
        self.executor._dao.room.find_matching_signature.assert_not_awaited()

    async def test_route_inbound_unresolved_sender_stays_external(self) -> None:
        recipient = Mock(uuid=RECIPIENT_UUID, tenant_uuid=TENANT_UUID)
        room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        room.users = [Mock(uuid=RECIPIENT_UUID)]

        self._stub_inbound({'+15551234': recipient}, room)

        await self.executor.route_inbound(_make_inbound())

        participants = self.executor._dao.room.find_room.call_args.args[1]
        sender_participant = [p for p in participants if p.identity is not None][0]
        assert sender_participant.identity == '+15559876'

    async def test_route_inbound_echo_dropped(self) -> None:
        recipient = Mock(uuid=RECIPIENT_UUID, tenant_uuid=TENANT_UUID)
        sender = Mock(uuid=SENDER_UUID, tenant_uuid=TENANT_UUID)
        room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        room.users = [Mock(uuid=RECIPIENT_UUID), Mock(uuid=SENDER_UUID)]

        inbound = _make_inbound()

        self.executor._dao.user_identity.resolve_users_by_identities = AsyncMock(
            return_value={'+15551234': recipient, '+15559876': sender}
        )
        self.executor._dao.room.find_room = AsyncMock(return_value=room)
        self.executor._dao.room.create_room = AsyncMock()
        original_delivery = Mock(
            id=1,
            recipient_identity='+15551234',
            external_id=None,
            retry_count=0,
            records=[],
            status='accepted',
        )
        original_meta = Mock(
            message_uuid=ORIGINAL_MESSAGE_UUID,
            message=Mock(room=room),
            deliveries=[original_delivery],
        )
        original_delivery.meta = original_meta
        self.executor._dao.room.find_matching_signature = AsyncMock(
            return_value=original_meta
        )
        self.executor._dao.room.add_message = AsyncMock()
        self.executor._dao.room.add_delivery_record = AsyncMock()

        await self.executor.route_inbound(inbound)

        self.executor._dao.room.add_message.assert_not_awaited()
        self.notifier.message_created.assert_not_awaited()
        self.executor._dao.room.add_delivery_record.assert_awaited_once()
        self.notifier.delivery_status_updated.assert_awaited_once()

    async def test_route_inbound_no_echo_creates_message(self) -> None:
        recipient = Mock(uuid=RECIPIENT_UUID, tenant_uuid=TENANT_UUID)
        sender = Mock(uuid=SENDER_UUID, tenant_uuid=TENANT_UUID)
        room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        room.users = [Mock(uuid=RECIPIENT_UUID), Mock(uuid=SENDER_UUID)]

        self._stub_inbound({'+15551234': recipient, '+15559876': sender}, room)

        await self.executor.route_inbound(_make_inbound())

        self.executor._dao.room.add_message.assert_awaited_once()

    async def test_route_inbound_returns_retry_delay_on_transient_failure(
        self,
    ) -> None:
        recipient = Mock(uuid=RECIPIENT_UUID, tenant_uuid=TENANT_UUID)
        room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        room.users = [Mock(uuid=RECIPIENT_UUID)]

        inbound = _make_inbound()

        self.executor._dao.user_identity.resolve_users_by_identities = AsyncMock(
            return_value={'+15551234': recipient}
        )
        self.executor._dao.room.find_room = AsyncMock(return_value=room)
        self.executor._dao.room.create_room = AsyncMock()
        self.executor._dao.room.add_message = AsyncMock(
            side_effect=OperationalError('SELECT', {}, BaseException('DB down'))
        )

        delay = await self.executor.route_inbound(inbound, attempt=0)

        assert delay == float(INBOUND_RETRY_DELAYS[0])
        self.notifier.message_created.assert_not_awaited()

    async def test_route_inbound_raises_after_attempts_exhausted(self) -> None:
        recipient = Mock(uuid=RECIPIENT_UUID, tenant_uuid=TENANT_UUID)
        room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        room.users = [Mock(uuid=RECIPIENT_UUID)]

        inbound = _make_inbound()

        self.executor._dao.user_identity.resolve_users_by_identities = AsyncMock(
            return_value={'+15551234': recipient}
        )
        self.executor._dao.room.find_room = AsyncMock(return_value=room)
        self.executor._dao.room.create_room = AsyncMock()
        self.executor._dao.room.add_message = AsyncMock(
            side_effect=OperationalError('SELECT', {}, BaseException('DB down'))
        )

        with pytest.raises(OperationalError):
            await self.executor.route_inbound(
                inbound, attempt=len(INBOUND_RETRY_DELAYS)
            )

    async def test_route_inbound_duplicate_external_id_dropped(self) -> None:
        recipient = Mock(uuid=RECIPIENT_UUID, tenant_uuid=TENANT_UUID)
        room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        room.users = [Mock(uuid=RECIPIENT_UUID)]

        inbound = _make_inbound()

        self.executor._dao.user_identity.resolve_users_by_identities = AsyncMock(
            return_value={'+15551234': recipient}
        )
        self.executor._dao.room.find_room = AsyncMock(return_value=room)
        self.executor._dao.room.create_room = AsyncMock()
        self.executor._dao.room.add_message = AsyncMock(
            side_effect=DuplicateExternalIdException(
                inbound.external_id, inbound.backend
            )
        )

        await self.executor.route_inbound(inbound)

        assert self.executor._dao.room.add_message.await_count == 1
        self.notifier.message_created.assert_not_awaited()

    async def test_route_inbound_external_sender_skips_dedup(self) -> None:
        recipient = Mock(uuid=RECIPIENT_UUID, tenant_uuid=TENANT_UUID)
        room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        room.users = [Mock(uuid=RECIPIENT_UUID)]

        inbound = _make_inbound()

        self.executor._dao.user_identity.resolve_users_by_identities = AsyncMock(
            return_value={'+15551234': recipient}
        )
        self.executor._dao.room.find_room = AsyncMock(return_value=room)
        self.executor._dao.room.create_room = AsyncMock()
        self.executor._dao.room.find_matching_signature = AsyncMock()
        self.executor._dao.room.add_message = AsyncMock()

        await self.executor.route_inbound(inbound)

        self.executor._dao.room.find_matching_signature.assert_not_awaited()
        self.executor._dao.room.add_message.assert_awaited_once()


class TestGenerateMessageSignature(unittest.TestCase):
    def test_basic(self) -> None:
        fp = generate_message_signature('+15551234', 'Hello world')
        assert isinstance(fp, str)
        assert len(fp) == 16

    def test_same_input_same_output(self) -> None:
        fp1 = generate_message_signature('+15551234', 'Hello world')
        fp2 = generate_message_signature('+15551234', 'Hello world')
        assert fp1 == fp2

    def test_whitespace_ignored(self) -> None:
        fp1 = generate_message_signature('+15551234', 'Hello world')
        fp2 = generate_message_signature('+15551234', 'Hello  world')
        fp3 = generate_message_signature('+15551234', ' Hello world ')
        assert fp1 == fp2 == fp3

    def test_case_ignored(self) -> None:
        fp1 = generate_message_signature('+15551234', 'Hello World')
        fp2 = generate_message_signature('+15551234', 'hello world')
        assert fp1 == fp2

    def test_non_ascii_stripped(self) -> None:
        fp1 = generate_message_signature('+15551234', 'Hello wörld 🎉')
        fp2 = generate_message_signature('+15551234', 'Hello wörld 🎉')
        assert fp1 == fp2

    def test_different_sender_different_fingerprint(self) -> None:
        fp1 = generate_message_signature('+15551234', 'ok')
        fp2 = generate_message_signature('+15559876', 'ok')
        assert fp1 != fp2

    def test_capped_at_160_chars(self) -> None:
        long_body = 'a' * 300
        fp1 = generate_message_signature('+15551234', long_body)
        fp2 = generate_message_signature('+15551234', 'a' * 160)
        assert fp1 == fp2

    def test_empty_body(self) -> None:
        fp = generate_message_signature('+15551234', '')
        assert isinstance(fp, str)
        assert len(fp) == 16


def _make_status_update(
    external_id: str = 'ext-123',
    status: str = 'delivered',
    backend: str = 'test',
    error_code: str = '',
) -> StatusUpdate:
    return StatusUpdate(
        external_id=external_id,
        status=status,
        backend=backend,
        error_code=error_code,
    )


class TestDeliveryExecutorRouteStatusUpdate(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.session = AsyncMock()
        self.session.add = Mock()
        self.token = _current_session.set(self.session)

        self.registry = Mock()
        self.store = ConnectorStore(Mock(), ConnectorRegistry())
        self.notifier = AsyncMock()
        self.executor = DeliveryExecutor(
            config={'uuid': str(WAZO_UUID)},
            registry=self.registry,
            notifier=self.notifier,
            store=self.store,
        )
        self.executor._dao.room.add_delivery_record = _mock_add_delivery_record()

    def tearDown(self) -> None:
        _current_session.reset(self.token)

    def _register_connector(self, status_map: dict) -> None:
        backend_cls = Mock()
        backend_cls.status_map = status_map
        self.registry.get_backend.return_value = backend_cls

    def _mock_meta(self) -> Mock:
        delivery = Mock(
            id=1,
            recipient_identity='+15559876',
            external_id='ext-123',
            retry_count=0,
            records=[],
            status='accepted',
        )
        meta = Mock()
        meta.message_uuid = MESSAGE_UUID
        meta.message = Mock()
        meta.message.room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        meta.message.room.users = [Mock(uuid='user-1')]
        meta.deliveries = [delivery]
        delivery.meta = meta
        self.executor._dao.room.get_message_meta_by_external_id = AsyncMock(
            return_value=meta
        )
        return meta

    async def test_creates_delivery_record(self) -> None:
        self._register_connector({'delivered': DeliveryStatus.DELIVERED})
        self._mock_meta()

        await self.executor.route_status_update(_make_status_update())

        status = self.executor._dao.room.add_delivery_record.call_args.args[1]
        assert status.value == 'delivered'

    async def test_ignores_unmapped_status(self) -> None:
        self._register_connector({'delivered': DeliveryStatus.DELIVERED})

        await self.executor.route_status_update(_make_status_update(status='queued'))

        self.executor._dao.room.add_delivery_record.assert_not_awaited()

    async def test_drops_when_no_connector(self) -> None:
        self.registry.get_backend.side_effect = KeyError('test')
        await self.executor.route_status_update(_make_status_update())

        self.executor._dao.room.add_delivery_record.assert_not_awaited()

    async def test_drops_when_no_meta(self) -> None:
        self._register_connector({'delivered': DeliveryStatus.DELIVERED})
        self.executor._dao.room.get_message_meta_by_external_id = AsyncMock(
            return_value=None
        )

        await self.executor.route_status_update(_make_status_update())

        self.executor._dao.room.add_delivery_record.assert_not_awaited()

    async def test_passes_error_code_as_reason(self) -> None:
        self._register_connector({'failed': DeliveryStatus.FAILED})
        self._mock_meta()

        await self.executor.route_status_update(
            _make_status_update(status='failed', error_code='30003')
        )

        call = self.executor._dao.room.add_delivery_record.call_args
        assert call.kwargs.get('reason') == '30003'

    async def test_publishes_notification(self) -> None:
        self._register_connector({'delivered': DeliveryStatus.DELIVERED})
        self._mock_meta()

        await self.executor.route_status_update(_make_status_update())

        self.notifier.delivery_status_updated.assert_awaited_once()


class TestDeliveryExecutorRecovery(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.session = AsyncMock()
        self.token = _current_session.set(self.session)
        self.executor = DeliveryExecutor(
            config={'uuid': str(WAZO_UUID)},
            registry=Mock(),
            notifier=AsyncMock(),
            store=ConnectorStore(Mock(), ConnectorRegistry()),
        )

    def tearDown(self) -> None:
        _current_session.reset(self.token)

    def _make_delivery(self, retry_count: int = 0, delivery_id: int = 1) -> Mock:
        return Mock(
            id=delivery_id,
            recipient_identity='test:+1555',
            external_id=None,
            retry_count=retry_count,
            records=[],
        )

    async def test_no_recoverable_deliveries(self) -> None:
        self.executor._dao.room.get_recoverable_deliveries = AsyncMock(return_value=[])

        result = await self.executor.recover_pending_deliveries()

        assert result == []

    async def test_pending_delivery_recovered_immediately(self) -> None:
        delivery = self._make_delivery(delivery_id=42)
        self.executor._dao.room.get_recoverable_deliveries = AsyncMock(
            return_value=[(delivery, 'pending')]
        )

        result = await self.executor.recover_pending_deliveries()

        assert len(result) == 1
        delivery_id, delay = result[0]
        assert delivery_id == '42'
        assert delay == pytest.approx(0.0)

    async def test_retrying_delivery_recovered_with_delay(self) -> None:
        self.executor._dao.room.get_recoverable_deliveries = AsyncMock(
            return_value=[(self._make_delivery(retry_count=1), 'retrying')]
        )

        result = await self.executor.recover_pending_deliveries()

        assert len(result) == 1
        _, delay = result[0]
        assert delay == pytest.approx(30.0)


class TestConnectorRateLimitedException(unittest.TestCase):
    def test_carries_retry_after(self) -> None:
        exc = ConnectorRateLimited('rate limited', retry_after=120.0)

        assert exc.retry_after == pytest.approx(120.0)
        assert str(exc) == 'rate limited'

    def test_is_subclass_of_connector_send_error(self) -> None:
        exc = ConnectorRateLimited('rate limited', retry_after=10.0)

        assert isinstance(exc, ConnectorSendError)


class TestGroupParticipantsField(unittest.TestCase):
    def test_outbound_default_is_empty_tuple(self) -> None:
        outbound = OutboundMessage(
            room_uuid='room-uuid',
            message_uuid='msg-uuid',
            sender_uuid='user-uuid',
            body='hi',
            message_type='sms',
            sender_identity='+15551234',
            recipient_identity='+15559876',
        )

        assert outbound.group_participants == ()

    def test_outbound_carries_explicit_participants(self) -> None:
        outbound = OutboundMessage(
            room_uuid='room-uuid',
            message_uuid='msg-uuid',
            sender_uuid='user-uuid',
            body='hi',
            message_type='mms',
            sender_identity='+15551234',
            recipient_identity='+15559876',
            group_participants=('+15551111', '+15552222'),
        )

        assert outbound.group_participants == ('+15551111', '+15552222')

    def test_inbound_default_is_empty_tuple(self) -> None:
        inbound = InboundMessage(
            sender='+15559876',
            recipient='+15551234',
            body='hello',
            backend='sms_backend',
            message_type='sms',
            external_id='ext-1',
        )

        assert inbound.group_participants == ()

    def test_inbound_carries_explicit_participants(self) -> None:
        inbound = InboundMessage(
            sender='+15559876',
            recipient='+15551234',
            body='hello',
            backend='mms_backend',
            message_type='mms',
            external_id='ext-1',
            group_participants=('+15553333',),
        )

        assert inbound.group_participants == ('+15553333',)

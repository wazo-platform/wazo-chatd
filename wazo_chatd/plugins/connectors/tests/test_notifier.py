# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest.mock import Mock
from uuid import UUID

from wazo_chatd.plugins.connectors.notifier import AsyncNotifier, UserIdentityNotifier

IDENTITY_UUID = UUID('00000000-0000-4000-8000-000000001000')
USER_UUID = UUID('00000000-0000-4000-8000-000000001001')
TENANT_UUID = UUID('00000000-0000-4000-8000-000000001002')
MSG_UUID = UUID('00000000-0000-4000-8000-000000001003')
WAZO_UUID = UUID('00000000-0000-4000-8000-000000001004')
ROOM_UUID = UUID('00000000-0000-4000-8000-000000001005')
SENDER_UUID = UUID('00000000-0000-4000-8000-000000001006')
OTHER_UUID = UUID('00000000-0000-4000-8000-000000001007')
RECIPIENT_UUID = UUID('00000000-0000-4000-8000-000000001008')


class TestUserIdentityNotifier(unittest.TestCase):
    def setUp(self) -> None:
        self.bus = Mock()
        self.notifier = UserIdentityNotifier(self.bus)

    def _make_identity(self) -> Mock:
        identity = Mock()
        identity.uuid = IDENTITY_UUID
        identity.user_uuid = USER_UUID
        identity.tenant_uuid = TENANT_UUID
        identity.backend = 'sms_backend'
        identity.type_ = 'sms'
        identity.identity = '+15551234567'
        identity.extra = {}
        return identity

    def test_created_publishes_event(self) -> None:
        identity = self._make_identity()

        self.notifier.created(identity)

        self.bus.publish.assert_called_once()
        event = self.bus.publish.call_args[0][0]
        assert event.name == 'chatd_user_identity_created'
        assert event.content['uuid'] == str(IDENTITY_UUID)
        assert event.content['backend'] == 'sms_backend'
        assert event.content['type'] == 'sms'
        assert event.content['identity'] == '+15551234567'

    def test_updated_publishes_event(self) -> None:
        identity = self._make_identity()

        self.notifier.updated(identity)

        self.bus.publish.assert_called_once()
        event = self.bus.publish.call_args[0][0]
        assert event.name == 'chatd_user_identity_updated'

    def test_deleted_publishes_event(self) -> None:
        identity = self._make_identity()

        self.notifier.deleted(identity)

        self.bus.publish.assert_called_once()
        event = self.bus.publish.call_args[0][0]
        assert event.name == 'chatd_user_identity_deleted'
        assert event.content['uuid'] == str(IDENTITY_UUID)

    def test_event_targets_correct_user(self) -> None:
        identity = self._make_identity()

        self.notifier.created(identity)

        event = self.bus.publish.call_args[0][0]
        assert event.user_uuid == str(USER_UUID)
        assert event.tenant_uuid == str(TENANT_UUID)

    def test_event_excludes_extra_admin_metadata(self) -> None:
        identity = self._make_identity()
        identity.extra = {'provider_resource_id': 'PN-secret-123'}

        self.notifier.created(identity)
        self.notifier.updated(identity)
        self.notifier.deleted(identity)

        for call in self.bus.publish.call_args_list:
            event = call.args[0]
            assert 'extra' not in event.content

    def test_event_payload_matches_bus_contract(self) -> None:
        identity = self._make_identity()

        self.notifier.created(identity)
        self.notifier.updated(identity)
        self.notifier.deleted(identity)

        for call in self.bus.publish.call_args_list:
            event = call.args[0]
            assert set(event.content.keys()) == {
                'uuid',
                'backend',
                'type',
                'identity',
            }


class TestAsyncNotifierMessageCreated(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.bus = Mock()
        self.notifier = AsyncNotifier(self.bus)

    def _make_message(self) -> Mock:
        message = Mock()
        message.uuid = MSG_UUID
        message.content = 'hello'
        message.alias = None
        message.user_uuid = USER_UUID
        message.tenant_uuid = TENANT_UUID
        message.wazo_uuid = WAZO_UUID
        message.created_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
        message.room = Mock(uuid=ROOM_UUID)
        message.meta = Mock(type_='sms', backend='sms_backend', deliveries=[])
        return message

    async def test_publishes_event_per_user(self) -> None:
        room = Mock()
        room.uuid = ROOM_UUID
        room.tenant_uuid = TENANT_UUID
        room.users = [Mock(uuid='user-1'), Mock(uuid='user-2')]

        await self.notifier.message_created(room, self._make_message())

        assert self.bus.publish.call_count == 2

    async def test_publishes_correct_event_type(self) -> None:
        room = Mock()
        room.uuid = ROOM_UUID
        room.tenant_uuid = TENANT_UUID
        room.users = [Mock(uuid='user-1')]

        await self.notifier.message_created(room, self._make_message())

        event = self.bus.publish.call_args[0][0]
        assert event.name == 'chatd_user_room_message_created'

    async def test_event_includes_delivery(self) -> None:
        room = Mock()
        room.uuid = ROOM_UUID
        room.tenant_uuid = TENANT_UUID
        room.users = [Mock(uuid='user-1')]

        await self.notifier.message_created(room, self._make_message())

        event = self.bus.publish.call_args[0][0]
        delivery = event.content['delivery']
        assert delivery['type'] == 'sms'
        assert delivery['backend'] == 'sms_backend'
        assert 'status' not in delivery


class TestAsyncNotifierDeliveryStatusUpdated(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.bus = Mock()
        self.notifier = AsyncNotifier(self.bus)

    def _make_delivery_and_record(
        self,
        status: str = 'sent',
        sender_uuid: str = 'user-1',
        room_users: list[Mock] | None = None,
    ) -> tuple[Mock, Mock]:
        room = Mock(uuid=ROOM_UUID, tenant_uuid=TENANT_UUID)
        room.users = room_users if room_users is not None else [Mock(uuid='user-1')]
        message = Mock(
            uuid=MSG_UUID,
            content='hello',
            alias=None,
            user_uuid=sender_uuid,
            tenant_uuid=TENANT_UUID,
            wazo_uuid=WAZO_UUID,
            created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            room=room,
        )
        meta = Mock(
            message_uuid=MSG_UUID,
            type_='sms',
            backend='sms_backend',
            message=message,
            deliveries=[],
        )
        message.meta = meta
        delivery = Mock(
            id=1,
            recipient_identity='+15559876',
            external_id='ext-1',
            meta=meta,
        )
        record = Mock(
            status=status, timestamp=datetime(2026, 3, 30, 14, tzinfo=timezone.utc)
        )
        return delivery, record

    async def test_publishes_delivery_status_event(self) -> None:
        delivery, record = self._make_delivery_and_record()

        await self.notifier.delivery_status_updated(delivery, record)

        self.bus.publish.assert_called_once()
        event = self.bus.publish.call_args[0][0]
        assert event.name == 'chatd_message_delivery_status'

    async def test_event_includes_recipient_identity(self) -> None:
        delivery, record = self._make_delivery_and_record()

        await self.notifier.delivery_status_updated(delivery, record)

        event = self.bus.publish.call_args[0][0]
        assert event.content['recipient_identity'] == '+15559876'

    async def test_delivery_status_event_targets_sender_only(self) -> None:
        sender = Mock(uuid=SENDER_UUID)
        other = Mock(uuid=OTHER_UUID)
        delivery, record = self._make_delivery_and_record(
            sender_uuid=SENDER_UUID, room_users=[sender, other]
        )

        await self.notifier.delivery_status_updated(delivery, record)

        event = next(
            e
            for e in (call.args[0] for call in self.bus.publish.call_args_list)
            if e.name == 'chatd_message_delivery_status'
        )
        assert event.user_uuid == str(SENDER_UUID)

    async def test_delivered_status_publishes_message_created_to_other_users(
        self,
    ) -> None:
        sender = Mock(uuid=SENDER_UUID, identity=None)
        recipient = Mock(uuid=RECIPIENT_UUID, identity=None)
        delivery, record = self._make_delivery_and_record(
            status='delivered',
            sender_uuid=SENDER_UUID,
            room_users=[sender, recipient],
        )

        await self.notifier.delivery_status_updated(delivery, record)

        events = [call.args[0] for call in self.bus.publish.call_args_list]
        status_events = [e for e in events if e.name == 'chatd_message_delivery_status']
        message_events = [
            e for e in events if e.name == 'chatd_user_room_message_created'
        ]
        assert len(status_events) == 1
        assert len(message_events) == 1
        assert message_events[0].user_uuid == str(RECIPIENT_UUID)

    async def test_non_delivered_status_does_not_publish_message_created(self) -> None:
        delivery, record = self._make_delivery_and_record()

        await self.notifier.delivery_status_updated(delivery, record)

        events = [call.args[0] for call in self.bus.publish.call_args_list]
        message_events = [
            e for e in events if e.name == 'chatd_user_room_message_created'
        ]
        assert len(message_events) == 0

    async def test_publish_error_does_not_propagate(self) -> None:
        self.bus.publish.side_effect = RuntimeError('connection lost')
        delivery, record = self._make_delivery_and_record()

        await self.notifier.delivery_status_updated(delivery, record)

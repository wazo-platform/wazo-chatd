# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import unittest
from unittest.mock import Mock
from uuid import UUID

from wazo_chatd.plugins.rooms.notifier import RoomNotifier

USER_A_UUID = UUID('00000000-0000-4000-8000-000000000a01')
USER_B_UUID = UUID('00000000-0000-4000-8000-000000000a02')
EXT_USER_UUID = UUID('00000000-0000-4000-8000-000000000a03')


class TestRoomNotifierMessageCreated(unittest.TestCase):
    def setUp(self) -> None:
        self.bus = Mock()
        self.notifier = RoomNotifier(self.bus)

    def test_internal_message_notifies_all_users(self) -> None:
        room = Mock()
        room.users = [
            Mock(uuid=USER_A_UUID, identity=None),
            Mock(uuid=USER_B_UUID, identity=None),
        ]
        message = Mock(meta=None, user_uuid=USER_A_UUID)

        self.notifier.message_created(room, message)

        assert self.bus.publish.call_count == 2

    def test_outbound_pending_notifies_sender_only(self) -> None:
        room = Mock()
        room.users = [
            Mock(uuid=USER_A_UUID, identity=None),
            Mock(uuid=USER_B_UUID, identity=None),
        ]
        message = Mock(user_uuid=USER_A_UUID)
        message.meta.deliveries = [Mock(status='pending')]

        self.notifier.message_created(room, message)

        assert self.bus.publish.call_count == 1
        event = self.bus.publish.call_args[0][0]
        assert event.user_uuid == str(USER_A_UUID)

    def test_inbound_delivered_notifies_all_users(self) -> None:
        room = Mock()
        room.users = [
            Mock(uuid=USER_A_UUID, identity=None),
            Mock(uuid=USER_B_UUID, identity=None),
        ]
        message = Mock(user_uuid=USER_A_UUID)
        message.meta.deliveries = [Mock(status='delivered')]

        self.notifier.message_created(room, message)

        assert self.bus.publish.call_count == 2

    def test_external_participants_not_notified(self) -> None:
        room = Mock()
        room.users = [
            Mock(uuid=USER_A_UUID, identity=None),
            Mock(uuid=EXT_USER_UUID, identity='+15559876'),
        ]
        message = Mock(meta=None, user_uuid=USER_A_UUID)

        self.notifier.message_created(room, message)

        assert self.bus.publish.call_count == 1
        event = self.bus.publish.call_args[0][0]
        assert event.user_uuid == str(USER_A_UUID)

# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import json
import unittest
import uuid
from unittest.mock import Mock, patch

from flask import Flask

from wazo_chatd.database.models import Room
from wazo_chatd.plugins.rooms.http import UserRoomListResource
from wazo_chatd.plugins.rooms.services import RoomService

TENANT_UUID = str(uuid.uuid4())
CALLER_UUID = str(uuid.uuid4())
OTHER_UUID = str(uuid.uuid4())
THIRD_UUID = str(uuid.uuid4())


class TestUserRoomListResource(unittest.TestCase):
    def setUp(self) -> None:
        self.app = Flask(__name__)
        self.service = Mock(RoomService)
        self.service.prepare_room_request.side_effect = lambda body, tenant_uuid: body
        self.service.list_.return_value = []
        self.service.create.side_effect = lambda room: room
        self.resource = UserRoomListResource(self.service)

        self.token = Mock(user_uuid=CALLER_UUID, tenant_uuid=TENANT_UUID)
        token_patch = patch('wazo_chatd.plugins.rooms.http.token', self.token)
        token_patch.start()
        self.addCleanup(token_patch.stop)

    def _get(self, query_string: str = '') -> dict:
        with self.app.test_request_context(f'/users/me/rooms{query_string}'):
            return self.resource.get()

    def _post(self, user_uuids: list[str]) -> tuple[dict, int]:
        body = {'users': [{'uuid': user_uuid} for user_uuid in user_uuids]}
        with self.app.test_request_context(
            '/users/me/rooms',
            method='POST',
            data=json.dumps(body),
            content_type='application/json',
        ):
            return self.resource.post()

    def _listed(self) -> tuple[str, list[str]]:
        self.service.list_.assert_called_once()
        kwargs = self.service.list_.call_args.kwargs
        return str(kwargs['member_uuid']), [str(u) for u in kwargs['user_uuids']]

    def test_get_lists_the_rooms_of_the_caller(self) -> None:
        self._get()

        assert self._listed() == (CALLER_UUID, [])
        assert self.service.list_.call_args.args == ([TENANT_UUID],)

    def test_get_with_other_users_lists_the_rooms_of_the_caller(self) -> None:
        self._get(f'?user_uuid={OTHER_UUID},{THIRD_UUID}')

        member_uuid, user_uuids = self._listed()
        assert member_uuid == CALLER_UUID
        assert sorted(user_uuids) == sorted([OTHER_UUID, THIRD_UUID])

    def test_get_counts_the_listed_rooms(self) -> None:
        self.service.list_.return_value = [Room(users=[]), Room(users=[])]

        result = self._get()

        assert len(result['items']) == 2
        assert result['total'] == 2
        assert result['filtered'] == 2

    def test_get_counts_no_room(self) -> None:
        result = self._get()

        assert result == {'items': [], 'total': 0, 'filtered': 0}

    def test_post_looks_up_from_the_caller(self) -> None:
        self._post([OTHER_UUID, THIRD_UUID, CALLER_UUID])

        assert self._listed() == (CALLER_UUID, [OTHER_UUID, THIRD_UUID, CALLER_UUID])
        assert self.service.list_.call_args.kwargs['exact_user_uuids'] is True

    def test_post_not_naming_the_caller_looks_up_with_the_caller(self) -> None:
        self._post([OTHER_UUID, THIRD_UUID])

        assert self._listed() == (CALLER_UUID, [OTHER_UUID, THIRD_UUID, CALLER_UUID])
        assert self.service.list_.call_args.kwargs['exact_user_uuids'] is True

    def test_post_creates_the_room_with_users_in_the_requested_order(self) -> None:
        self._post([OTHER_UUID, CALLER_UUID, THIRD_UUID])

        self.service.create.assert_called_once()
        room = self.service.create.call_args.args[0]
        created = [str(user.uuid) for user in room.users]
        assert created == [OTHER_UUID, CALLER_UUID, THIRD_UUID]

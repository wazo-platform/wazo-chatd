# Copyright 2019-2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

from flask import request
from marshmallow import ValidationError
from xivo.auth_verifier import required_acl
from xivo.mallow.validate import Length

from wazo_chatd.database.models import Room, RoomMessage, RoomUser
from wazo_chatd.exceptions import UnknownRoomException
from wazo_chatd.http import AuthResource
from wazo_chatd.plugin_helpers.tenant import get_token_uuids

from .exceptions import DuplicateUserException
from .schemas import (
    ListRequestSchema,
    MessageListRequestSchema,
    MessageSchema,
    RoomListRequestSchema,
    RoomSchema,
)

if TYPE_CHECKING:
    from .services import RoomService


class UserRoomListResource(AuthResource):
    def __init__(self, service: RoomService) -> None:
        self._service = service

    @required_acl('chatd.users.me.rooms.create')
    def post(self) -> tuple[dict[str, Any], int]:
        user_uuid, tenant_uuid = get_token_uuids()
        body = request.get_json(force=True)
        body = self._service.prepare_room_request(body, tenant_uuid)
        room_args = RoomSchema().load(body)

        if self._is_duplicate_user(room_args['users']):
            raise DuplicateUserException()

        if not self._current_user_is_in_room(user_uuid, room_args):
            self._add_current_user(room_args, user_uuid)

        try:
            Length(min=2, max=100)(room_args['users'])
        except ValidationError as error:
            raise ValidationError({'users': error.messages})

        room_args['tenant_uuid'] = tenant_uuid

        user_uuids = [user['uuid'] for user in room_args['users']]
        rooms = self._service.list_(
            [tenant_uuid],
            member_uuid=user_uuid,
            user_uuids=user_uuids,
            exact_user_uuids=True,
        )
        if rooms:
            room = rooms[0]
        else:
            room_args['users'] = [RoomUser(**user) for user in room_args['users']]
            room = Room(**room_args)
            room = self._service.create(room)

        return RoomSchema().dump(room), 201

    def _current_user_is_in_room(
        self, current_user_uuid: UUID, room_args: dict[str, Any]
    ) -> bool:
        return any(current_user_uuid == user['uuid'] for user in room_args['users'])

    def _add_current_user(self, room_args: dict[str, Any], user_uuid: UUID) -> None:
        room_args['users'].append({'uuid': user_uuid})

    def _is_duplicate_user(self, users: list[dict[str, Any]]) -> bool:
        unique = {user['uuid'] for user in users}
        if len(unique) != len(users):
            return True
        return False

    @required_acl('chatd.users.me.rooms.read')
    def get(self) -> dict[str, Any]:
        user_uuid, tenant_uuid = get_token_uuids()
        filter_parameters = RoomListRequestSchema().load(request.args)
        rooms = self._service.list_(
            [tenant_uuid],
            member_uuid=user_uuid,
            user_uuids=filter_parameters['user_uuids'],
        )
        filtered = total = len(rooms)
        return {
            'items': RoomSchema().dump(rooms, many=True),
            'filtered': filtered,
            'total': total,
        }


class UserMessageListResource(AuthResource):
    def __init__(self, service: RoomService) -> None:
        self._service = service

    @required_acl('chatd.users.me.rooms.messages.read')
    def get(self) -> dict[str, Any]:
        user_uuid, tenant_uuid = get_token_uuids()
        filter_parameters = MessageListRequestSchema().load(request.args)
        messages = self._service.list_user_messages(
            tenant_uuid, user_uuid, **filter_parameters
        )
        filtered = self._service.count_user_messages(
            tenant_uuid, user_uuid, **filter_parameters
        )
        total = self._service.count_user_messages(tenant_uuid, user_uuid)
        return {
            'items': MessageSchema().dump(messages, many=True),
            'filtered': filtered,
            'total': total,
        }


class UserRoomMessageListResource(AuthResource):
    def __init__(self, service: RoomService) -> None:
        self._service = service

    @required_acl('chatd.users.me.rooms.{room_uuid}.messages.create')
    def post(self, room_uuid: UUID) -> tuple[dict[str, Any], int]:
        user_uuid, tenant_uuid = get_token_uuids()
        room = self._service.get([tenant_uuid], room_uuid)
        message_args = MessageSchema().load(request.get_json(force=True))
        sender_identity_uuid = message_args.pop('sender_identity_uuid', None)
        message_args['user_uuid'] = user_uuid
        message_args['tenant_uuid'] = tenant_uuid
        message = RoomMessage(**message_args)

        message = self._service.create_message(
            room, message, sender_identity_uuid=sender_identity_uuid
        )
        has_delivery = sender_identity_uuid and self._service.has_delivery_pipeline()
        status_code = 202 if has_delivery else 201
        return MessageSchema().dump(message), status_code

    @required_acl('chatd.users.me.rooms.{room_uuid}.messages.read')
    def get(self, room_uuid: UUID) -> dict[str, Any]:
        user_uuid, tenant_uuid = get_token_uuids()
        filter_parameters = ListRequestSchema().load(request.args)
        room = self._service.get([tenant_uuid], room_uuid)
        if user_uuid not in {user.uuid for user in room.users}:
            raise UnknownRoomException(room_uuid)

        viewer_uuid = user_uuid
        messages = self._service.list_messages(
            room, viewer_uuid=viewer_uuid, **filter_parameters
        )
        filtered = self._service.count_messages(
            room, viewer_uuid=viewer_uuid, **filter_parameters
        )
        total = self._service.count_messages(room, viewer_uuid=viewer_uuid)
        return {
            'items': MessageSchema().dump(messages, many=True),
            'filtered': filtered,
            'total': total,
        }

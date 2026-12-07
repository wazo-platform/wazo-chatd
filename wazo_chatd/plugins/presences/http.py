# Copyright 2019-2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

from flask import request
from xivo.auth_verifier import required_acl

from wazo_chatd.http import AuthResource
from wazo_chatd.plugin_helpers.http import update_model_instance
from wazo_chatd.plugin_helpers.tenant import get_tenant_uuids

from .schemas import ListRequestSchema, UserPresenceSchema
from .validator import status_validator

if TYPE_CHECKING:
    from .services import PresenceService


class PresenceListResource(AuthResource):
    def __init__(self, service: PresenceService) -> None:
        self._service = service

    @required_acl('chatd.users.presences.read')
    @status_validator.presence_initialization
    def get(self) -> dict[str, Any]:
        parameters = ListRequestSchema().load(request.args)
        tenant_uuids = get_tenant_uuids(parameters.pop('recurse'))

        presences = self._service.list_(tenant_uuids, **parameters)
        total = self._service.count(tenant_uuids)
        filtered = self._service.count(tenant_uuids, **parameters)
        return {
            'items': UserPresenceSchema().dump(presences, many=True),
            'filtered': filtered,
            'total': total,
        }


class PresenceItemResource(AuthResource):
    def __init__(self, service: PresenceService) -> None:
        self._service = service

    @required_acl('chatd.users.{user_uuid}.presences.read')
    @status_validator.presence_initialization
    def get(self, user_uuid: UUID) -> tuple[dict[str, Any], int]:
        tenant_uuids = get_tenant_uuids(recurse=True)
        presence = self._service.get(tenant_uuids, user_uuid)
        return UserPresenceSchema().dump(presence), 200

    @required_acl('chatd.users.{user_uuid}.presences.update')
    @status_validator.presence_initialization
    def put(self, user_uuid: UUID) -> tuple[str, int]:
        tenant_uuids = get_tenant_uuids(recurse=True)
        presence = self._service.get(tenant_uuids, user_uuid)
        presence_args = UserPresenceSchema().load(request.get_json(force=True))
        update_model_instance(presence, presence_args)
        self._service.update(presence)
        return '', 204

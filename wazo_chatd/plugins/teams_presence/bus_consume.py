# Copyright 2022-2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from wazo_chatd.asyncio_ import CoreAsyncio
from wazo_chatd.bus import BusConsumer
from wazo_chatd.plugin_helpers.uuids import parse_uuid

from .log import make_logger
from .services import TeamsService

logger = make_logger(__name__)


class BusEventHandler:
    def __init__(
        self,
        aio: CoreAsyncio,
        bus: BusConsumer,
        teams_service: TeamsService,
    ):
        self.aio = aio
        self.bus = bus
        self.service = teams_service

    def _register_async_handler(self, event_name: str, handler: Callable):
        def dispatch(payload):
            self.aio.schedule_coroutine(handler(payload))

        setattr(dispatch, '__name__', handler.__name__)
        self.bus.subscribe(event_name, dispatch)

    async def on_external_auth_added(self, payload: dict[str, Any]) -> None:
        raw_user_uuid, auth_name = payload.values()

        if auth_name != 'microsoft':
            return

        if (user_uuid := parse_uuid(raw_user_uuid)) is None:
            logger.warning(
                'Ignoring external auth added: invalid user %r', raw_user_uuid
            )
            return

        logger.debug('connecting user `%s`', user_uuid)
        try:
            await self.service.create_subscription(user_uuid)
        except Exception:
            logger.exception('an exception occured while creating subscription')

    async def on_external_auth_deleted(self, payload: dict[str, Any]) -> None:
        raw_user_uuid, auth_name = payload.values()

        if auth_name != 'microsoft':
            return

        if (user_uuid := parse_uuid(raw_user_uuid)) is None:
            logger.warning(
                'Ignoring external auth deleted: invalid user %r', raw_user_uuid
            )
            return

        logger.debug('disconnecting user `%s`', user_uuid)
        try:
            await self.service.delete_subscription(user_uuid)
        except Exception:
            logger.exception('an exception occured while deleting a subscription')

    def subscribe(self):
        events = (
            ('auth_user_external_auth_added', self.on_external_auth_added),
            ('auth_user_external_auth_deleted', self.on_external_auth_deleted),
        )

        for event, handler in events:
            self._register_async_handler(event, handler)

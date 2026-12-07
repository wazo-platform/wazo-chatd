# Copyright 2019-2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

import logging
from functools import partial, wraps
from typing import Any

from wazo_chatd.database.helpers import session_scope
from wazo_chatd.database.models import (
    Channel,
    Line,
    RefreshToken,
    Session,
    Tenant,
    User,
)
from wazo_chatd.exceptions import UnknownUserException
from wazo_chatd.plugin_helpers.bus import parse_event_uuids

from .initiator import (
    CHANNEL_STATE_MAP,
    DEVICE_STATE_MAP,
    Resource,
    extract_endpoint_from_channel,
    extract_endpoint_from_line,
)

logger = logging.getLogger(__name__)


class BusInitiatorHandler:
    def __init__(self, event_handler, initiator):
        self._event_handler = event_handler
        self._initiator = initiator
        self._callbacks_delayed = []

    def on_init_complete(self):
        logger.debug('Dispatching delayed events: %s', len(self._callbacks_delayed))
        for callback in self._callbacks_delayed:
            try:
                callback()
            except Exception as e:
                logger.error(e)
                continue

    @staticmethod
    def unlock_after_fetched(resource):
        def wrapper(func):
            func.init_fetched_resource = resource
            return func

        return wrapper

    def handle_init_process(self, func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            is_callback_handled = hasattr(func, 'init_fetched_resource')
            if self._initiator.in_progress() and is_callback_handled:
                if self._initiator.has_fetched(func.init_fetched_resource):
                    callback = partial(func, *args, **kwargs)
                    self._callbacks_delayed.append(callback)
                    logger.debug('Delaying event: Initialization in progress')
                else:
                    logger.debug('Dropping event: Initialization in progress')
                return

            return func(*args, **kwargs)

        return wrapper


class BusEventHandler:
    def __init__(self, dao, notifier, initiator_thread):
        self._dao = dao
        self._notifier = notifier
        self._initiator_thread = initiator_thread

    def subscribe(self, bus_consumer):
        events = [
            ('auth_tenant_added', self._tenant_created),
            ('auth_tenant_deleted', self._tenant_deleted),
            ('user_created', self._user_created),
            ('user_deleted', self._user_deleted),
            ('auth_session_created', self._session_created),
            ('auth_session_deleted', self._session_deleted),
            ('auth_refresh_token_created', self._refresh_token_created),
            ('auth_refresh_token_deleted', self._refresh_token_deleted),
            ('user_line_associated', self._user_line_associated),
            ('user_line_dissociated', self._user_line_dissociated),
            ('users_services_dnd_updated', self._user_dnd_updated),
            ('DeviceStateChange', self._device_state_change),
            ('Hangup', self._channel_deleted),
            ('Newchannel', self._channel_created),
            ('Newstate', self._channel_updated),
            ('Hold', self._channel_hold),
            ('Unhold', self._channel_unhold),
            ('FullyBooted', self._asterisk_fullybooted),
        ]

        for event, handler in events:
            bus_consumer.subscribe(event, handler)

    @BusInitiatorHandler.unlock_after_fetched(Resource.USER)
    def _user_created(self, event: dict[str, Any]) -> None:
        uuids = parse_event_uuids('user_created', event['uuid'], event['tenant_uuid'])
        if uuids is None:
            return
        user_uuid, tenant_uuid = uuids
        with session_scope():
            tenant = self._dao.tenant.find_or_create(tenant_uuid)
            logger.debug('Create user "%s"', user_uuid)
            user = User(uuid=user_uuid, tenant=tenant, state='unavailable')
            self._dao.user.create(user)

    @BusInitiatorHandler.unlock_after_fetched(Resource.USER)
    def _user_deleted(self, event: dict[str, Any]) -> None:
        uuids = parse_event_uuids('user_deleted', event['uuid'], event['tenant_uuid'])
        if uuids is None:
            return
        user_uuid, tenant_uuid = uuids
        with session_scope():
            user = self._dao.user.get([tenant_uuid], user_uuid)
            logger.debug('Delete user "%s"', user_uuid)
            self._dao.user.delete(user)

    @BusInitiatorHandler.unlock_after_fetched(Resource.TENANT)
    def _tenant_created(self, event: dict[str, Any]) -> None:
        uuids = parse_event_uuids('auth_tenant_added', event['uuid'])
        if uuids is None:
            return
        (tenant_uuid,) = uuids
        with session_scope():
            logger.debug('Create tenant "%s"', tenant_uuid)
            tenant = Tenant(uuid=tenant_uuid)
            self._dao.tenant.create(tenant)

    @BusInitiatorHandler.unlock_after_fetched(Resource.TENANT)
    def _tenant_deleted(self, event: dict[str, Any]) -> None:
        uuids = parse_event_uuids('auth_tenant_deleted', event['uuid'])
        if uuids is None:
            return
        (tenant_uuid,) = uuids
        with session_scope():
            tenant = self._dao.tenant.get(tenant_uuid)
            logger.debug('Delete tenant "%s"', tenant_uuid)
            self._dao.tenant.delete(tenant)

    @BusInitiatorHandler.unlock_after_fetched(Resource.SESSION)
    def _session_created(self, event: dict[str, Any]) -> None:
        uuids = parse_event_uuids(
            'auth_session_created',
            event['uuid'],
            event['tenant_uuid'],
            event['user_uuid'],
        )
        if uuids is None:
            return
        session_uuid, tenant_uuid, user_uuid = uuids
        mobile = event['mobile']
        with session_scope():
            try:
                user = self._dao.user.get([tenant_uuid], user_uuid)
            except UnknownUserException:
                logger.debug(
                    'Session "%s" has no valid user "%s"', session_uuid, user_uuid
                )
                return

            logger.debug('Create session "%s" for user "%s"', session_uuid, user_uuid)
            session = Session(uuid=session_uuid, user_uuid=user_uuid, mobile=mobile)
            self._dao.user.add_session(user, session)
            self._notifier.updated(user)

    @BusInitiatorHandler.unlock_after_fetched(Resource.SESSION)
    def _session_deleted(self, event: dict[str, Any]) -> None:
        uuids = parse_event_uuids(
            'auth_session_deleted',
            event['uuid'],
            event['tenant_uuid'],
            event['user_uuid'],
        )
        if uuids is None:
            return
        session_uuid, tenant_uuid, user_uuid = uuids
        with session_scope():
            try:
                user = self._dao.user.get([tenant_uuid], user_uuid)
            except UnknownUserException:
                logger.debug(
                    'Session "%s" has no valid user "%s"', session_uuid, user_uuid
                )
                return

            session = self._dao.session.get(session_uuid)
            logger.debug('Delete session "%s" for user "%s"', session_uuid, user_uuid)
            self._dao.user.remove_session(user, session)
            self._notifier.updated(user)

    @BusInitiatorHandler.unlock_after_fetched(Resource.REFRESH_TOKEN)
    def _refresh_token_created(self, event: dict[str, Any]) -> None:
        uuids = parse_event_uuids(
            'auth_refresh_token_created', event['tenant_uuid'], event['user_uuid']
        )
        if uuids is None:
            return
        tenant_uuid, user_uuid = uuids
        mobile = event['mobile']
        client_id = event['client_id']
        with session_scope():
            try:
                user = self._dao.user.get([tenant_uuid], user_uuid)
            except UnknownUserException:
                logger.debug(
                    'Refresh token "%s" has no valid user "%s"', client_id, user_uuid
                )
                return

            logger.debug(
                'Create refresh token "%s" for user "%s"', client_id, user_uuid
            )
            refresh_token = RefreshToken(
                client_id=client_id, user_uuid=user_uuid, mobile=mobile
            )
            self._dao.user.add_refresh_token(user, refresh_token)
            self._notifier.updated(user)

    @BusInitiatorHandler.unlock_after_fetched(Resource.REFRESH_TOKEN)
    def _refresh_token_deleted(self, event: dict[str, Any]) -> None:
        uuids = parse_event_uuids(
            'auth_refresh_token_deleted', event['tenant_uuid'], event['user_uuid']
        )
        if uuids is None:
            return
        tenant_uuid, user_uuid = uuids
        client_id = event['client_id']
        with session_scope():
            try:
                user = self._dao.user.get([tenant_uuid], user_uuid)
            except UnknownUserException:
                logger.debug(
                    'Refresh token "%s" has no valid user "%s"', client_id, user_uuid
                )
                return

            refresh_token = self._dao.refresh_token.get(user_uuid, client_id)
            logger.debug(
                'Delete refresh token "%s" for user "%s"', client_id, user_uuid
            )
            self._dao.user.remove_refresh_token(user, refresh_token)
            self._notifier.updated(user)

    @BusInitiatorHandler.unlock_after_fetched(Resource.USER)
    def _user_line_associated(self, event: dict[str, Any]) -> None:
        uuids = parse_event_uuids(
            'user_line_associated', event['user']['uuid'], event['user']['tenant_uuid']
        )
        if uuids is None:
            return
        user_uuid, tenant_uuid = uuids
        line_id = event['line']['id']
        endpoint_name = extract_endpoint_from_line(event['line'])
        with session_scope():
            user = self._dao.user.get([tenant_uuid], user_uuid)
            line = self._dao.line.find(line_id)
            if not line:
                line = Line(id=line_id)
            logger.debug('Associate user "%s" with line "%s"', user_uuid, line_id)
            self._dao.user.add_line(user, line)

            if not endpoint_name:
                logger.warning('Line "%s" doesn\'t have name', line_id)
                self._notifier.updated(user)
                return
            endpoint = self._dao.endpoint.find_or_create(endpoint_name)
            logger.debug(
                'Associate line "%s" with endpoint "%s"', line_id, endpoint_name
            )
            self._dao.line.associate_endpoint(line, endpoint)
            self._notifier.updated(user)

    @BusInitiatorHandler.unlock_after_fetched(Resource.USER)
    def _user_line_dissociated(self, event: dict[str, Any]) -> None:
        uuids = parse_event_uuids(
            'user_line_dissociated',
            event['user']['uuid'],
            event['user']['tenant_uuid'],
        )
        if uuids is None:
            return
        user_uuid, tenant_uuid = uuids
        line_id = event['line']['id']
        with session_scope():
            user = self._dao.user.get([tenant_uuid], user_uuid)
            line = self._dao.line.get(line_id)
            logger.debug('Delete line "%s"', line_id)
            self._dao.user.remove_line(user, line)
            self._notifier.updated(user)

    @BusInitiatorHandler.unlock_after_fetched(Resource.USER)
    def _user_dnd_updated(self, event: dict[str, Any]) -> None:
        uuids = parse_event_uuids(
            'users_services_dnd_updated', event['user_uuid'], event['tenant_uuid']
        )
        if uuids is None:
            return
        user_uuid, tenant_uuid = uuids
        enabled = event['enabled']
        with session_scope():
            user = self._dao.user.get([tenant_uuid], user_uuid)
            logger.debug('Updating DND status of user "%s" to "%s"', user_uuid, enabled)
            user.do_not_disturb = enabled
            self._dao.user.update(user)
            self._notifier.updated(user)

    @BusInitiatorHandler.unlock_after_fetched(Resource.DEVICE)
    def _device_state_change(self, event):
        logger.debug('Device state change: %s', event)
        endpoint_name = event['Device']
        is_pjsip = endpoint_name.startswith('PJSIP')
        is_sccp = endpoint_name.startswith('SCCP')
        if not (is_pjsip or is_sccp):
            logger.debug('Ignoring non-pjsip or sccp device "%s"', endpoint_name)
            return

        state = DEVICE_STATE_MAP.get(event['State'], 'unavailable')
        with session_scope():
            endpoint = self._dao.endpoint.find_or_create(endpoint_name)
            if endpoint.state == state:
                return

            endpoint.state = state
            logger.debug(
                'Update endpoint "%s" with state "%s"', endpoint.name, endpoint.state
            )
            self._dao.endpoint.update(endpoint)

            if endpoint.line:
                self._notifier.updated(endpoint.line.user)

    @BusInitiatorHandler.unlock_after_fetched(Resource.CHANNEL)
    def _channel_created(self, event):
        channel_name = event['Channel']
        state = CHANNEL_STATE_MAP.get(event['ChannelStateDesc'], 'undefined')
        endpoint_name = extract_endpoint_from_channel(channel_name)
        with session_scope():
            line = self._dao.line.find_by(endpoint_name=endpoint_name)
            if not line:
                logger.debug(
                    'Unknown line with endpoint "%s" for channel "%s"',
                    endpoint_name,
                    channel_name,
                )
                return

            channel = Channel(name=channel_name, state=state)
            logger.debug('Create channel "%s" for line "%s"', channel.name, line.id)
            self._dao.line.add_channel(line, channel)

            self._notifier.updated(channel.line.user)

    @BusInitiatorHandler.unlock_after_fetched(Resource.CHANNEL)
    def _channel_deleted(self, event):
        channel_name = event['Channel']
        with session_scope():
            channel = self._dao.channel.find(channel_name)
            if not channel:
                logger.debug('Unknown channel "%s"', channel_name)
                return

            logger.debug('Delete channel "%s"', channel_name)
            self._dao.line.remove_channel(channel.line, channel)

            self._notifier.updated(channel.line.user)

    @BusInitiatorHandler.unlock_after_fetched(Resource.CHANNEL)
    def _channel_updated(self, event):
        channel_name = event['Channel']
        state = CHANNEL_STATE_MAP.get(event['ChannelStateDesc'], 'undefined')
        with session_scope():
            channel = self._dao.channel.find(channel_name)
            if not channel:
                logger.debug('Unknown channel "%s"', channel_name)
                return

            logger.debug('Update channel "%s" with state "%s"', channel_name, state)
            channel.state = state
            self._dao.channel.update(channel)

            self._notifier.updated(channel.line.user)

    @BusInitiatorHandler.unlock_after_fetched(Resource.CHANNEL)
    def _channel_hold(self, event):
        channel_name = event['Channel']
        with session_scope():
            channel = self._dao.channel.find(channel_name)
            if not channel:
                logger.debug('Unknown channel "%s"', channel_name)
                return

            logger.debug('Update channel "%s" with state "holding"', channel_name)
            channel.state = 'holding'
            self._dao.channel.update(channel)

            self._notifier.updated(channel.line.user)

    @BusInitiatorHandler.unlock_after_fetched(Resource.CHANNEL)
    def _channel_unhold(self, event):
        channel_name = event['Channel']
        state = CHANNEL_STATE_MAP.get(event['ChannelStateDesc'], 'undefined')
        with session_scope():
            channel = self._dao.channel.find(channel_name)
            if not channel:
                logger.debug('Unknown channel "%s"', channel_name)
                return

            logger.debug('Update channel "%s" with state "%s"', channel_name, state)
            channel.state = state
            self._dao.channel.update(channel)

            self._notifier.updated(channel.line.user)

    def _asterisk_fullybooted(self, event):
        logger.info('Asterisk boot detected, (re)starting presence initialization')
        if self._initiator_thread:
            self._initiator_thread.restart()

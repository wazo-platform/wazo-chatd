# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import json
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

from flask import Flask
from flask_restful import Api

from wazo_chatd.plugins.teams_presence.plugin import Plugin

USER_UUID = UUID('00000000-0000-4000-8000-000000000301')
TEAMS_USER_ID = 'teams-user-id'
PUSHED = {
    'value': [
        {
            'subscriptionId': '00000000-0000-4000-8000-000000000901',
            'changeType': 'updated',
            'resource': f'communications/presences/{TEAMS_USER_ID}',
            'subscriptionExpirationDateTime': '2026-12-31T00:00:00+00:00',
            'resourceData': {'id': TEAMS_USER_ID},
        }
    ]
}


def _plugin_route(service: Mock) -> tuple[type, str]:
    api = Mock()
    dependencies = {
        'aio': Mock(),
        'api': api,
        'bus_consumer': Mock(),
        'bus_publisher': Mock(),
        'config': {'auth': {}, 'confd': {}},
        'dao': Mock(),
        'token_changed_subscribe': Mock(),
    }
    module = 'wazo_chatd.plugins.teams_presence.plugin'
    with (
        patch(f'{module}.AuthClient'),
        patch(f'{module}.ConfdClient'),
        patch(f'{module}.TeamsService', return_value=service),
    ):
        Plugin().load(dependencies)
    resource, route = api.add_resource.call_args.args
    return resource, route


class TestTeamsPresenceWebhook(unittest.TestCase):
    def setUp(self) -> None:
        self.service = Mock()
        resource, route = _plugin_route(self.service)
        self.service.reset_mock()
        app = Flask(__name__)
        Api(app).add_resource(resource, route, resource_class_args=(self.service,))
        self.client = app.test_client()

    def _post(self, user_uuid: str, query: str = '', body: dict | None = None):
        return self.client.post(
            f'/users/{user_uuid}/teams/presence{query}',
            data=json.dumps(body or {}),
            content_type='application/json',
        )

    def test_validation_passes_the_route_value_as_uuid(self) -> None:
        self.service.is_connected.return_value = True

        response = self._post(str(USER_UUID), query='?validationToken=abc')

        self.service.is_connected.assert_called_once_with(USER_UUID)
        assert type(self.service.is_connected.call_args.args[0]) is UUID
        assert response.status_code == 200
        assert response.get_data(as_text=True) == 'abc'

    def test_push_updates_the_presence_of_the_connected_user(self) -> None:
        self.service.is_connected.return_value = True
        self.service.user_uuid_from_teams.return_value = USER_UUID
        self.service.fetch_teams_presence.return_value = 'available'

        assert self._post(str(USER_UUID), body=PUSHED).status_code == 200

        self.service.update_presence.assert_called_once_with('available', USER_UUID)

    def test_push_for_an_unfollowed_teams_user_updates_nothing(self) -> None:
        self.service.is_connected.return_value = True
        self.service.user_uuid_from_teams.return_value = None

        assert self._post(str(USER_UUID), body=PUSHED).status_code == 200

        self.service.fetch_teams_presence.assert_not_called()
        self.service.update_presence.assert_not_called()

    def test_unknown_user_answers_404(self) -> None:
        self.service.is_connected.return_value = False

        response = self._post(str(USER_UUID))

        assert response.status_code == 404
        assert response.get_data(as_text=True) == '""\n'  # the resource's own body

    def test_malformed_route_value_answers_404_and_calls_nothing(self) -> None:
        for malformed in ('not-a-uuid', '00000000-0000-4000-8000', '1234'):
            response = self._post(malformed)
            assert response.status_code == 404
            # Flask's route converter answers, with its own body (divergence 2)
            assert 'Not Found' in response.get_data(as_text=True)

        assert self.service.mock_calls == []

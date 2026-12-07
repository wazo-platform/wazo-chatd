# Copyright 2019-2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from uuid import NAMESPACE_URL, UUID, uuid5

from xivo.auth_verifier import Unauthorized
from xivo.tenant_flask_helpers import Tenant, token


def get_tenant_uuids(recurse: bool = False) -> list[UUID]:
    tenant_uuid = Tenant.autodetect().uuid
    if not recurse:
        return [UUID(tenant_uuid)]
    return [UUID(tenant.uuid) for tenant in token.visible_tenants(tenant_uuid)]


def get_token_uuids() -> tuple[UUID, UUID]:
    """Return the user uuid and the tenant uuid of the request's token."""
    user_uuid, tenant_uuid = token.user_uuid, token.tenant_uuid
    if not user_uuid or not tenant_uuid:
        raise Unauthorized(token.uuid)
    return UUID(user_uuid), UUID(tenant_uuid)


def make_uuid5(tenant_uuid: UUID, key: str) -> UUID:
    return uuid5(NAMESPACE_URL, f'{tenant_uuid}:{key}')

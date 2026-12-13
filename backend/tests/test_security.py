from datetime import timedelta

import jwt
import pytest

from app.core.errors import ForbiddenError
from app.security.passwords import hash_password, verify_password
from app.security.rbac import (
    Permission,
    Principal,
    WarehouseRole,
    enforce_distinct_actor,
    enforce_system_admin,
    enforce_warehouse_permission,
    has_warehouse_permission,
)
from app.security.tokens import create_access_token, create_refresh_token, decode_token


def test_password_hashing_supports_long_passwords() -> None:
    secret = "p" * 120
    hashed = hash_password(secret)
    assert hashed.startswith("$argon2id$")
    assert verify_password(secret, hashed) is True
    assert verify_password("wrong", hashed) is False
    assert verify_password(secret, "invalid-hash") is False


def test_access_and_refresh_tokens() -> None:
    access = create_access_token(42, token_version=2)
    payload = decode_token(access.token, "access")
    assert payload.sub == 42
    assert payload.token_version == 2
    assert payload.token_type == "access"
    assert payload.jti == access.jti

    refresh = create_refresh_token(42, token_version=2)
    refresh_payload = decode_token(refresh.token, "refresh")
    assert refresh_payload.sub == 42
    assert refresh_payload.token_type == "refresh"

    with pytest.raises(jwt.InvalidTokenError):
        decode_token(refresh.token, "access")

    expired = create_access_token(42, expires_delta=timedelta(seconds=-1))
    with pytest.raises(jwt.ExpiredSignatureError):
        decode_token(expired.token, "access")


def test_warehouse_rbac_and_sod() -> None:
    principal = Principal(
        id=10,
        is_system_admin=False,
        warehouse_roles={1: frozenset({WarehouseRole.OPERATOR})},
    )
    assert has_warehouse_permission(principal, 1, Permission.OUTBOUND_PICK) is True
    assert has_warehouse_permission(principal, 1, Permission.INVENTORY_ADJUST) is False
    assert has_warehouse_permission(principal, 2, Permission.OUTBOUND_PICK) is False

    enforce_warehouse_permission(principal, 1, Permission.OUTBOUND_PICK)
    with pytest.raises(ForbiddenError):
        enforce_warehouse_permission(principal, 1, Permission.INVENTORY_ADJUST)
    with pytest.raises(ForbiddenError):
        enforce_system_admin(principal)

    admin = Principal(id=1, is_system_admin=True)
    enforce_system_admin(admin)

    enforce_distinct_actor(10, 11)
    with pytest.raises(ForbiddenError):
        enforce_distinct_actor(10, 10)

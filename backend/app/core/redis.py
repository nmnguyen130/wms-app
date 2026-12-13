from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import settings

_redis_client: Redis | None = None


async def init_redis() -> Redis | None:
    global _redis_client
    client = Redis.from_url(
        settings.REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=1,
        socket_timeout=1,
    )
    try:
        await client.ping()
    except (RedisError, OSError):
        await client.aclose()
        _redis_client = None
        return None
    _redis_client = client
    return client


async def close_redis() -> None:
    global _redis_client
    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None


def get_redis() -> Redis | None:
    return _redis_client


async def ping_redis() -> bool:
    if _redis_client is None:
        return False
    try:
        return bool(await _redis_client.ping())
    except (RedisError, OSError):
        return False

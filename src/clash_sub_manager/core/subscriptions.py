"""Read and explicitly refresh persisted subscription caches."""

from datetime import datetime, timezone

from pydantic import HttpUrl
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import Subscription
from ..models import SubscriptionConfig
from ..parsers import ProxyParser
from .fetcher import SubscriptionFetcher


def cached_subscription_config(subscription: Subscription) -> SubscriptionConfig:
    config = SubscriptionConfig(
        name=subscription.name,
        url=HttpUrl(subscription.url) if subscription.url is not None else None,
        content=subscription.content,
        proxy=subscription.proxy,
        headers=subscription.headers,
        follow_redirects=subscription.follow_redirects,
        timeout_seconds=subscription.timeout_seconds,
        enabled=subscription.enabled,
        excluded_node_names=subscription.excluded_node_names,
    )
    if config.content is not None:
        return config
    cached = subscription.cached_content
    if cached is None or not cached.strip():
        return config.model_copy(update={'enabled': False})
    return config.model_copy(update={'url': None, 'content': cached})


async def update_subscription_cache(db: AsyncSession, subscription: Subscription) -> None:
    config = SubscriptionConfig(
        name=subscription.name,
        url=HttpUrl(subscription.url) if subscription.url is not None else None,
        proxy=subscription.proxy,
        headers=subscription.headers,
        follow_redirects=subscription.follow_redirects,
        timeout_seconds=subscription.timeout_seconds,
        enabled=subscription.enabled,
        excluded_node_names=subscription.excluded_node_names,
    )
    content = await SubscriptionFetcher(config).fetch()
    ProxyParser.parse_subscription(content)
    subscription.cached_content = content
    subscription.last_updated_at = datetime.now(timezone.utc)
    await db.commit()

"""Daily upstream refreshes independent of configuration reads."""

import logging
from asyncio import sleep

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..db import RuleSource, Subscription
from .fetcher import SubscriptionFetchError
from .rules import RuleManager, RuleUpdateError
from .subscriptions import update_subscription_cache

UPDATE_INTERVAL_SECONDS = 24 * 60 * 60
logger = logging.getLogger(__name__)


async def refresh_sources(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions() as db:
        subscriptions = list(
            await db.scalars(
                select(Subscription).where(
                    Subscription.enabled.is_(True),
                    Subscription.url.is_not(None),
                    Subscription.content.is_(None),
                )
            )
        )
        for subscription in subscriptions:
            try:
                await update_subscription_cache(db, subscription)
            except (SubscriptionFetchError, TypeError, ValueError) as exc:  # noqa: PERF203 - Each source fails independently.
                logger.log(
                    logging.ERROR,
                    'Automatic subscription refresh failed: id=%s error=%s',
                    subscription.id,
                    type(exc.__cause__ or exc).__name__,
                )

        sources = list(await db.scalars(select(RuleSource).where(RuleSource.auto_update.is_(True))))
        for source in sources:
            try:
                await RuleManager().update_rule_source(db, source)
            except RuleUpdateError as exc:  # noqa: PERF203 - Each source fails independently.
                logger.log(
                    logging.ERROR,
                    'Automatic rule refresh failed: id=%s error=%s',
                    source.id,
                    type(exc.__cause__ or exc).__name__,
                )


async def run_auto_updates(sessions: async_sessionmaker[AsyncSession]) -> None:
    while True:
        await sleep(UPDATE_INTERVAL_SECONDS)
        await refresh_sources(sessions)

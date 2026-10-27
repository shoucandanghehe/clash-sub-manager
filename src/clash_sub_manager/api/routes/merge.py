"""HTTP endpoint for merging multiple subscriptions."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.composer import TemplateComposer
from ...core.merger import SubscriptionMerger
from ...core.subscriptions import cached_subscription_config
from ...core.template import TemplateProcessor
from ...db.models import Subscription
from ...models import SubscriptionConfig
from ..dependencies import get_db_session
from ..schemas import MergeRequest, YamlPreviewRead
from ._rule_providers import build_cached_rule_provider_urls

router = APIRouter(tags=['merge'])
DbSession = Annotated[AsyncSession, Depends(get_db_session)]


@router.post('/merge', response_model=YamlPreviewRead)
async def merge_subscriptions(payload: MergeRequest, request: Request, db: DbSession) -> YamlPreviewRead:
    subscriptions: list[SubscriptionConfig] = []
    for index, config in enumerate(payload.configs, start=1):
        if config.subscription_id is not None:
            saved_subscription = await db.get(Subscription, config.subscription_id)
            if saved_subscription is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='subscription not found')
            subscriptions.append(cached_subscription_config(saved_subscription))
        else:
            subscriptions.append(SubscriptionConfig(name=f'merge-{index}', content=config.content))
    template = None
    if payload.template is not None:
        rule_provider_urls = await build_cached_rule_provider_urls(db, request)
        template = TemplateProcessor(payload.template, rule_provider_urls=rule_provider_urls)
    document = await SubscriptionMerger(subscriptions, allow_empty=True).merge(template)
    return YamlPreviewRead(content=TemplateComposer.render_document(document))

"""HTTP endpoint for converting a single source into Clash output."""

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
from ..schemas import ConvertRequest, YamlPreviewRead
from ._rule_providers import build_cached_rule_provider_urls

router = APIRouter(tags=['convert'])
DbSession = Annotated[AsyncSession, Depends(get_db_session)]


@router.post('/convert', response_model=YamlPreviewRead)
async def convert_subscription(payload: ConvertRequest, request: Request, db: DbSession) -> YamlPreviewRead:
    if payload.subscription_id is not None:
        saved_subscription = await db.get(Subscription, payload.subscription_id)
        if saved_subscription is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='subscription not found')
        subscription = cached_subscription_config(saved_subscription)
    else:
        subscription = SubscriptionConfig(name='convert', content=payload.content)
    template = None
    if payload.template is not None:
        rule_provider_urls = await build_cached_rule_provider_urls(db, request)
        template = TemplateProcessor(payload.template, rule_provider_urls=rule_provider_urls)
    document = await SubscriptionMerger([subscription], allow_empty=True).merge(template)
    return YamlPreviewRead(content=TemplateComposer.render_document(document))

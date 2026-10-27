import asyncio
import functools
import http.server
import pathlib
import socketserver
import threading
from collections.abc import Iterator
from contextlib import suppress
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from typing_extensions import override

from clash_sub_manager.api import server as api_server
from clash_sub_manager.core import updates
from clash_sub_manager.db import RuleSource, Subscription, create_engine, init_db


def test_app_starts_and_stops_automatic_updates(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    started = threading.Event()
    stopped = threading.Event()

    async def automatic_updates(_sessions: async_sessionmaker[AsyncSession]) -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(api_server, 'run_auto_updates', automatic_updates, raising=False)
    app = api_server.create_app(db_url=f'sqlite:///{tmp_path / "lifecycle.db"}')
    with TestClient(app):
        assert started.wait(timeout=1)
        assert not stopped.is_set()
    assert stopped.is_set()


@pytest.fixture
def upstream(tmp_path: pathlib.Path) -> Iterator[tuple[str, pathlib.Path, dict[str, int]]]:
    requests: dict[str, int] = {}

    class Handler(http.server.SimpleHTTPRequestHandler):
        @override
        def do_GET(self) -> None:
            requests[self.path] = requests.get(self.path, 0) + 1
            super().do_GET()

    handler = functools.partial(Handler, directory=str(tmp_path))
    server = socketserver.TCPServer(('127.0.0.1', 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_address[1]}', tmp_path, requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.asyncio
async def test_daily_updates_refresh_only_enabled_remote_sources(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    upstream: tuple[str, pathlib.Path, dict[str, int]],
) -> None:
    url, root, requests = upstream
    root.joinpath('sub.txt').write_text('trojan://secret@example.com:443#First', encoding='utf-8')
    root.joinpath('rules.txt').write_text('DOMAIN,first.example,DIRECT\n', encoding='utf-8')
    engine = create_engine(f'sqlite:///{tmp_path / "daily.db"}')
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    sleep_started: asyncio.Queue[float] = asyncio.Queue()
    ticks: asyncio.Queue[None] = asyncio.Queue()

    async def scheduled_sleep(seconds: float) -> None:
        sleep_started.put_nowait(seconds)
        await ticks.get()

    monkeypatch.setattr(updates, 'sleep', scheduled_sleep)
    task: asyncio.Task[None] | None = None
    try:
        await init_db(engine)
        async with sessions() as db:
            subscription = Subscription(name='remote', url=url + '/sub.txt', enabled=True)
            disabled = Subscription(name='disabled', url=url + '/disabled.txt', enabled=False)
            inline = Subscription(name='inline', content='trojan://secret@example.com:443#Inline')
            rules = RuleSource(name='rules', url=url + '/rules.txt', auto_update=True)
            manual_rules = RuleSource(
                name='manual-rules',
                url=url + '/manual.txt',
                auto_update=False,
                content='DOMAIN,manual.example,DIRECT\n',
            )
            db.add_all([subscription, disabled, inline, rules, manual_rules])
            await db.commit()
            subscription_id, rule_id = subscription.id, rules.id

        task = asyncio.create_task(updates.run_auto_updates(sessions))
        assert await asyncio.wait_for(sleep_started.get(), timeout=10) == 86400
        assert requests == {}

        ticks.put_nowait(None)
        assert await asyncio.wait_for(sleep_started.get(), timeout=10) == 86400
        assert requests == {'/sub.txt': 1, '/rules.txt': 1}

        root.joinpath('sub.txt').write_text('trojan://secret@example.com:443#Second', encoding='utf-8')
        root.joinpath('rules.txt').write_text('DOMAIN,second.example,DIRECT\n', encoding='utf-8')
        ticks.put_nowait(None)
        assert await asyncio.wait_for(sleep_started.get(), timeout=10) == 86400
        async with sessions() as db:
            stored = await db.get(Subscription, subscription_id)
            assert stored is not None
            assert stored.cached_content == 'trojan://secret@example.com:443#Second'
            assert stored.last_updated_at is not None
            stored_rules = await db.get(RuleSource, rule_id)
            assert stored_rules is not None
            assert stored_rules.content == 'DOMAIN,second.example,DIRECT\n'

        assert requests == {'/sub.txt': 2, '/rules.txt': 2}
    finally:
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        await engine.dispose()


@pytest.mark.asyncio
async def test_automatic_update_failures_preserve_caches_and_do_not_stop_other_sources(
    tmp_path: pathlib.Path,
    upstream: tuple[str, pathlib.Path, dict[str, int]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    url, root, requests = upstream
    root.joinpath('invalid.txt').write_text('invalid subscription', encoding='utf-8')
    root.joinpath('rules.txt').write_text('DOMAIN,fresh.example,DIRECT\n', encoding='utf-8')
    engine = create_engine(f'sqlite:///{tmp_path / "failures.db"}')
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    old_timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    try:
        await init_db(engine)
        async with sessions() as db:
            invalid = Subscription(
                name='invalid',
                url=url + '/invalid.txt',
                cached_content='trojan://secret@example.com:443#Keep',
                last_updated_at=old_timestamp,
            )
            failed_rules = RuleSource(
                name='failed-rules',
                url=url + '/missing.txt?token=do-not-log',
                auto_update=True,
                content='DOMAIN,keep.example,DIRECT\n',
                last_updated_at=old_timestamp,
            )
            rules = RuleSource(name='rules', url=url + '/rules.txt', auto_update=True)
            db.add_all([invalid, failed_rules, rules])
            await db.commit()
            invalid_id, failed_rule_id, rule_id = invalid.id, failed_rules.id, rules.id

        await updates.refresh_sources(sessions)
        async with sessions() as db:
            stored_invalid = await db.get(Subscription, invalid_id)
            assert stored_invalid is not None
            assert stored_invalid.cached_content == 'trojan://secret@example.com:443#Keep'
            assert stored_invalid.last_updated_at == old_timestamp.replace(tzinfo=None)
            stored_failed_rules = await db.get(RuleSource, failed_rule_id)
            assert stored_failed_rules is not None
            assert stored_failed_rules.content == 'DOMAIN,keep.example,DIRECT\n'
            assert stored_failed_rules.last_updated_at == old_timestamp.replace(tzinfo=None)
            stored_rules = await db.get(RuleSource, rule_id)
            assert stored_rules is not None
            assert stored_rules.content == 'DOMAIN,fresh.example,DIRECT\n'
            assert stored_rules.last_updated_at is not None

        assert requests == {'/invalid.txt': 1, '/missing.txt?token=do-not-log': 1, '/rules.txt': 1}
        assert 'Automatic subscription refresh failed:' in caplog.text
        assert 'Automatic rule refresh failed:' in caplog.text
        assert 'do-not-log' not in caplog.text
    finally:
        await engine.dispose()

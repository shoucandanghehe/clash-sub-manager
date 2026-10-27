"""FastAPI application wiring."""

import asyncio
import os
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .. import __version__
from ..core.singbox import SING_BOX_113_VERSION, SING_BOX_114_VERSION, SingBoxArtifactStore, SingBoxValidator
from ..core.updates import run_auto_updates
from ..db import create_engine, default_db_path, default_db_url, init_db, normalize_async_db_url
from .routes import api_router

WEBUI_STATIC = Path(__file__).resolve().parent.parent / 'static' / 'webui'
WEBUI_DEV_DIST = Path(__file__).resolve().parents[3] / 'webui' / 'dist'


def _resolve_webui_dir() -> Path | None:
    """Prefer packaged assets, but fall back to a local frontend build during development."""

    for candidate in (WEBUI_STATIC, WEBUI_DEV_DIST):
        if (candidate / 'index.html').is_file():
            return candidate
    return None


def _build_lifespan(db_url: str) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(db_url)
        session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(engine, expire_on_commit=False)
        app.state.db_url = db_url
        app.state.engine = engine
        app.state.session_factory = session_factory
        await init_db(engine)
        update_task = asyncio.create_task(run_auto_updates(session_factory), name='automatic-source-updates')
        try:
            yield
        finally:
            update_task.cancel()
            try:
                with suppress(asyncio.CancelledError):
                    await update_task
            finally:
                await engine.dispose()

    return lifespan


def create_app(
    *,
    db_url: str | None = None,
    sing_box_binary: str | Path | None = None,
    sing_box_sha256: str | None = None,
    sing_box_validators: Sequence[SingBoxValidator] = (),
    sing_box_artifact_dir: str | Path | None = None,
) -> FastAPI:
    """Create the app with independently pinned sing-box 1.13 and 1.14 validators."""

    normalized_db_url = normalize_async_db_url(db_url or default_db_url())
    app = FastAPI(title='Clash Sub Manager', version=__version__, lifespan=_build_lifespan(normalized_db_url))
    artifact_dir = Path(
        sing_box_artifact_dir
        or os.environ.get('CLASH_SUB_MANAGER_SING_BOX_ARTIFACT_DIR')
        or default_db_path().parent / 'sing-box'
    )
    app.state.sing_box_store = SingBoxArtifactStore(artifact_dir)
    validators = {validator.compatibility_version: validator for validator in sing_box_validators}
    for version, binary, digest in (
        (
            SING_BOX_113_VERSION,
            sing_box_binary or os.environ.get('CLASH_SUB_MANAGER_SING_BOX_BINARY'),
            sing_box_sha256 or os.environ.get('CLASH_SUB_MANAGER_SING_BOX_SHA256'),
        ),
        (
            SING_BOX_114_VERSION,
            os.environ.get('CLASH_SUB_MANAGER_SING_BOX_114_BINARY'),
            os.environ.get('CLASH_SUB_MANAGER_SING_BOX_114_SHA256'),
        ),
    ):
        if version not in validators and binary is not None and digest:
            validators[version] = SingBoxValidator(Path(binary), digest, compatibility_version=version)
    app.state.sing_box_validators = validators
    app.include_router(api_router)
    webui_dir = _resolve_webui_dir()
    if webui_dir is not None:
        app.mount('/ui', StaticFiles(directory=webui_dir, html=True), name='webui')
    return app


app = create_app()

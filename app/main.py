from __future__ import annotations

from fastapi import FastAPI

from app.api.routes import router
from app.core.config import Settings, get_settings
from app.core.database import Base, build_session_factory, get_db
from app.services.generation_store import JsonGenerationStore
from app.services.llm import GenerationService
from app.services.parser import CT200Parser
from app.services.selections import SelectionService
from app.services.staleness import StalenessService
from app.services.versioning import VersioningService


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    engine, session_factory = build_session_factory(settings.database_url)
    Base.metadata.create_all(bind=engine)

    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="Versioned CT-200 document tree with QA generation and traceability staleness detection.",
    )

    def app_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = app_db
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.parser = CT200Parser(
        ocr_enabled=settings.ocr_enabled,
        ocr_min_text_chars=settings.ocr_min_text_chars,
    )
    app.state.versioning_service = VersioningService(app.state.parser)
    app.state.selection_service = SelectionService()
    app.state.generation_store = JsonGenerationStore(settings.generated_store_dir)
    app.state.generation_service = GenerationService(settings, app.state.generation_store)
    app.state.staleness_service = StalenessService()
    app.include_router(router)
    return app


app = create_app()

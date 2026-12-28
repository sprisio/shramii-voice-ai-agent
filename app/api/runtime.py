"""Create a single isolated runtime per API process."""

from contextlib import contextmanager
from uuid import uuid4

from app.core.clock import BusinessClock
from app.graph.checkpoint import checkpoints
from app.graph.service import Workflow
from app.rag.index import Search
from app.services.extraction import Gemini
from app.services.observability import Observer, client_for
from scripts.call_simulator import demo
from scripts.decision import Example


@contextmanager
def runtime(settings):
    clock = BusinessClock(settings.business_timezone)
    with (
        demo(settings, clock.tomorrow(), isolated_id=settings.api_cohort or uuid4()) as (
            factory,
            db,
        ),
        checkpoints(factory.kw["bind"]) as saver,
    ):
        model = Gemini(settings) if settings.api_provider == "gemini" else None
        client = client_for(settings)
        try:
            yield Workflow(
                saver,
                db=db,
                factory=factory,
                clock=clock,
                settings=settings,
                provider=model or Example(),
                search=Search(),
                generation=model,
                observer=Observer(db, settings, client),
            )
        finally:
            if client:
                client.close()

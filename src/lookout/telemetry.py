"""Minimal OpenTelemetry tracing.

Spans that belong to a tenant, target or discovery run carry these attributes so a
trace backend can pull up everything for one watch:

- `lookout.tenant_id`
- `lookout.target_id`
- `lookout.run_id`

PR 27 builds one trace per target on top of this.
"""

from collections.abc import Generator, Mapping
from contextlib import contextmanager
from uuid import UUID

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
from opentelemetry.trace import Span, Tracer
from opentelemetry.util.types import AttributeValue

from lookout import __version__
from lookout.settings import Settings

TENANT_ID = "lookout.tenant_id"
TARGET_ID = "lookout.target_id"
RUN_ID = "lookout.run_id"

_TRACER_NAME = "lookout"


def configure_tracing(settings: Settings, service_name: str) -> TracerProvider:
    """Install the global tracer provider. Call once per process, at startup.

    With `OTEL_TRACES_EXPORTER=none` (the default) spans are created and dropped.
    """
    resource = Resource.create(
        {
            "service.name": settings.otel_service_name or service_name,
            "service.version": __version__,
        }
    )
    provider = TracerProvider(resource=resource)
    match settings.otel_traces_exporter:
        case "otlp":
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                OTLPSpanExporter,
            )

            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        case "console":
            provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
        case "none":
            pass
    trace.set_tracer_provider(provider)
    return provider


@contextmanager
def start_span(
    name: str,
    *,
    tenant_id: UUID | None = None,
    target_id: str | None = None,
    run_id: str | None = None,
    attributes: Mapping[str, AttributeValue] | None = None,
    tracer: Tracer | None = None,
) -> Generator[Span]:
    """Start a span as the current span, tagged with whichever Lookout IDs are known."""
    attrs: dict[str, AttributeValue] = dict(attributes or {})
    if tenant_id is not None:
        attrs[TENANT_ID] = str(tenant_id)
    if target_id is not None:
        attrs[TARGET_ID] = target_id
    if run_id is not None:
        attrs[RUN_ID] = run_id
    active = tracer or trace.get_tracer(_TRACER_NAME, __version__)
    with active.start_as_current_span(name, attributes=attrs) as span:
        yield span

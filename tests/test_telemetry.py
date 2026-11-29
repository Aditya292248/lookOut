from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from lookout.ids import new_id
from lookout.telemetry import RUN_ID, TARGET_ID, TENANT_ID, start_span


def test_spans_carry_lookout_ids() -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test")
    tenant_id = new_id()

    with (
        start_span(
            "discovery.run",
            tenant_id=tenant_id,
            target_id="tgt_01",
            run_id="run_01",
            attributes={"lookout.source": "example"},
            tracer=tracer,
        ),
        start_span("offer.read", tenant_id=tenant_id, target_id="tgt_01", tracer=tracer),
    ):
        pass

    read, run = exporter.get_finished_spans()
    assert run.name == "discovery.run"
    assert dict(run.attributes or {}) == {
        TENANT_ID: str(tenant_id),
        TARGET_ID: "tgt_01",
        RUN_ID: "run_01",
        "lookout.source": "example",
    }
    assert read.parent is not None
    assert run.context is not None
    assert read.parent.span_id == run.context.span_id
    assert RUN_ID not in (read.attributes or {})
    assert TENANT_ID == "lookout.tenant_id"
    assert TARGET_ID == "lookout.target_id"
    assert RUN_ID == "lookout.run_id"

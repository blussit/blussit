"""Optional OpenTelemetry tracing (FastAPI requests, MongoDB commands, outbound httpx calls).

OFF by default and costs nothing when off. To turn it on:
  1. build the image with the extra packages:  INSTALL_OTEL=1 scripts/deploy-lightsail.sh
  2. set in the production env:  OTEL_ENABLED=true
       OTEL_EXPORTER_OTLP_ENDPOINT=https://<collector-or-vendor>     (OTLP over HTTP)
       OTEL_EXPORTER_OTLP_HEADERS=Authorization=Basic%20<token>      (vendor auth)
       OTEL_TRACES_SAMPLE_RATIO=0.05                                  (default 5%)
A free tier (Grafana Cloud, Axiom, Honeycomb) is enough at this size; self-hosting a collector does not fit
on the 2 GB VM. Spans carry route templates, never customer data (health/metrics are excluded; request bodies
and query strings are not recorded). If the packages are missing the app logs one warning and runs normally.
"""
import logging
import os

from app.core.config import settings

logger = logging.getLogger(__name__)


def init_telemetry(app) -> bool:
    if not settings.OTEL_ENABLED:
        return False
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        from opentelemetry.instrumentation.pymongo import PymongoInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
    except ImportError as exc:
        logger.warning("OTEL_ENABLED is set but the OpenTelemetry packages are not installed (%s) — tracing stays off. Build with INSTALL_OTEL=1.", exc)
        return False
    resource = Resource.create({
        "service.name": f"blussit-{os.environ.get('RUN_MODE', 'api')}",
        "deployment.environment": settings.APP_ENV,
    })
    provider = TracerProvider(resource=resource, sampler=ParentBased(TraceIdRatioBased(float(settings.OTEL_TRACES_SAMPLE_RATIO))))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))  # endpoint + headers come from the standard OTEL_EXPORTER_OTLP_* env vars
    trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(app, excluded_urls="api/health,api/ready,api/metrics")
    PymongoInstrumentor().instrument()
    HTTPXClientInstrumentor().instrument()
    logger.warning("OpenTelemetry tracing on (sample ratio %s).", settings.OTEL_TRACES_SAMPLE_RATIO)
    return True

"""OpenTelemetry tracing and LangSmith integration."""

from __future__ import annotations

import logging
import os
from typing import Any

from opentelemetry import trace

from devagent.core.config import Settings, get_secret

logger = logging.getLogger(__name__)
_configured = False


def get_tracer(name: str = "devagent") -> trace.Tracer:
    return trace.get_tracer(name)


def setup_telemetry(settings: Settings, app: Any | None = None) -> None:
    """Configure tracing exporters once per process."""
    global _configured
    mon = settings.monitoring
    if mon.langsmith_enabled:
        api_key = get_secret(mon.langsmith_api_key_env, required=False)
        if api_key:
            os.environ.setdefault("LANGSMITH_TRACING", "true")
            os.environ.setdefault("LANGSMITH_API_KEY", api_key)
            os.environ.setdefault("LANGSMITH_PROJECT", mon.langsmith_project)
            os.environ.setdefault("LANGSMITH_ENDPOINT", mon.langsmith_endpoint)
            try:
                import litellm

                if "langsmith" not in litellm.success_callback:
                    litellm.success_callback.append("langsmith")
            except Exception as exc:  # pragma: no cover - optional integration
                logger.warning("LangSmith callback not enabled: %s", exc)
        else:
            logger.warning("LangSmith enabled but %s is not set", mon.langsmith_api_key_env)

    if not mon.otel_enabled or _configured:
        return
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import (
        BatchSpanProcessor,
        ConsoleSpanExporter,
        SimpleSpanProcessor,
    )

    provider = TracerProvider(resource=Resource.create({"service.name": mon.otel_service_name}))
    if mon.otel_exporter == "otlp":
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        endpoint = mon.otel_endpoint.rstrip("/") + "/v1/traces"
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    elif mon.otel_exporter == "console":
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    trace.set_tracer_provider(provider)
    if app is not None:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app, excluded_urls="health")
    _configured = True

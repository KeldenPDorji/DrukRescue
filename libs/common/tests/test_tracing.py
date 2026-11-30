import os
import subprocess
import sys

# In its own process: the tracer provider is global and can only be set once.
SCRIPT = """
import logging, threading
logging.disable(logging.CRITICAL)
from fastapi.testclient import TestClient
from opentelemetry import metrics, trace
from drukcommon import create_app

app = create_app(service="demo", title="Demo")
with TestClient(app) as client:
    client.get("/healthz")
    provider = trace.get_tracer_provider()
    print(len(provider._active_span_processor._span_processors),
          sorted(t.name for t in threading.enumerate() if t.name.startswith("Otel")),
          type(metrics.get_meter_provider()).__name__, flush=True)
import os; os._exit(0)
"""


def test_exactly_one_trace_exporter_and_no_metric_or_log_exporter():
    """FastAPI must not add its own exporters next to ours (see create_app)."""
    env = {**os.environ, "SERVICE_NAME": "demo", "EVENTS_BACKEND": "memory",
           "OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:9"}
    out = subprocess.run([sys.executable, "-W", "ignore", "-c", SCRIPT], env=env, capture_output=True, text=True, timeout=60)  # noqa: S603
    assert out.stdout.strip() == "1 ['OtelBatchSpanRecordProcessor'] _ProxyMeterProvider", out.stderr

"""Generate an opt-in OpenTelemetry auto-instrumentation bundle for a Docker Compose repo.

The generator never executes target repository code and never edits its original Dockerfiles.
It creates companion Dockerfiles and a Compose override that the user must explicitly apply.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

import yaml

JAVA_AGENT_VERSION = "2.13.3"


def _safe_name(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]+", "-", value).strip("-.") or "service"


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _detect_language(context: Path) -> str | None:
    if any((context / name).exists() for name in ("pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle")):
        return "java"
    if (context / "package.json").exists():
        return "nodejs"
    if any((context / name).exists() for name in ("requirements.txt", "pyproject.toml", "Pipfile", "setup.py")):
        return "python"
    # Monorepos: inspect one level down, but avoid node_modules and virtualenvs.
    try:
        children = [p for p in context.iterdir() if p.is_dir() and p.name not in {".git", "node_modules", ".venv", "venv", "vendor"}]
    except OSError:
        children = []
    for child in children[:40]:
        lang = _detect_language(child)
        if lang:
            return lang
    return None


def _resolve_context(repo: Path, build) -> Path | None:
    if isinstance(build, str):
        raw = build
    elif isinstance(build, dict):
        raw = build.get("context", ".")
    else:
        return None
    p = (repo / raw).resolve()
    try:
        p.relative_to(repo.resolve())
    except ValueError:
        return None
    return p if p.is_dir() else None


def _dockerfile_for(context: Path, build) -> Path:
    name = build.get("dockerfile", "Dockerfile") if isinstance(build, dict) else "Dockerfile"
    p = (context / name).resolve()
    try:
        p.relative_to(context.resolve())
    except ValueError:
        return context / "__invalid_external_dockerfile__"
    return p


def _sitecustomize() -> str:
    return '''"""MicroRCA OpenTelemetry bootstrap. Loaded before the Python application."""
import os
try:
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
    from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
    from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
    from opentelemetry._logs import set_logger_provider
    from opentelemetry.instrumentation.logging import LoggingInstrumentor
    resource = Resource.create({"service.name": os.getenv("OTEL_SERVICE_NAME", "unknown-python-service")})
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    lp = LoggerProvider(resource=resource)
    lp.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
    set_logger_provider(lp)
    import logging
    logging.getLogger().addHandler(LoggingHandler(level=logging.NOTSET, logger_provider=lp))
    LoggingInstrumentor().instrument(set_logging_format=True)
    # Instrument common frameworks/drivers when installed. Missing optional libraries are ignored.
    _instrumentors = [
        ("opentelemetry.instrumentation.requests", "RequestsInstrumentor"),
        ("opentelemetry.instrumentation.urllib3", "URLLib3Instrumentor"),
        ("opentelemetry.instrumentation.flask", "FlaskInstrumentor"),
        ("opentelemetry.instrumentation.django", "DjangoInstrumentor"),
        ("opentelemetry.instrumentation.fastapi", "FastAPIInstrumentor"),
        ("opentelemetry.instrumentation.sqlalchemy", "SQLAlchemyInstrumentor"),
        ("opentelemetry.instrumentation.psycopg2", "Psycopg2Instrumentor"),
        ("opentelemetry.instrumentation.redis", "RedisInstrumentor"),
        ("opentelemetry.instrumentation.pymongo", "PymongoInstrumentor"),
    ]
    import importlib
    for module, cls in _instrumentors:
        try:
            getattr(importlib.import_module(module), cls)().instrument()
        except Exception:
            pass
except Exception as exc:
    # Never prevent the application from starting if telemetry setup fails.
    try:
        print("[MicroRCA OpenTelemetry] bootstrap skipped:", exc)
    except Exception:
        pass
'''


def _collector_config() -> str:
    return '''receivers:
  otlp:
    protocols:
      grpc:
        endpoint: 0.0.0.0:4317
      http:
        endpoint: 0.0.0.0:4318
processors:
  memory_limiter:
    check_interval: 1s
    limit_mib: 512
  batch:
    timeout: 5s
exporters:
  prometheus:
    endpoint: 0.0.0.0:8889
    resource_to_telemetry_conversion:
      enabled: true
  otlp/tempo:
    endpoint: tempo:4317
    tls:
      insecure: true
  otlphttp/loki:
    endpoint: http://loki:3100/otlp
    tls:
      insecure: true
  debug:
    verbosity: basic
service:
  pipelines:
    traces:
      receivers: [otlp]
      processors: [memory_limiter, batch]
      exporters: [otlp/tempo, debug]
    metrics:
      receivers: [otlp]
      processors: [memory_limiter, batch]
      exporters: [prometheus, debug]
    logs:
      receivers: [otlp]
      processors: [memory_limiter, batch]
      exporters: [otlphttp/loki, debug]
'''


def _observability_services(bundle: Path) -> dict:
    return {
        "microrca-otel-collector": {
            "image": "otel/opentelemetry-collector-contrib:0.120.0",
            "command": ["--config=/etc/otelcol-contrib/config.yaml"],
            "volumes": [f"{bundle.as_posix()}/otel-collector.yaml:/etc/otelcol-contrib/config.yaml:ro"],
            "ports": ["4317:4317", "4318:4318", "8889:8889"],
            "depends_on": ["microrca-tempo", "microrca-loki"],
            "restart": "unless-stopped",
        },
        "microrca-prometheus": {
            "image": "prom/prometheus:v3.2.1",
            "command": ["--config.file=/etc/prometheus/prometheus.yml", "--storage.tsdb.retention.time=7d"],
            "volumes": [f"{bundle.as_posix()}/prometheus.yaml:/etc/prometheus/prometheus.yml:ro"],
            "ports": ["9090:9090"],
            "depends_on": ["microrca-otel-collector"],
            "restart": "unless-stopped",
        },
        "microrca-loki": {
            "image": "grafana/loki:3.4.2",
            "command": ["-config.file=/etc/loki/local-config.yaml"],
            "ports": ["3100:3100"],
            "restart": "unless-stopped",
        },
        "microrca-tempo": {
            "image": "grafana/tempo:2.7.2",
            "command": ["-config.file=/etc/tempo.yaml"],
            "volumes": [f"{bundle.as_posix()}/tempo.yaml:/etc/tempo.yaml:ro"],
            "ports": ["3200:3200"],
            "restart": "unless-stopped",
        },
    }


def generate_bundle(repo_path: str | os.PathLike, output_dir: str = ".microrca-otel") -> dict:
    repo = Path(repo_path).resolve()
    compose_path = next((p for p in (repo / "compose.yaml", repo / "compose.yml", repo / "docker-compose.yml", repo / "docker-compose.yaml") if p.is_file()), None)
    if not compose_path:
        raise ValueError("Automatic setup currently requires a Docker Compose file. For Kubernetes, use the OpenTelemetry Operator setup guide.")
    try:
        compose = yaml.safe_load(_read_text(compose_path)) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"Could not parse {compose_path.name}: {exc}") from exc
    services = compose.get("services") or {}
    if not isinstance(services, dict) or not services:
        raise ValueError("No services were found in the Compose file.")

    bundle = (repo / output_dir).resolve()
    try:
        bundle.relative_to(repo)
    except ValueError:
        raise ValueError("Output directory must be inside the repository.")
    bundle.mkdir(parents=True, exist_ok=True)
    override = {"services": {}}
    detected, unsupported = [], []
    context_seen = set()
    for service_name, spec in services.items():
        if not isinstance(spec, dict) or not spec.get("build"):
            if isinstance(spec, dict) and spec.get("image"):
                unsupported.append({"service": service_name, "reason": "image-only service: rebuild with instrumentation dependencies or use an image-specific agent"})
            continue
        context = _resolve_context(repo, spec["build"])
        if context is None:
            unsupported.append({"service": service_name, "reason": "build context is missing or outside the repository"})
            continue
        language = _detect_language(context)
        if language not in {"python", "nodejs", "java"}:
            unsupported.append({"service": service_name, "reason": "language not automatically detected (supported: Python, Node.js, Java)"})
            continue
        original_df = _dockerfile_for(context, spec["build"])
        if not original_df.is_file():
            unsupported.append({"service": service_name, "reason": f"Dockerfile not found: {original_df.name}"})
            continue
        safe = _safe_name(service_name)
        # Generated files live in the build context so Docker COPY paths remain valid.
        generated_dir = context / ".microrca-otel"
        generated_dir.mkdir(exist_ok=True)
        companion = generated_dir / f"Dockerfile.{safe}"
        source = _read_text(original_df).rstrip() + "\n\n# --- MicroRCA OpenTelemetry auto-instrumentation ---\n"
        if language == "python":
            packages = "opentelemetry-api opentelemetry-sdk opentelemetry-exporter-otlp-proto-http opentelemetry-instrumentation-logging opentelemetry-instrumentation-requests opentelemetry-instrumentation-urllib3 opentelemetry-instrumentation-flask opentelemetry-instrumentation-django opentelemetry-instrumentation-fastapi opentelemetry-instrumentation-sqlalchemy opentelemetry-instrumentation-psycopg2 opentelemetry-instrumentation-redis opentelemetry-instrumentation-pymongo"
            source += f"RUN python -m pip install --no-cache-dir {packages}\n"
            source += "COPY .microrca-otel/sitecustomize.py /opt/microrca-otel/sitecustomize.py\n"
            source += 'ENV PYTHONPATH="/opt/microrca-otel:${PYTHONPATH}"\n'
            override_env = {"OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED": "true"}
            (generated_dir / "sitecustomize.py").write_text(_sitecustomize(), encoding="utf-8")
        elif language == "nodejs":
            source += "RUN npm install --no-save @opentelemetry/auto-instrumentations-node\n"
            override_env = {"NODE_OPTIONS": "--require @opentelemetry/auto-instrumentations-node/register"}
        else:
            source += f"ADD https://github.com/open-telemetry/opentelemetry-java-instrumentation/releases/download/v{JAVA_AGENT_VERSION}/opentelemetry-javaagent.jar /opt/microrca-otel/opentelemetry-javaagent.jar\n"
            override_env = {"JAVA_TOOL_OPTIONS": "-javaagent:/opt/microrca-otel/opentelemetry-javaagent.jar"}
        companion.write_text(source + "\n", encoding="utf-8")
        build_cfg = spec["build"]
        context_rel = Path(os.path.relpath(context, repo)).as_posix()
        dockerfile_rel = Path(os.path.relpath(companion, context)).as_posix()
        override_build = dict(build_cfg) if isinstance(build_cfg, dict) else {}
        override_build.pop("dockerfile_inline", None)
        override_build.update({"context": context_rel or ".", "dockerfile": dockerfile_rel})
        env = {
            "OTEL_SERVICE_NAME": service_name,
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://microrca-otel-collector:4318",
            "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
            "OTEL_TRACES_EXPORTER": "otlp",
            "OTEL_METRICS_EXPORTER": "otlp",
            "OTEL_LOGS_EXPORTER": "otlp",
            "OTEL_RESOURCE_ATTRIBUTES": f"service.namespace=microrca,service.version=unknown,deployment.environment=observed",
            **override_env,
        }
        override["services"][service_name] = {"build": override_build, "environment": env, "depends_on": {"microrca-otel-collector": {"condition": "service_started"}}}
        detected.append({"service": service_name, "language": language, "dockerfile": str(companion.relative_to(repo).as_posix()), "method": "build-time auto-instrumentation"})
        context_seen.add(str(context))

    if not detected:
        raise ValueError("No supported build-based Python, Node.js or Java services were detected. See unsupported_services in the setup report.")

    override["services"].update(_observability_services(Path(output_dir)))
    override_path = bundle / "docker-compose.microrca.yml"
    override_path.write_text(yaml.safe_dump(override, sort_keys=False, allow_unicode=True), encoding="utf-8")
    # Runtime RCA config consumed by MicroRCA on the host after the instrumented stack starts.
    app_services = {item["service"] for item in detected}
    runtime_edges = []
    for service_name, spec in services.items():
        if service_name not in app_services or not isinstance(spec, dict):
            continue
        deps = spec.get("depends_on", []) or []
        deps = list(deps.keys()) if isinstance(deps, dict) else deps
        for dependency in deps:
            if dependency in app_services:
                runtime_edges.append([service_name, dependency])
    telemetry_config = {
        "prometheus_url": "http://localhost:9090",
        "loki_url": "http://localhost:3100",
        "tempo_url": "http://localhost:3200",
        "services": [item["service"] for item in detected],
        "edges": runtime_edges,
        "service_label": "service_name",
        "step": 15, "baseline_s": 600, "recent_s": 120, "settle_s": 30,
        "max_traces": 100,
        "queries": {
            "cpu": 'sum(rate(process_cpu_time_seconds_total{{service_label}="{service}"}[1m])) * 1000',
            "latency": 'histogram_quantile(0.95, sum(rate(http_server_request_duration_seconds_bucket{{service_label}="{service}"}[1m])) by (le)) * 1000',
            "error_rate": 'sum(rate(http_server_request_duration_seconds_count{{service_label}="{service}",http_response_status_code=~"5.."}[1m])) / clamp_min(sum(rate(http_server_request_duration_seconds_count{{service_label}="{service}"}[1m])), 1e-9)'
        }
    }
    (bundle / "telemetry.example.json").write_text(json.dumps(telemetry_config, indent=2), encoding="utf-8")
    (bundle / "otel-collector.yaml").write_text(_collector_config(), encoding="utf-8")
    (bundle / "prometheus.yaml").write_text("global:\n  scrape_interval: 15s\nscrape_configs:\n  - job_name: microrca-otel-collector\n    static_configs:\n      - targets: ['microrca-otel-collector:8889']\n", encoding="utf-8")
    (bundle / "tempo.yaml").write_text("server:\n  http_listen_port: 3200\ndistributor:\n  receivers:\n    otlp:\n      protocols:\n        grpc:\n          endpoint: 0.0.0.0:4317\nstorage:\n  trace:\n    backend: local\n    local:\n      path: /tmp/tempo/traces\n    wal:\n      path: /tmp/tempo/wal\n", encoding="utf-8")
    (bundle / "README.md").write_text(f'''# MicroRCA automatic instrumentation bundle\n\nDetected services: {len(detected)}\n\n## Review before running\n\nThis bundle creates companion Dockerfiles; it does not overwrite original Dockerfiles or execute repository code. Review generated Dockerfiles and the Compose override before applying. A rebuild downloads language instrumentation packages and OpenTelemetry images.\n\n## Start the instrumented application\n\nFrom the repository root:\n\n```bash\ndocker compose -f {compose_path.name} -f {output_dir}/docker-compose.microrca.yml up --build\n```\n\nIf your Compose file has a different name, substitute it above.\n\n## Endpoints\n\n- OTLP gRPC: `localhost:4317`\n- OTLP HTTP: `localhost:4318`\n- Prometheus: `http://localhost:9090`\n- Loki: `http://localhost:3100`\n- Tempo: `http://localhost:3200`\n\n## Detected services\n\n{chr(10).join(f'- {x["service"]}: {x["language"]} ({x["method"]})' for x in detected)}\n\n## Not automatically instrumented\n\n{chr(10).join(f'- {x["service"]}: {x["reason"]}' for x in unsupported) or '- None'}\n\nImage-only services and unsupported languages are not modified. They need an instrumented image or an appropriate runtime agent. Database-level metrics may also require database exporters. This setup does not automatically guarantee that every custom business event is captured. Verify telemetry before relying on an RCA result.\n\n## Rollback\n\nStop using the override file and restart the original Compose project. Original Dockerfiles remain unchanged; generated companion files can be removed after stopping the instrumented stack.\n''', encoding="utf-8")
    report = {"bundle_dir": str(bundle), "compose_file": compose_path.name, "compose_override": str(override_path), "telemetry_config_template": str(bundle / "telemetry.example.json"), "detected_services": detected, "unsupported_services": unsupported,
              "telemetry_endpoints": {"otlp_grpc": "localhost:4317", "otlp_http": "localhost:4318", "prometheus": "http://localhost:9090", "loki": "http://localhost:3100", "tempo": "http://localhost:3200"},
              "requires_review": True, "original_dockerfiles_modified": False}
    (bundle / "setup-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report

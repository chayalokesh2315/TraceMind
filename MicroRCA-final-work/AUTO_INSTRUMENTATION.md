# Automatic backend instrumentation

MicroRCA can generate an opt-in OpenTelemetry setup for Docker Compose repositories. It currently detects build-based Python, Node.js and Java services, creates companion Dockerfiles, and adds an OpenTelemetry Collector plus Prometheus, Loki and Tempo.

## Safety and scope

- The repository is inspected; its application code is never run by the generator.
- Original Dockerfiles are not overwritten. Companion Dockerfiles are created under each build context's `.microrca-otel` directory.
- The generated Compose override must be reviewed and explicitly started by the operator.
- Image-only services and unsupported languages are reported as not automatically instrumented.
- Auto-instrumentation captures common framework/client activity, not every custom business event. Database internals may need exporters. Verify received telemetry.

## Runtime flow

Application SDKs/agents -> OTLP -> OpenTelemetry Collector -> Prometheus (metrics), Loki (logs), Tempo (traces). MicroRCA's RCA engine still needs configured data-source adapters to query these backends and correlate their records with the repository dependency graph; generating this bundle alone does not complete that query integration.

## Start

Use the command in the generated `.microrca-otel/README.md` from the target repository root. To roll back, stop the stack and run the original Compose file without the MicroRCA override.

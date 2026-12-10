# MicroRCA LLM Investigation and Recovery

## What changed

The original anomaly scoring and root-cause ranking remain the first stage. New modules add graph-aware context, LLM investigation, approval-gated recovery planning and post-fix verification.

## Flow

1. `microrca/dependency_graph.py` converts the incident adjacency matrix into caller-to-dependency nodes and edges.
2. `microrca/causal_analysis.py` traces callers affected by one or more root candidates.
3. `microrca/llm/context_builder.py` creates a bounded JSON context with ranked suspects, symptoms, observed errors, dependency relationships, per-service baseline/incident telemetry summaries, static repository findings, redacted finding-adjacent source excerpts and recent commits.
4. `microrca/llm/llm_client.py` calls OpenAI, Anthropic, Gemini or Ollama using standard-library HTTP requests.
5. `microrca/llm/incident_analyzer.py` requests a structured diagnosis and recovery plan.
6. `microrca/llm/response_validator.py` validates the response and rejects service names that are not part of the incident.
7. `microrca/recovery/recovery_planner.py` turns proposals into an approval-gated plan.
8. `microrca/recovery/action_executor.py` records approval/rejection. Execution is deliberately disabled; LLM-generated shell commands are never run.
9. `microrca/recovery/verification.py` compares before/after latency, error-rate and CPU measurements. This is a heuristic and requires equivalent measurement windows.

## Configure a provider

Copy `.env.example` to `.env` and set one of:

### OpenAI

```env
LLM_PROVIDER=openai
LLM_API_KEY=your_key
LLM_MODEL=gpt-4.1-mini
```

### Anthropic

```env
LLM_PROVIDER=anthropic
LLM_API_KEY=your_key
LLM_MODEL=your_model
```

### Gemini

```env
LLM_PROVIDER=gemini
LLM_API_KEY=your_key
LLM_MODEL=gemini-2.5-flash
```

### Ollama

```env
LLM_PROVIDER=ollama
LLM_MODEL=llama3.1
LLM_BASE_URL=http://localhost:11434
```

Ollama does not require an API key. Model names are provider-dependent; set a model available to your account or local installation.

## Use it

1. Start the testbed and dashboard using the existing README instructions.
2. Open an incident.
3. Choose **Generate AI recovery plan** and review the data-sharing confirmation.
4. Inspect the root-cause assessment, evidence, hypotheses, propagation path and proposed recovery actions.
5. Approve or reject individual recommendations. Approval records review only; apply changes manually.
6. Enter before/after measurements in **Post-fix verification** to evaluate recovery.

## API routes

- `POST /api/ai-recovery` with `{ "id": "live-000", "drop": [] }`: runs LLM investigation and stores the plan in process memory.
- `POST /api/recovery/approve` with `{ "id": "live-000", "action_id": "action-1", "approved": true }`: records approval/rejection.
- `POST /api/recovery/verify` with `{ "id": "live-000", "before": { "latency": 100 }, "after": { "latency": 50 } }`: compares before/after values.

All routes require the dashboard session and JSON content type. Recovery plans are currently held in memory and are lost when the dashboard process restarts.

## Data handling and limitations

- An LLM request can include service names, diagnosis scores, metrics summaries, symptoms, error observations, dependency relationships, static findings, recent commit metadata and small source excerpts around findings.
- Source excerpts are bounded and common credential patterns are redacted, but redaction is not guaranteed to detect every secret. Review repository and incident data before using a hosted provider.
- Repository text is treated as untrusted input and is never executed.
- The LLM may be wrong or may return incomplete output. The validator checks response shape and incident service names, not factual correctness.
- The system does not execute shell commands, restart services, deploy code, modify configuration or mutate databases.
- Live API compatibility with the selected provider has not been verified in this environment. Run a real provider smoke test with a test incident before relying on it.


## AI review of repository scan findings

The Repository page uses the same provider-independent LLM client as incident investigation. First run the static repository scan, then click **Analyze actual code with AI** on a finding. The server sends the rule metadata and a bounded, redacted excerpt around the finding to the configured provider. The model returns a structured assessment, code-specific explanation, cause, impact, recommended fix, optional corrected code, and regression-test ideas. This is an on-demand action: no code is sent to the provider until the button is clicked. The analysis is advisory, cached for the current scan, and never applied automatically. The scanner and AI reviewer never execute repository code.

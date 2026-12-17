# LLM Integration

**Single adapter:** `src.llm.adapters.LLMAdapter`  
**Process-wide instance:** `src.llm.adapters.get_adapter()`  
**Route entry point:** `src.api.routes._local_llm()`, which returns only this adapter.

All model calls use one provider-neutral interface:

```python
adapter.generate(prompt, system=None, **kwargs) -> str
adapter.stream(prompt, system=None, **kwargs)
adapter.tool_call(request) -> {"engine", "operation", "parameters"}
adapter.chat_completion(messages, **kwargs)
adapter.chat_completion_stream(messages, **kwargs)
```

Routes and agents do not construct `LocalClient`, `OpenAIClient`, or `ClaudeClient`.
Concrete providers implement the repo-internal `generate`, `stream`, `tool_call`
surface; the adapter renders system + user messages into one prompt.

## Providers

`_build_client()` constructs **one** client per adapter:

- **`local`:** `src.llm.local_client.LocalClient`, an OpenAI-compatible
  chat-completions endpoint. No API key is required unless the gateway needs one.
- **`openai`:** `src.llm.openai_client.OpenAIClient`, requiring `OPENAI_API_KEY`.
- **`claude` / `anthropic`:** `src.llm.claude_client.ClaudeClient`, requiring
  `ANTHROPIC_API_KEY`. `claude` is normalized to `anthropic`.

### Provider selection

Selection precedence:

1. Constructor `provider=`
2. `LLM_PROVIDER`
3. `TRINITY_MODEL_PROVIDER`
4. `MODEL_PROVIDER`
5. `config/model_config.yaml` `default_provider`
6. `local`

Accepted provider names: `local`, `openai`, `claude`, `anthropic`. Unknown
providers fail clearly. **Changing `default_provider` in `config/model_config.yaml`
or `LLM_PROVIDER` changes which client `_build_client()` constructs.** The shipped
config currently selects `openai`; no live provider credentials are included.

## Environment

### Shared / local

| Variable | Purpose |
|---|---|
| `LLM_PROVIDER` | Provider override: `local`, `openai`, `claude`, `anthropic`. |
| `TRINITY_MODEL_PROVIDER` | Alternate provider override. |
| `MODEL_PROVIDER` | Alternate provider override. |
| `TRINITY_MODEL_ENDPOINT` | Full local OpenAI-compatible `chat/completions` URL. |
| `LLM_BASE_URL` | Fallback local OpenAI-compatible URL when `TRINITY_MODEL_ENDPOINT` is unset. |
| `TRINITY_MODEL_NAME` | Local model ID; takes precedence over `LLM_MODEL_NAME`. |
| `LLM_MODEL_NAME` | Local model ID fallback. |
| `TRINITY_MODEL_API_KEY` | Optional local gateway bearer token. |
| `LLM_MODEL_NAME` | Adapter display name fallback; `local-model` default. |

### OpenAI

- `OPENAI_API_KEY`
- `OPENAI_MODEL` (falls back to `providers.openai.model_id`, `gpt-4o-mini`)
- `providers.openai.max_tokens`, `temperature`, `top_p` in `config/model_config.yaml`
- Constructor `model=` / adapter `model_name=` overrides model selection where accepted.

### Claude

- `ANTHROPIC_API_KEY`
- `ANTHROPIC_MODEL` (falls back to `providers.anthropic.model_id`)
- `providers.anthropic.max_tokens`, `temperature`, `top_p`
- `ClaudeClient` uses the Anthropic Messages API.

## Plan validation

`src.intelligence.plan.validate_plan(plan)` validates:

- Non-empty bounded node list, unique ids, `id`, `engine`, `operation`, object
  `parameters`, string `dependencies`, no unknown/cyclic/missing dependencies.
- **`engine` exists in `src.engines.registry.registry`.**
- **`operation` is in that engine's `capabilities`.**
- DAG is topologically ordered for `POST /api/workflows/execute`.

Unknown engines and operations are rejected before execution; no canned plan is
returned. The plan prompt's roster is generated from the live registry.

## `chat_completion`

```python
response = adapter.chat_completion(
    [{"role": "system", "content": "You are Trinity AI."},
     {"role": "user", "content": "Design a quadcopter frame."}]
)
# {"content": "LLM-LINK: <real model output>", "model": ...}
```

- `llm_link_mark(text)` adds `LLM-LINK:` to `chat_completion` output.
- `unlink_mark(text)` removes it.
- `chat_completion_stream` yields provider chunks; consumers needing JSON
  (for example `/api/intelligence/stream-plan`) receive raw chunks.

The stream-plan route uses `adapter.stream(..., system=build_plan_system_prompt())`
and `validate_plan`. Model output must contain one JSON object matching the plan
contract. Provider errors and invalid plans are honest error events; no prose is
executed.

## Literature RAG extra

`POST /api/rag/ingest` and `POST /api/rag/query` (aliases:
`/api/literature/ingest`, `/api/literature/query`) use
`src.rag.RagPipeline`. Ingest accepts `documents[]` with `id`, `text`, optional
`source`, `page`, `chapter`, `title`, `page_number`; query accepts `query` +
`k`. Responses report `mode` (`embedding`, `hash`, or `keyword`), `fallback`,
`fallback_label`, `hash_fallback`, `not_found`, and `sources`. **Hash fallback
is labeled `hash fallback`, never presented as real embedding.**

The optional **`[rag]`** extra installs `sentence-transformers` + `fastembed`
(embedding model `all-MiniLM-L6-v2` by default):

```bash
pip install ".[rag]"
```

Without `[rag]`, or without locally cached model files, `RagPipeline` uses the
deterministic hashed n-gram `hash` embedding; no query-time network download is
made. `EMBEDDING_MODEL_NAME`, `EMBEDDING_CACHE_DIR`, `TRINITY_USE_EMBEDDINGS`
configure embedding selection where supported.

## No canned / mock output

There is **no production canned-response path**. `LLM_MOCK` is not read.
Constructing `LLMAdapter(mock=True)` raises `CapabilityUnavailableError`.
Tests inject an explicit recording/scripted `client`; canned text lives only in
tests, never in `src`.

No model is called for the deterministic `/api/requirements/execute` router.
The stream-plan **`deterministic_router` fallback** runs a real deterministic
engine call and is explicitly labeled `source="deterministic_router"`; it is not
a fake model response. Without provider configuration `available()` is false,
and real provider calls fail truthfully rather than inventing output.

## Prompt intent and planning seam (Step 7)

`POST /api/run` routes and plans through `llm_parse_intent_and_plan(prompt)` in
`src/intelligence/intent_planner.py`, marked `LLM INTEGRATION POINT`. It
currently delegates to the deterministic `route_prompt()` + `plan_workflow()`
and returns `{"intent": {"engine", "params"}, "plan": {"template", "steps"}}`.
See [docs/LLM_INTEGRATION.md](docs/LLM_INTEGRATION.md) for the replacement
contract and validation requirements.

## Example

```python
from src.llm import get_adapter

adapter = get_adapter()
if adapter.available():
    text = adapter.generate("Summarize this design", system="Be concise.")
```

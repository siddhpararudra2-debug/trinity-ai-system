# RAG & Embeddings

This document describes the offline retrieval/embedding layer (`src/embeddings/`, `src/rag/`). It is grounded in the current implementation and tests.

## Goals / honesty contract

- **Offline by default.** No network call at query time. A local embedding model is used only when its files are already present (optional `[rag]` extra).
- **Modes are explicit.** Every vector/query result carries `mode`: `embedding` (local model), `hash` (deterministic hashed n-gram fallback), or `keyword` (pure lexical). A fallback is never presented as the real model.
- **No nearest-junk answers.** Below `SCORE_THRESHOLD` the pipeline answers "not found" with a reason.
- **No mixed vector spaces.** An index records the embedding model name; reusing it with a different model is refused with a clear error until rebuilt.

## Modules

### `src/embeddings/__init__.py`
- `EMBEDDING_MODEL_NAME` (env, default `all-MiniLM-L6-v2`), `EMBEDDING_CACHE_DIR` (env, default `~/.cache/trinity/embeddings`), `DEFAULT_EMBEDDING_DIM` (384).
- `get_mode()` -> `"embedding"` or `"hash"` depending on whether the local model loaded.
- `embed(text, dim)` / `embed_with_mode(text, dim)` -> vector (and mode). Hash fallback is deterministic (FNV-1a hashed whole words + trigrams, stopword-aware, L2-normalized).
- `cosine(a,b)` for scoring.
- `keyword_search(query, chunks, k)` lexical fallback (mode `"keyword"`).
- `chunk_text(text, max_words=..., overlap_words=...)` chunks text and preserves/propagates `source` and `page` metadata.
- `SCORE_THRESHOLD` (default 0.2) — below this a retrieval is treated as not found.

### `src/rag/__init__.py`
- `RagPipeline(model_name=None)` with `ingest(docs=[{id,text,source?,page?}])`, `query(text,k)`, `answer(question,k)`.
- `retrieve(query, chunks, k)` / `answer_question(question, chunks, k)` functional helpers.
- `init_dummy_corpus(pipeline)` seeds a small demo corpus.
- `index_model_name()` / `rebuild_index()` manage the in-memory index identity.

`ingest`/indexing records the active model name. If the model changes, `_ensure_model_compatible()` raises `IndexModelMismatch` (or the pipeline returns a clear error) directing the caller to `rebuild_index()` before ingesting — refusing to mix embedding spaces.

## Query behavior

1. Embed the query (`embed_with_mode`); label mode.
2. Cosine-rank indexed chunks.
3. If the top score < `SCORE_THRESHOLD`, return/answer `"not found"` (with reason) instead of the nearest chunk.
4. Otherwise return the top-k chunks / answer with `source` and `page` for traceability.

Keyword search is available as an explicit lexical path (`keyword_search`, mode `"keyword"`); it is not silently substituted for the model.

## Configuration

| Env var | Default | Meaning |
|---|---|---|
| `EMBEDDING_MODEL_NAME` | `all-MiniLM-L6-v2` | Local embedding model name (swappable). |
| `EMBEDDING_CACHE_DIR` | `~/.cache/trinity/embeddings` | Local model cache; must be pre-populated (no query-time download). |

Install the optional extra to enable the real model path (e.g. the project `[rag]` extra / sentence-transformers + model files). Without it, the system uses `hash`/`keyword` fallbacks and labels them as such.

## Example

```python
from src.rag import RagPipeline

rag = RagPipeline()
rag.ingest([
    {"id": "doc1", "text": "ESP32 uses 3.3V logic on GPIO pins.", "source": "datasheet", "page": 12},
])
res = rag.answer("What voltage does ESP32 GPIO use?")
# res["mode"] is "embedding" or "hash"; res cites source/page; out-of-corpus -> "not found"
```

## Limits (stated)

- The hash fallback is lexical, not semantic; it should not be presented as semantic understanding.
- Semantic paraphrase quality depends on the local model being installed; on machines without the model, only the hash/keyword path runs (paraphrase tests skip with a reason).
- The in-memory index is process-local; persistence/rebuild semantics are explicit (`rebuild_index`).
- Retrieval is deterministic given the same model/files and corpus; no hosted embedding API is called.

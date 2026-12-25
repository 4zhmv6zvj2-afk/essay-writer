# `decision_model` — Portable Stdlib Decisions API Runtime

`decision_model` is a self-contained, Python 3.12+ **standard-library-only** package for calling structured Decisions APIs (`noul` — a binary yes/no probability question, `choice`, and `score`) with strict security defaults and zero host-framework imports.

Copy `src/decision_model/` directly into another Python project — it exposes zero MCP tools and never reads ambient `os.environ` or personal `~/.config/gcloud` credentials unless your host `CredentialBroker` explicitly supplies them.

## Quickstart

```python
from pathlib import Path
from decision_model import (
    CheckSpec,
    DecisionRuntime,
    HardenedFileCacheStore,
    StaticCredentialBroker,
)

broker = StaticCredentialBroker(
    api_keys={"openrouter": "YOUR_KEY"},
    provider_preference="openrouter",
    tenant="acme-app",
    # Stable secret (>= 16 bytes) loaded from your host secret store so
    # HardenedFileCacheStore entries survive process restarts.
    fingerprint_salt=b"replace-with-32-byte-app-secret!",
)
# root_dir must already exist as a real (non-symlink) directory before writes.
cache = HardenedFileCacheStore(root_dir=Path("/var/lib/acme-app/decision-cache"))
runtime = DecisionRuntime(credentials=broker, cache=cache)

spec = CheckSpec(
    spec_id="relevance_check",
    mode="choice",
    instructions="Classify whether the passage answers the question.",
    criteria={
        "supported": "Directly answers and supports the question.",
        "not_addressed": "Does not address the question.",
    },
    prompt_version="v1",
)
result = runtime.evaluate_check(spec, "Passage text...", include_sentinel=True)
if result is not None:
    print(result.label, result.sentinel_flagged, result.from_cache)
```

## Five Host Seams

| Port | Default Standalone Implementation | Security / Behaviour Responsibility |
| --- | --- | --- |
| `Transport` | `SafeStdlibTransport` | Handles **all** outbound HTTP including OAuth token refresh. Enforces HTTPS-only, allowlisted hosts, no userinfo, no redirects, private/link-local/metadata/ULA/mapped-IPv6 denial, TLS 1.2+ with SNI & certificate checks, and request/response byte caps. |
| `CredentialBroker` | `StaticCredentialBroker` | Supplies provider preference, model override, API keys, optional Google Cloud project/ADC state, tenant ID, and HMAC-salted credential fingerprints (never ambient env/ADC pickup). Accepts `"gemini"` alias for `google_ai_studio`. |
| `Clock` / `Sleeper` | `SystemClock` | Supplies monotonic/wall timestamps and bounded backoff sleep. |
| `CacheStore` | `None` (opt-in `InMemoryCacheStore` or `HardenedFileCacheStore`) | Requires an explicit absolute `root_dir`, rejects symlinks (`dirfd`/`O_NOFOLLOW` on POSIX), enforces float-free qualitative-only JSON, tenant scoping, composite keys `(spec, criteria, prompt, reducer, provider, model, credential_fp, tenant, payload_digest, sentinel_digest)`, and byte caps. `InMemoryCacheStore` uses bounded **LRU** eviction; `HardenedFileCacheStore` uses bounded **FIFO** (write-order eviction) so `get()` avoids disk writes/`flock`. |
| `TextScrubber` + `DiagnosticSink` | `DefaultTextScrubber` (mandatory) / `None` (optional sink) | `DefaultTextScrubber` always runs before any event, cache write, or error snippet — passing a custom scrubber chains it via `ChainedTextScrubber` so redaction can never become a no-op. `DiagnosticSink` receives optional versioned, pre-scrubbed events. |

## Security Model & Cross-Platform Cache Notes

- **Provider routing & privacy defaults:** Exact `auto` order is `google_ai_studio` → `typesafe` → `openrouter` → `google_cloud`. TypeSafe AI (`jev-1.16.0`) is strictly text-only (never sends experimental `TypeSafe-Danger-Zone-*` headers and is excluded from multimodal checks). OpenRouter follows a unified BYOK policy with no forced ZDR wire override: when `openrouter_dynamic_models=True`, it discovers current Decisions API models upfront via unauthenticated `GET /api/v1/models?endpoints=/api/v1/decisions` (1 MiB cap, 1h TTL), tries verified-free models first and paid models cheapest-first (when `openrouter_check_credits=True` — default `False` in standalone `DecisionRuntime` — it skips paid models on `$0` accounts via `GET /api/v1/key` and optional `GET /api/v1/credits`, 5m TTL, alongside an always-on HTTP `402` session latch; setting `openrouter_free_only=True` or a callable returning `True` enforces free-only models even on funded accounts with zero `/key`, `/credits`, or paid `/decisions` calls), and falls back to the built-in list (`perplexity/pplx-decider-v1.3:free` → `liquid/d1.3-ultra` → `microsoft/microsoft-decision-1.1`) only when catalog lookup fails or dynamic discovery is disabled.
- **Auth circuit-breaker:** Session exclusions are keyed by `(tenant, provider)` against the current salted `credential_fingerprint`, clearing automatically when credentials change. `strict_403_auth=True` is already the default so generic HTTP `403` (WAF/geo blocks) map to `forbidden_policy` instead of tripping credential exclusions; only `401` and auth-typed `403` (e.g., `detail.error_type == "authentication_error"`) trip exclusions.
- **Typed HTTP outcomes:** `classify_http_status_detailed` classifies `401`, `403`, `413`, `429` (`Retry-After`), `529` overload (`Retry-After`), and `5xx`. On OpenRouter `:free` models, `openrouter_limits.py` parses `X-RateLimit-Remaining` and `X-RateLimit-Reset` on `429` responses to latch account-wide free-pool exhaustion (skipping remaining `:free` models immediately while keeping paid/backup fallback available, and returning `"free_quota_exhausted"` with no hardcoded tier counts), and caps transient `:free` `429`/`529` hops at `MAX_OPENROUTER_FREE_RATE_LIMIT_HOPS = 2` with a bounded delay (`0.5s`–`1.5s`).
- **Persistent cache salt:** `HardenedFileCacheStore` hashes credential fingerprints into cache keys. Without an explicit stable `fingerprint_salt` (>= 16 bytes) on `StaticCredentialBroker`, a random per-process salt is generated, so persistent cache entries **never hit across restarts** (`DecisionRuntime.__init__` refuses that pairing by raising `ValueError`).
- **Float-free caching:** Both `InMemoryCacheStore` and `HardenedFileCacheStore` reject any payload containing Python `float` values to prevent raw AI probabilities from persisting on disk.
- **POSIX vs. Windows cache permissions:**
  - On **POSIX** (macOS/Linux), `HardenedFileCacheStore` uses `fcntl.flock`, `O_DIRECTORY`/`O_NOFOLLOW` directory-FD opens when available, atomic `os.replace`, and `0600` file permissions.
  - On **Windows**, cross-process locking uses Win32 `LockFileEx` (with 1-byte exclusive range at offset 0), and private cache/lock handles receive protected NTFS DACLs (`ReOpenFile(WRITE_DAC)` + `SetSecurityInfo` granting only the current user SID and `SYSTEM`, ignoring non-NTFS `ERROR_INVALID_FUNCTION`/`ERROR_NOT_SUPPORTED`) before writing bytes. Non-NTFS volumes (FAT32/exFAT) cannot enforce ACLs.

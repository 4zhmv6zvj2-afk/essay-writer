# Optional Smarter Paper Filtering (Decision Reranker Setup)

Essay Writer works out of the box with **zero API keys and zero accounts** using its built-in free deterministic relevance ranker. If you want smarter semantic paper filtering to catch off-discipline false friends and prioritize stronger empirical studies during Phase 2 research, you can optionally turn on the neural **Decision Reranker**. For how the full two-stage verification pipeline works and how we calibrated its thresholds across four vendors, see [Verification Methodology](verification-methodology.md) and the [Decision AI Calibration & Threshold Report](decision-calibration-report.md).

> **Privacy & safety first:**
> - **Never paste API keys into chat.** On macOS, always save keys through the private native dialog (`essay-writer --set-keys`), which writes locally to `~/.essay-writer/setup.secrets.json` with `0600` permissions.
> - **Installed macOS binary path:** On Antigravity Mac installs, the `essay-writer ...` commands below run via `~/Library/Application Support/EssayWriter/install/.venv/bin/essay-writer` if `essay-writer` is not on your shell `PATH`.
> - **Never run piped web-installer shell commands** (such as piping `curl` output into a shell). Always download Google's official signed installer or archive directly from `https://cloud.google.com/sdk/docs/install`.
> - **Metadata only for paper reranking (`ESSAY_WRITER_DECISION_RERANK`):** Paper filtering sends only your sanitized research question, sub-questions, and public paper metadata (title, year, topic, abstract), plus a qualitative prompt-injection sentinel (`untrusted_source_warning` when triggered). Your drafts, uploaded PDFs, notes, and personal file paths are never sent during reranking.
> - **Separate opt-in for semantic plan & claim auditing (`ESSAY_WRITER_DECISION_AUDIT`):** Optional Stop 1 plan evidence auditing and Phase 4 Two-Lane claim-to-page grounding prioritization (qualitative-only — never numeric grades or marks) are **off by default** (even when paper reranking is enabled) and require a separate explicit opt-in (`essay-writer --set-audit on` or `ESSAY_WRITER_DECISION_AUDIT=1`). When opted in, only privacy-scrubbed planned claims and cited draft sentences (with opaque `[srcXX]` / `[secondary via srcXX]` source slots and read-only `<= 250`-char `preceding_sentence` context; Phase 4 Text Lane covers up to `60` cited sentences via source-grouped micro-batches of `<= 5` claims with a `>= 400`-char passage floor and advisory `secondary_citation_risk` / `close_paraphrase_verify` / prompt-injection sentinel checks) paired with bounded excerpts from verified opened source pages are sent (never cover fields, manuscript titles, rubric weights, emails, local paths, filenames, or personal notes; Stop 1 never sends author surnames, while Phase 4 includes up to `6` scrubbed source author surnames or organization names per cited source solely to suppress false secondary-citation warnings), capped at `128 KiB` per text check (`24,000` estimated tokens on OpenRouter) with qualitative-only per-claim and sentinel caching in a hidden `0600` `schema_version: 2` `.decision-audit-cache.json` file (`<= 256 KiB`, per-namespace LRU caps `plan: 64`, `claim: 512`, `claim_multimodal: 128`, sibling `sentinel: 256`). When a Gemini provider (`google_cloud` or `gemini`) is active, Phase 4 resolves the **Visual Lane first** (disjoint from the Text Lane): up to 3 unique cited verified PDF pages per review triggered by low body text (`< 150` chars), large raster images (`> 25%` page area), or figure/table/chart/graph/panel/map cues on pages with visual objects may be extracted strictly in memory (`<= 1.2 MiB` per page, `<= 4 MiB` total, zero disk writes) as metadata-stripped, annotation-free single-page PDF slices (`application/pdf`, `resolution: "high"`), falling back to full-color RGB Sub-filtered PNGs (`>= 110` DPI floor) when interactive annotations/forms are present or a PDF slice exceeds the cap (never sent to OpenRouter). Note that attached PDF slices and rendered page PNGs bypass text-based redaction, and Google Cloud Decisions API (Preview) retains derived tokens for multimodal inputs in memory for up to 24 hours (`disableCache` does not disable multimodal Preview caching; text-only calls are unaffected).
> - **Automatic fallback:** If a provider is unreachable, rate-limited, or unconfigured, Essay Writer silently falls back to the free built-in local ranker and deterministic checks.

## 3-Tier Ladder: Choose What Fits You

| Tier | Option | Model | Availability & Billing Notes | Setup Effort |
| --- | --- | --- | --- | --- |
| **Tier 1 (Default)** | Built-in local deterministic ranker | Local (no API) | Free forever, works everywhere, zero network calls | None (already on) |
| **Tier 2 (Recommended — Easiest 1-Key)** | **Google AI Studio** (`gemini`) | `gemini-decision-2` | Single API key from AI Studio, unlocks Visual Lane PDF/chart auditing; check [Google's available regions list](https://aistudio.google.com/docs/available-regions) first | Paste 1 key into private Mac popup |
| **Tier 2 Fallback (Easiest Global 1-Key)** | **OpenRouter** (`openrouter`) | `microsoft/microsoft-decision-1.1` (default) | Single API key from OpenRouter, works globally if AI Studio is unavailable in your region; defaults automatically to `microsoft/microsoft-decision-1.1` (optional `ESSAY_WRITER_DECISION_MODEL` override) | Paste 1 key into private Mac popup |
| **Tier 3 (Advanced / Cloud Credits)** | **Google Cloud** (`google_cloud`) | `gemini-decision-2` | Works with eligible Google Cloud / Developer Program credits (depending on your plan), broad global availability, unlocks Visual Lane PDF/chart auditing; best paired with OpenRouter in `auto` mode so starter Vertex DSQ bursts fall back smoothly | One-time Google Cloud CLI setup + `essay-writer --set-keys` |

When more than one provider is configured and enabled, `auto` mode checks them in order: **Google Cloud** -> **Google AI Studio** -> **OpenRouter**, falling back automatically to the built-in local ranker if none succeed.

---

## Tier 2 (Recommended): 1-Key API Setup

For most students, a single API key is the fastest path — no `gcloud` CLI and no cloud-project setup.

### Option A (First Check): Google AI Studio (`gemini-decision-2`)

Unlocks both text verification and **Visual Lane PDF/chart auditing** (`claim_multimodal_audit_v4`):

1. Check regional availability on Google's official page (**https://aistudio.google.com/docs/available-regions**), then create an API key in Google AI Studio (**https://aistudio.google.com/apikey**).
2. On macOS, save it privately (input is hidden):
   ```text
   essay-writer --set-keys --key gemini
   ```
3. Verify with a free model-list check (zero paid `/decisions` calls):
   ```text
   essay-writer --test-keys --key gemini
   ```

### Option B (Easiest Global Fallback): OpenRouter (`microsoft/microsoft-decision-1.1`)

If Google AI Studio is unavailable in your region (or you want fast text-only screening without cloud-project setup):

1. Create an API key in OpenRouter (**https://openrouter.ai/keys**).
2. On macOS, save it privately (input is hidden):
   ```text
   essay-writer --set-keys --key openrouter
   ```
   OpenRouter defaults to `microsoft/microsoft-decision-1.1` automatically for simple setup. If you want to use another OpenRouter decision model, set `ESSAY_WRITER_DECISION_MODEL` in your environment.
3. Verify with a free key-status check (zero paid `/decisions` calls):
   ```text
   essay-writer --test-keys --key openrouter
   ```

---

## Tier 3 (Advanced / Cloud Credits): Google Cloud

Use Google Cloud if Google AI Studio is unavailable in your region and you specifically want to spend eligible Google Cloud / Developer Program credits or unlock Visual Lane PDF/chart auditing. *(Tip: pair Google Cloud with OpenRouter in `auto` mode so starter Vertex AI Dynamic Shared Quota bursts fall back cleanly.)*

Follow these steps in exact order to avoid the six most common Google Cloud setup traps.

### Trap 1: Claim Credits First & Upgrade Out of Free Trial

If your Google account includes eligible Google Cloud or Developer Program credits (depending on your plan), claim them before enabling any APIs, then move the billing account out of **Free Trial** mode:

1. Visit **https://developers.google.com/program/my-benefits** while signed into your Google account to check and claim any eligible Google Cloud credit benefit, and attach it to a Google Cloud Billing account.
2. Create a dedicated Google Cloud project (for example, `my-essay-research-2026`) and note its **Project ID** (lowercase letters, digits, and hyphens, 6–30 characters — not the display name).
3. **Upgrade out of Free Trial:** New Google Cloud billing accounts start in **Free Trial** mode, which heavily throttles `gemini-decision-2` with HTTP `429` (`rate_limited`) errors even when unused credits remain. Open **Billing -> Overview** and click **Upgrade** to activate a full paid billing account (your remaining Welcome or Developer Program credits stay intact and are spent first before your payment method is charged). If Google Cloud offers to redirect you to **Foundation Builder** after upgrading, skip it.
4. **Confirm project billing link:** Open **Billing -> Account management**, make sure your essay **Project ID** is linked to that upgraded billing account, and leave **Organisation** set to `None selected` / `No organisation` for personal accounts. Billing upgrades can take **15–60 minutes** to propagate to Vertex AI.

### Trap 2: Set a Spend Cap on Vertex AI + a Catch-All Budget Alert

Even when using cloud credits, configure both a hard service pause cap and a catch-all alert right away:

1. **Enforce a Spend Cap on Vertex AI (`aiplatform.googleapis.com`):** In Google Cloud Console's billing/spend-cap controls, enable native **Spend cap enforcement** on **Agent Platform API / Vertex AI** (`aiplatform.googleapis.com`) with a small gross monthly cap (for example, **$5–$10/month**) so Vertex AI usage actually pauses if it reaches the cap.
2. **Add an Alerts-Only Catch-All Budget:** Open **Billing -> Budgets & alerts -> Create budget**, scope it to your essay project across **All services**, set it to **Alerts only** at **$5/month**, and keep email alerts enabled at 50%, 90%, and 100% as an anti-hack catch-all. Keep unused billable APIs (such as **Compute Engine**) disabled on the project.

### Trap 3: Enable the Right API (`aiplatform.googleapis.com`)

Google Cloud has several similarly named AI APIs. Enable the exact API used by `gemini-decision-2`:

1. Open **APIs & Services -> Library** in your project.
2. Search for and enable the **Agent Platform API** / Vertex AI API (**`aiplatform.googleapis.com`**).
3. **Do not** enable **Cloud Vision API** by mistake — Vision API is for image OCR, not Decisions API, and will leave `gemini-decision-2` returning HTTP 403 errors.

### Trap 4: Skip JSON Service-Account Keys

Do **not** create a service account or download a service-account `.json` key file.

- Long-lived service-account JSON keys are an unnecessary security risk on a student laptop.
- Essay Writer intentionally refuses service-account JSON files and only reads standard local user Application Default Credentials (`"type": "authorized_user"`, regular non-symlink file `<= 64 KB`).

### Trap 5: Install the Official Google Cloud CLI (No Piped Shell Scripts) & Sign In Safely

1. Install the official Google Cloud CLI from **https://cloud.google.com/sdk/docs/install** using Google's official signed macOS package/archive installer (or your OS package manager). Never pipe `curl` output directly into a shell.
2. Run the one-time user sign-in command:
   ```text
   gcloud auth application-default login
   ```
3. **Consent-screen trap:** When your browser opens Google's permission prompt, **check ONLY the first box for Google Cloud Platform data access**. Leave any extra Workspace, Drive, or Gmail checkboxes unchecked.
4. Bind your quota project so calls bill against your chosen project (and any linked credit):
   ```text
   gcloud auth application-default set-quota-project YOUR_PROJECT_ID
   ```

### Trap 6: Save Privately via the Mac Popup (Never in Chat)

On macOS, save your Project ID through the private native dialog:

```text
essay-writer --set-keys --key google_cloud
```

(Or run `essay-writer --set-keys` and pick **Google Cloud Project (Gemini Decision 2)**.)

- Saving works completely offline and writes `GOOGLE_CLOUD_PROJECT` and `ESSAY_WRITER_DECISION_RERANK="1"` to `~/.essay-writer/setup.secrets.json` (mode `0600`).
- Verify your setup with a free OAuth2 token-refresh check (zero paid `/decisions` calls):
  ```text
  essay-writer --test-keys --key google_cloud
  ```

---

## Switch Providers Without Deleting Keys

If you have more than one provider saved (for example, both Google Cloud and OpenRouter) or want to pause neural reranking temporarily without deleting your saved keys, set a provider preference:

- **Cross-platform command (macOS, Linux, and Windows):**
  ```text
  essay-writer --set-provider openrouter
  essay-writer --set-provider google_cloud
  essay-writer --set-provider gemini
  essay-writer --set-provider local
  essay-writer --set-provider auto
  ```
  - `auto` (default): tries configured providers in order (**Google Cloud** -> **Google AI Studio** -> **OpenRouter**) and falls back to the free built-in local ranker if needed.
  - `google_cloud`, `gemini`, or `openrouter`: pins neural reranking strictly to that single provider (falling back directly to the free local ranker if it fails or is not yet configured — never silently calling another saved provider) and saves `ESSAY_WRITER_DECISION_RERANK="1"`.
  - `local` (aliases: `free_only`, `free`): pauses neural reranking onto the free built-in local ranker with zero network calls while keeping all saved keys intact. This setting applies globally across essays until you switch back with `essay-writer --set-provider auto` (or another provider).
- **Verify active mode:** Check `essay_system(action="health")` in chat or run `essay-writer --health` after switching to confirm `decision_reranker.mode` and `decision_reranker.provider_preference`.
- **Environment variable override:** Setting `ESSAY_WRITER_DECISION_PROVIDER` (`auto`, `google_cloud`, `gemini`, `openrouter`, or `local`) in your shell or MCP environment overrides the saved preference for that session without modifying `setup.secrets.json`.

---

## Optional Semantic Plan & Claim Auditing (`--set-audit`)

By default, saving a decision provider key or switching providers enables only **paper metadata reranking** (`ESSAY_WRITER_DECISION_RERANK`). Optional **semantic plan evidence auditing** (Stop 1 `semantic_plan_warnings`) and **claim-to-page grounding prioritization** (Phase 4 `essay_review(inspect)`) stay **off** until you opt in separately:

- **Turn on or off (macOS, Linux, and Windows):**
  ```text
  essay-writer --set-audit on
  essay-writer --set-audit off
  ```
  - Writes `ESSAY_WRITER_DECISION_AUDIT="1"` or `"0"` locally in `~/.essay-writer/setup.secrets.json` (mode `0600`) without altering saved keys, reranker opt-in, or provider preferences.
  - When `ESSAY_WRITER_DECISION_AUDIT=1` and a Gemini provider (`google_cloud` or `gemini`) is active, Phase 4 uses **Two-Lane Claim Grounding** (Visual Lane resolved first, strictly disjoint from Text Lane): up to 3 cited verified PDF pages per review triggered by `< 150` body characters, embedded raster images covering `> 25%` of the page, or figure/table/chart/graph/panel/map references on pages containing visual objects may be extracted strictly in memory as metadata-stripped, annotation-free single-page PDF slices (`application/pdf`, `resolution: "high"`, `<= 1.2 MiB` per page, `<= 4 MiB` total, zero disk writes), falling back to full-color RGB Sub-filtered PNGs (`>= 110` DPI floor) whenever interactive annotations or forms are present or a PDF slice exceeds the byte cap. Mixed text+visual sentences route exclusively to the Visual Lane with their non-visual sibling source passages bundled in the same request; remaining sentences route to the Text Lane via source-grouped micro-batching (up to `60` sentences, `<= 5` claims per micro-batch, `>= 400`-char passage floor, backed by per-claim `schema_version: 2` LRU caching plus advisory `secondary_citation_risk`, `close_paraphrase_verify`, and `untrusted_source_warnings` sentinel checks). OpenRouter never receives PDF slices or page images; visual attachments bypass text-based redaction, and Google Cloud Decisions API (Preview) caches derived tokens for multimodal inputs in memory for up to 24 hours (`disableCache` does not disable multimodal Preview caching, whereas text-only calls are unaffected).
  - Setting `ESSAY_WRITER_DECISION_AUDIT=0` (or `off`/`false`) in your environment overrides any saved setting for that session, and pausing onto `essay-writer --set-provider local` pauses both reranking and semantic auditing with zero network calls.
  - Clearing your last saved decision provider key (`--clear-key`) automatically clears both `ESSAY_WRITER_DECISION_RERANK` and `ESSAY_WRITER_DECISION_AUDIT`.
- **Verify status:** Check `essay-writer --health` (or `essay_system(action="health")`) and inspect the separate `decision_audit` block (`enabled`, `opted_in`, `mode`, `provider_preference`).

---

## Checking Status, Turning Off, or Clearing Saved Keys

- **Zero-network health check:** Run `essay-writer --health` (or ask in chat via `essay_system(action="health")`) and inspect the `decision_reranker` and `decision_audit` blocks (`enabled`, `mode`, and non-secret boolean flags — zero paths, zero tokens, zero network calls).
- **Clear a saved provider:**
  ```text
  essay-writer --clear-key google_cloud
  essay-writer --clear-key gemini
  essay-writer --clear-key openrouter
  ```
  - Clearing a provider automatically removes a saved `ESSAY_WRITER_DECISION_PROVIDER` pin that pointed to the removed provider, so any other saved provider stays active under `auto` instead of dropping to `local_only`.
  - When clearing a decision provider leaves no decision keys saved, Essay Writer automatically removes both `ESSAY_WRITER_DECISION_RERANK` and `ESSAY_WRITER_DECISION_AUDIT` as well so you return cleanly to Tier 1 local mode, while preserving an explicit `local` pause if you set one.
- **Instant temporary disable:** Setting `ESSAY_WRITER_DECISION_RERANK=0` or `ESSAY_WRITER_DECISION_AUDIT=0` (or `false`, `off`, `no`) in your environment **always** disables that feature immediately, even if enabled in `setup.secrets.json`.

---

## Troubleshooting & Health Codes

| Signal / Code | Meaning | 1-Step Fix |
| --- | --- | --- |
| `adc_missing` / `gcloud_adc_missing` / `adc_ready: false` | Google Cloud project ID is saved, but local Application Default Credentials are missing. | Install the official Google Cloud CLI (`https://cloud.google.com/sdk/docs/install`), then run `gcloud auth application-default login` (first Google Cloud box only) and `gcloud auth application-default set-quota-project YOUR_PROJECT_ID`. |
| `adc_invalid` | Local ADC file is damaged, a symlink, or a service-account JSON file instead of a regular `authorized_user` login. | Remove `~/.config/gcloud/application_default_credentials.json` (or run `gcloud auth application-default revoke`) and unset any `GOOGLE_APPLICATION_CREDENTIALS` pointing to a service-account JSON file, then run `gcloud auth application-default login`, `gcloud auth application-default set-quota-project YOUR_PROJECT_ID`, and `essay-writer --test-keys --key google_cloud`. |
| `unauthorized` / `http_401` / `http_403` | Rejected API key or Google Cloud project missing `aiplatform.googleapis.com` / billing quota link. | For Google Cloud, enable `aiplatform.googleapis.com` (Agent Platform / Vertex AI API, not Vision API) and run `gcloud auth application-default set-quota-project YOUR_PROJECT_ID`; for AI Studio or OpenRouter, replace or clear the key with `essay-writer --set-keys --key <gemini|openrouter>` or `essay-writer --clear-key <gemini|openrouter>`. |
| `429` / `rate_limited` | Vertex AI Free Trial throttling (even with unused credits), the 15–60 minute post-upgrade propagation delay, or temporary Dynamic Shared Quota (DSQ) contention on `locations/global/decisions`. Essay Writer automatically falls back to OpenRouter (if configured in `auto` mode) or the free built-in local ranker so your workflow never stalls. | Open **Billing -> Overview -> Upgrade** (verifying your project ID is linked under **Billing -> Account management**) and wait 15–60 minutes for propagation, or configure OpenRouter (`essay-writer --set-keys --key openrouter`) with `essay-writer --set-provider auto` for automatic text fallback. |
| `ESSAY_WRITER_DECISION_RERANK=0` or `ESSAY_WRITER_DECISION_PROVIDER` set in environment | An environment variable is overriding saved settings in `~/.essay-writer/setup.secrets.json` for this session. | Unset `ESSAY_WRITER_DECISION_RERANK` / `ESSAY_WRITER_DECISION_PROVIDER` in your shell or MCP host `"env"` block and restart your host, then confirm with `essay-writer --health`. |

---

## Linux and Windows (Non-macOS Environment Variables)

The native `--set-keys` popup uses macOS dialogs and is only available on macOS. On **Linux** or **Windows**, add keys directly into your own MCP host `"env"` block or shell environment — **never paste keys into chat**:

```json
{
  "env": {
    "ESSAY_WRITER_DECISION_RERANK": "1",
    "OPENROUTER_API_KEY": "YOUR_OPENROUTER_API_KEY"
  }
}
```

(For Google Cloud instead of OpenRouter, replace `"OPENROUTER_API_KEY"` with `"GOOGLE_CLOUD_PROJECT": "YOUR_PROJECT_ID"` after completing `gcloud auth application-default login` and `gcloud auth application-default set-quota-project YOUR_PROJECT_ID`.)

1. **Explicit opt-in is required:** Set `ESSAY_WRITER_DECISION_RERANK=1`. Ambient provider keys in your shell without `ESSAY_WRITER_DECISION_RERANK=1` never trigger external calls.
2. **Choose one provider:**
   - **Google AI Studio (easiest visual-capable option):** Confirm regional availability at `https://aistudio.google.com/docs/available-regions`, then set `GEMINI_API_KEY` in your MCP `"env"` block or shell environment.
   - **OpenRouter (easiest global 1-key fallback):** Set `OPENROUTER_API_KEY` in your MCP `"env"` block or shell environment (defaults to `microsoft/microsoft-decision-1.1`).
   - **Google Cloud (advanced / cloud credits):** Install the official Google Cloud CLI from `https://cloud.google.com/sdk/docs/install`, run `gcloud auth application-default login` (checking only the first Google Cloud data box) and `gcloud auth application-default set-quota-project YOUR_PROJECT_ID`, and set `GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID`.
3. **Optional model override:** Set `ESSAY_WRITER_DECISION_MODEL` only if you want to override the provider default (`gemini-decision-2` on Google Cloud / AI Studio, or another OpenRouter decision model instead of `microsoft/microsoft-decision-1.1`).
4. **Verify:** If you added variables in your MCP host `"env"` JSON block, **restart or reload your MCP host** and verify in chat via `essay_system(action="health")` to confirm `decision_reranker.enabled` is `true` and `decision_reranker.mode` shows your chosen provider. Running `essay-writer --health` in a separate shell reads shell environment variables and `setup.secrets.json` (not the MCP host's `"env"` block), while `essay-writer --test-keys` specifically probes keys saved in `setup.secrets.json` (and `--clear-key` manages `setup.secrets.json` on all platforms).

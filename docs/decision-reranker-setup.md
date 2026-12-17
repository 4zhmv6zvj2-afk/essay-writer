# Optional Smarter Paper Filtering (Decision Reranker Setup)

Essay Writer works out of the box with **zero API keys and zero accounts** using its built-in free deterministic relevance ranker. If you want smarter semantic paper filtering to catch off-discipline false friends and prioritize stronger empirical studies during Phase 2 research, you can optionally turn on the neural **Decision Reranker**.

> **Privacy & safety first:**
> - **Never paste API keys into chat.** On macOS, always save keys through the private native dialog (`essay-writer --set-keys`), which writes locally to `~/.essay-writer/setup.secrets.json` with `0600` permissions.
> - **Never run piped web-installer shell commands** (such as piping `curl` output into a shell). Always download Google's official signed installer or archive directly from `https://cloud.google.com/sdk/docs/install`.
> - **Metadata only:** Only your sanitized research question, sub-questions, and public paper metadata (title, year, topic, abstract) are sent. Your drafts, uploaded PDFs, notes, and personal file paths are never sent.
> - **Automatic fallback:** If a provider is unreachable, rate-limited, or unconfigured, Essay Writer silently falls back to the free built-in local ranker.

## 3-Tier Ladder: Choose What Fits You

| Tier | Option | Model | Availability & Billing Notes | Setup Effort |
| --- | --- | --- | --- | --- |
| **Tier 1 (Default)** | Built-in local deterministic ranker | Local (no API) | Free forever, works everywhere, zero network calls | None (already on) |
| **Tier 2 (Recommended)** | **Google Cloud** (`google_cloud`) | `gemini-decision-2` | Works with eligible Google Cloud / Developer Program credits (depending on your plan) and has broad global availability | One-time Google Cloud setup + `essay-writer --set-keys` |
| **Tier 3 (Optional 1-Key API)** | **Google AI Studio** (`gemini`) | `gemini-decision-2` | Single API key from AI Studio; regional availability varies (see [Google's available regions list](https://aistudio.google.com/docs/available-regions)) | Paste 1 key into private Mac popup |
| **Tier 3 (Optional 1-Key API)** | **OpenRouter** (`openrouter`) | `microsoft/microsoft-decision-1.1` (default) | Single API key from OpenRouter; defaults automatically to `microsoft/microsoft-decision-1.1` (optional `ESSAY_WRITER_DECISION_MODEL` override for other OpenRouter decision models) | Paste 1 key into private Mac popup |

When more than one provider is configured and enabled, Essay Writer checks them in order: **Google Cloud** -> **Google AI Studio** -> **OpenRouter**, falling back automatically to the built-in local ranker if none succeed.

---

## Tier 2 (Recommended): Google Cloud

Follow these steps in exact order to avoid the six most common Google Cloud setup traps.

### Trap 1: Claim Eligible Developer Program / Cloud Credits First

If your Google account includes eligible Google Cloud or Developer Program credits (depending on your plan), claim them before enabling any APIs:

1. Visit **https://developers.google.com/program/my-benefits** while signed into your Google account to check and claim any eligible Google Cloud credit benefit, and attach it to a Google Cloud Billing account.
2. Create a dedicated Google Cloud project (for example, `my-essay-research-2026`) and link it to that billing account. Note the **Project ID** (lowercase letters, digits, and hyphens, 6–30 characters — not the display name).

### Trap 2: Set a $5 Monthly Billing Alert

Even when using cloud credits, set a safety budget alert right away:

1. In Google Cloud Console, open **Billing -> Budgets & alerts -> Create budget**.
2. Scope it to your essay project, set a target amount of **$5** per month, and keep email alerts enabled at 50%, 90%, and 100%.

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

## Tier 3 (Optional): 1-Key API Setup

If you prefer a single API key instead of Google Cloud:

### Option A: Google AI Studio (`gemini-decision-2`)

1. Check regional availability on Google's official page (**https://aistudio.google.com/docs/available-regions**), then create an API key in Google AI Studio (**https://aistudio.google.com/apikey**).
2. On macOS, save it privately (input is hidden):
   ```text
   essay-writer --set-keys --key gemini
   ```
3. Verify with a free model-list check (zero paid `/decisions` calls):
   ```text
   essay-writer --test-keys --key gemini
   ```

### Option B: OpenRouter (`microsoft/microsoft-decision-1.1`)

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
  - `local` (aliases: `free_only`, `free`): pauses neural reranking onto the free built-in local ranker with zero network calls while keeping all saved keys intact.
- **Environment variable override:** Setting `ESSAY_WRITER_DECISION_PROVIDER` (`auto`, `google_cloud`, `gemini`, `openrouter`, or `local`) in your shell or MCP environment overrides the saved preference for that session without modifying `setup.secrets.json`.

---

## Checking Status, Turning Off, or Clearing Saved Keys

- **Zero-network health check:** Run `essay-writer --health` (or ask in chat via `essay_system(action="health")`) and inspect the `decision_reranker` block (`enabled`, `mode`, and non-secret boolean flags — zero paths, zero tokens, zero network calls).
- **Clear a saved provider:**
  ```text
  essay-writer --clear-key google_cloud
  essay-writer --clear-key gemini
  essay-writer --clear-key openrouter
  ```
  When clearing a decision provider leaves no decision keys saved, Essay Writer automatically removes `ESSAY_WRITER_DECISION_RERANK` as well so you return cleanly to Tier 1 local ranking.
- **Instant temporary disable:** Setting `ESSAY_WRITER_DECISION_RERANK=0` (or `false`, `off`, `no`) in your environment **always** disables neural reranking immediately, even if keys are saved in `setup.secrets.json`.

---

## Linux and Windows (Non-macOS Environment Variables)

The native `--set-keys` popup uses macOS dialogs and is only available on macOS. On **Linux** or **Windows**, configure the optional reranker through environment variables in your shell or MCP host configuration:

1. **Explicit opt-in is required:** Set `ESSAY_WRITER_DECISION_RERANK=1`. Ambient provider keys in your shell without `ESSAY_WRITER_DECISION_RERANK=1` never trigger external calls.
2. **Choose one provider:**
   - **Google Cloud (recommended):** Install the official Google Cloud CLI from `https://cloud.google.com/sdk/docs/install`, run `gcloud auth application-default login` (checking only the first Google Cloud data box) and `gcloud auth application-default set-quota-project YOUR_PROJECT_ID`, and set `GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID`.
   - **Google AI Studio:** Confirm regional availability at `https://aistudio.google.com/docs/available-regions`, then set `GEMINI_API_KEY` in your MCP environment.
   - **OpenRouter:** Set `OPENROUTER_API_KEY` in your MCP environment (defaults to `microsoft/microsoft-decision-1.1`).
3. **Optional model override:** Set `ESSAY_WRITER_DECISION_MODEL` only if you want to override the provider default (`gemini-decision-2` on Google Cloud / AI Studio, or another OpenRouter decision model instead of `microsoft/microsoft-decision-1.1`).
4. **Verify:** Run `essay-writer --health` to confirm `decision_reranker.enabled` is `true` and `decision_reranker.mode` shows your chosen provider, or run `essay-writer --test-keys` for free auth checks (`--clear-key` and `--test-keys` read `setup.secrets.json` on all platforms).

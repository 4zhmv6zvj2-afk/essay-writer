# Optional Smarter Paper Filtering (Setup Guide)

Essay Writer already works straight away with **no API keys and no accounts**. It uses its built-in free paper ranking to sort your search results and keeps all local checks on.

If you want smarter paper filtering — to spot **papers from the wrong field that only share keywords**, highlight papers that offer counter-evidence or limitations, and (if you choose) check whether your plan and draft sentences match your opened papers — you can optionally turn on the **Decision Reranker**.

To see the plain-English check labels (`supported`, `overclaims`, `contradicted`, `not_addressed`, and `uncertain`) and how the full two-stage checking flow works, see [Verification Methodology](verification-methodology.md). For benchmark results across five independent model families, see the [Decision AI Calibration & Threshold Report](decision-calibration-report.md).

> **No Terminal, no coding, no secrets in chat:**
> - You do **not** need to open Terminal or PowerShell, type commands, or edit settings files on a Mac or Windows PC. Just ask **Antigravity App** in plain English, and it handles the setup quietly behind the scenes.
> - **Never paste an API key into chat.** When a key is needed, Antigravity opens a private native pop-up window (macOS or Windows) where what you type is hidden and saved only on your computer.
> - **Already happy with the free built-in option?** You can stop here — Essay Writer works normally without any extra setup.

## 1-Minute Decision Guide

```mermaid
flowchart TD
    Start["Want extra paper filtering?"] --> Q1{"Happy with built-in free ranking?"}
    Q1 -->|"Yes (no setup)"| Local["Free Local (Default)<br/>Already on, nothing sent online"]
    Q1 -->|"I want smarter checks"| Q2{"Need PDF chart and table checks?"}
    Q2 -->|"Yes"| Q3{"Is Google AI Studio available in your region?"}
    Q3 -->|"Yes (1 simple key)"| AIStudio["Google AI Studio<br/>(gemini-decision-2)<br/>Text + PDF/chart checks"]
    Q3 -->|"No / prefer cloud credits"| GCP["Google Cloud<br/>(gemini-decision-2)<br/>Uses eligible cloud credits;<br/>text + PDF/chart checks"]
    Q2 -->|"No (fast text checks only)"| Q4{"Already have a TypeSafe AI key?"}
    Q4 -->|"Yes"| TypeSafe["TypeSafe AI<br/>(jev-1.16.0)<br/>Fastest text checks;<br/>Text Lane only"]
    Q4 -->|"No (want 1 key worldwide)"| OpenRouter["OpenRouter<br/>1 worldwide key;<br/>multiple decision models;<br/>Text Lane only"]
    TypeSafe -.->|"Optional pairing"| GCP
    OpenRouter -.->|"Optional pairing"| GCP
```

## Choose the Option That Suits You

If you set up more than one option, Essay Writer tries them in this exact automatic (`auto`) order: **Google AI Studio** → **TypeSafe AI** → **OpenRouter** → **Google Cloud**. If a service is busy or unreachable, Essay Writer falls back smoothly to the next saved option or to the free built-in ranking so your work never stops.

| Option (`auto` order) | Cost | Setup Effort | What It Checks | Privacy |
| --- | --- | --- | --- | --- |
| **Free Local (Default — already on)** | Free forever | None (already on) | Local keyword, page-number, quote, and figure checks | Nothing sent online for filtering or claim checking |
| **1. Google AI Studio** (`gemini`, `gemini-decision-2`) | Paid / free tier varies by region; check [Google's available regions list](https://aistudio.google.com/docs/available-regions) first | Easy (paste 1 key in the private Mac or Windows pop-up) | Paper filtering, text claim checking, **and** optional PDF/chart checking (**Beta / experimental**) | Receives cleaned-up paper details (and, only if you turn on claim checking, short cited excerpts plus up to 3 chart/table pages in memory) |
| **2. TypeSafe AI** (`typesafe`, `jev-1.16.0`) | Paid API key from TypeSafe AI | Easy (paste 1 key in the private Mac or Windows pop-up) | Fast, calibrated paper filtering and **Text Lane** claim checking only (pairs cleanly with Google AI Studio or Google Cloud for optional **beta / experimental** PDF/chart checks when both are saved) | Strictly text-only — **never** receives PDF pages, images, or experimental `TypeSafe-Danger-Zone-*` headers |
| **3. OpenRouter** (`openrouter`, live Decisions API lookup with built-in fallback) | Free-tier routes on \$0 accounts; pay-as-you-go for paid models | Easy (paste 1 key in the private Mac or Windows pop-up; works worldwide) | Paper filtering and **Text Lane** claim checking only across independent decision model families | Text only — **never** receives PDF pages or images; honours your OpenRouter account's BYOK privacy settings and never sends paid calls on \$0 accounts |
| **4. Google Cloud** (`google_cloud`, `gemini-decision-2`) | Uses eligible Google Cloud or Developer Program credits (depending on your plan) | Moderate (one-time Google Cloud sign-in; Antigravity guides you) | Paper filtering, text claim checking, **and** optional PDF/chart checking (**Beta / experimental**); tried last automatically, so it pairs cleanly as PDF/chart checker or backup | Same text and in-memory PDF/chart rules as Google AI Studio; Google Cloud Decisions API (Preview) keeps derived image/PDF tokens in memory for up to 24 hours |

> **Where optional Decision AI helps most:** The biggest practical gains are upstream — Phase 2 paper filtering, Stop 1 plan contradiction radar, and prompt-injection screening — while Phase 4 mainly prioritises the independent reviewer's queue on long essays. All current Decision AI benchmarks (`LitSearch`, `SciCiteVal`, `SemanticCite`, and `MuSciClaims`) are predominantly STEM / scientific corpora, so humanities, law, and interpretive essays may see a smaller lift across both paper filtering and claim checking (see [Calibration Report §7](decision-calibration-report.md#7-practical-limitations--threshold-policy)). Optional PDF chart and table checking (Visual Lane) is **beta / experimental** because scientific-figure calibration is still partial due to Vertex AI Preview throttling.

## Quick Setup in Chat (Mac & Windows — No Terminal)

### Option 1: Google AI Studio (Easiest Text + PDF/Chart Checks)

1. Check that your region is listed on Google's official page (**https://aistudio.google.com/docs/available-regions**), then create an API key in Google AI Studio (**https://aistudio.google.com/apikey**).
2. Do **not** paste the key into chat. Instead, copy and send this message to **Antigravity App**:
   > Please turn on optional smarter paper filtering using Google AI Studio. Open the private Mac or Windows pop-up so I can save my key safely, then check that it works. Do not ask me to open Terminal or PowerShell or edit any files.

### Option 2: TypeSafe AI (Fast Text-Only Checks)

TypeSafe AI (`jev-1.16.0`) handles **Text Lane** checks only. If you also have Google AI Studio or Google Cloud configured, Essay Writer pairs them automatically so TypeSafe handles text checks while Gemini handles PDF/chart checks.

1. Create an API key in your TypeSafe AI account.
2. Do **not** paste the key into chat. Send this message to **Antigravity App**:
   > Please turn on optional smarter paper filtering using TypeSafe AI. Open the private Mac or Windows pop-up so I can save my key safely, then check that it works. Do not ask me to open Terminal or PowerShell or edit any files.

### Option 3: OpenRouter (Easiest Worldwide 1-Key Text Option)

1. Create an API key in OpenRouter (**https://openrouter.ai/keys**).
2. Do **not** paste the key into chat. Send this message to **Antigravity App**:
   > Please turn on optional smarter paper filtering using OpenRouter. First look up OpenRouter's current Decisions API models and prices, recommend 1–2 plain-English options for me to choose from, then open the private Mac or Windows pop-up so I can save my key safely and check that it works. Do not ask me to open Terminal or PowerShell or edit any files.

> **First-time OpenRouter model lookup (instruction for Antigravity App):**
> Before saving an OpenRouter choice, check OpenRouter's live **Decisions API** model list (**never** normal chat LLMs) for current model IDs and pricing. Present **1–2 plain-English options** to the student and wait for their confirmation. Leaving `ESSAY_WRITER_DECISION_MODEL` unset keeps multi-provider `auto` pairing active, fetches current Decisions API models upfront via unauthenticated `GET /api/v1/models?endpoints=/api/v1/decisions` (trying verified-free models first, then the cheapest paid models when funded), and falls back cleanly to the built-in list (`perplexity/pplx-decider-v1.3:free`, the built-in Liquid decision model fallback, and `microsoft/microsoft-decision-1.1`) only when lookup fails or is offline. Essay Writer does not force a ZDR wire override — it honours your OpenRouter account's own BYOK privacy settings — and on \$0 / free-tier accounts it probes `GET /api/v1/key` (plus optional `GET /api/v1/credits`) and latches HTTP `402` so paid decision models are never called. Saving a `vendor/model` override into `setup.secrets.json` (or MCP `"env"`, not `--set-keys`) disables Gemini (including Visual Lane) and TypeSafe AI in `auto` mode and pins OpenRouter to that single model.

### Option 4 (Advanced — Using Google Cloud Credits): Google Cloud

If you specifically want to spend eligible Google Cloud or Developer Program credits (and unlock optional PDF/chart checking), send this message to **Antigravity App**:

> Please walk me through setting up optional smarter paper filtering with Google Cloud, one simple step at a time. Open the private Mac or Windows pop-up when it is time to save my Project ID, and do not ask me to open Terminal or PowerShell or paste any keys into chat.

### Switching, Pausing, Checking Status, or Removing a Key

You can manage everything in plain English inside chat at any time:

- *"Check whether smarter paper filtering is turned on."*
- *"Pause smarter paper filtering and use the free built-in ranking for now (keep my saved key)."*
- *"Switch smarter paper filtering back to automatic."* (or name **Google AI Studio**, **TypeSafe AI**, **OpenRouter**, or **Google Cloud**)
- *"Remove my saved OpenRouter key."* (or **Google AI Studio** / **TypeSafe AI** / **Google Cloud**)

### Optional Extra Check for Your Plan and Draft Claims

Turning on smarter paper filtering **only** helps sort search results. An extra check for your argument plan (Stop 1) and whether your draft sentences match your opened papers (Phase 4) stays **off by default** until you ask for it. It gives plain-English qualitative labels only (see [Verification Methodology](verification-methodology.md)) — never numeric marks or grades.

- To turn it on or off, just say in chat: *"Turn on optional claim checking."* or *"Turn off optional claim checking."*

### Using Grok Bot, Linux, or Headless/Locked-Down Windows?

Both **macOS** and **Windows 10/11** support the private native `--set-keys` pop-up (macOS dialog / Windows WinForms pop-up). On **Grok Bot**, **Linux**, or headless/locked-down Windows sessions (such as SSH or PowerShell Constrained Language Mode), ask your host assistant to walk you through saving a key safely in the app's own private settings — **never paste a key into chat** — or pass the [Linux and Windows](#linux-and-windows-non-macos-environment-variables) section below to someone helping you set it up.

## Privacy at a Glance (Plain English)

- **Paper filtering sends public paper details only:** your cleaned-up research question, sub-questions, and each paper's title, year, topic, and abstract (plus a short safety warning if suspicious text is spotted in a source). Your drafts, uploaded PDFs, notes, and personal file paths are never sent.
- **Extra plan and claim checking is a separate choice (off by default):** when turned on, Essay Writer sends only cleaned-up planned claims, cited draft sentences (with neutral tags like `[srcXX]` instead of filenames, and a short line of surrounding context), and short excerpts from verified opened source pages. It never sends cover fields, essay titles, marking rubric weights, emails, local paths, filenames, or personal notes. Stop 1 never sends author surnames; Phase 4 includes up to 6 cleaned-up source author surnames or organisation names per cited source solely to avoid false secondary-citation warnings.
- **PDF and chart checking (Beta / experimental; Google options only):** if you turn on the extra claim check with Google AI Studio or Google Cloud, up to 3 cited verified PDF pages containing charts, tables, diagrams, or very little text may be prepared strictly in memory (never saved to disk) as stripped single-page PDFs (or full-colour PNG images when needed); scientific-figure calibration is still partial due to Vertex AI Preview throttling. **TypeSafe AI and OpenRouter never receive PDF pages or images.** Image and PDF attachments cannot be scrubbed by text redaction, and Google Cloud Decisions API (Preview) keeps derived tokens for image/PDF inputs in memory for up to 24 hours (`disableCache` does not turn off this Preview caching; text-only checks are unaffected).
- **Automatic safe fallback:** if a cloud service is unreachable, busy, or not set up, Essay Writer quietly switches back to the free built-in ranking and local checks so you never get stuck.

---

## Operator Reference (For Antigravity and Advanced Users)

> **Students do not need to read or type anything in this section.** On macOS and Windows, **Antigravity App** runs these steps quietly in the background without asking the student to open Terminal or PowerShell or edit files. Keep student-facing chat replies in plain English with no raw commands, file paths, or error codes unless the student asks.
>
> - **Private key storage:** On macOS and Windows, always save keys through the private native pop-up (`essay-writer --set-keys`), which writes locally to `~/.essay-writer/setup.secrets.json` (mode `0600` on POSIX, protected NTFS ACL on Windows). Never paste API keys into chat.
> - **Installed binary paths:** On Antigravity Mac installs, the `essay-writer ...` commands below run via `~/Library/Application Support/EssayWriter/install/.venv/bin/essay-writer` if `essay-writer` is not on your shell `PATH`. On Windows installs, run `%LOCALAPPDATA%\EssayWriter\install\.venv\Scripts\python.exe -P -m essay_writer ...`.
> - **No piped web-installer commands:** Never pipe `curl` output into a shell. Always download Google's official signed installer or archive directly from `https://cloud.google.com/sdk/docs/install`.
> - **Technical limits (`ESSAY_WRITER_DECISION_RERANK` & `ESSAY_WRITER_DECISION_AUDIT`):**
>   - Paper filtering (`ESSAY_WRITER_DECISION_RERANK`) sends only the sanitised research question, sub-questions, public paper metadata (title, year, topic, abstract), and a qualitative prompt-injection sentinel (`untrusted_source_warning` when triggered).
>   - Separate opt-in auditing (`ESSAY_WRITER_DECISION_AUDIT`) covers Stop 1 plan evidence auditing (`plan_audit_v4`) and Phase 4 Two-Lane claim-to-page grounding prioritisation (`claim_audit_v5` Text Lane, `claim_multimodal_audit_v4` Visual Lane — **beta / experimental**; qualitative only — never numeric grades or marks). Phase 4 Text Lane covers up to `60` cited sentences via source-grouped micro-batches of `<= 5` claims with a `>= 400`-character passage floor, opaque `[srcXX]` / `[secondary via srcXX]` source slots, read-only `<= 250`-character `preceding_sentence` context, and advisory `secondary_citation_risk` / `close_paraphrase_verify` / `sentinel_v2` prompt-injection checks, capped at `128 KiB` per text check (`24,000` estimated tokens on OpenRouter). Qualitative per-claim and sentinel results are cached locally in a hidden `0600` `schema_version: 2` `.decision-audit-cache.json` file (`<= 256 KiB`, per-namespace LRU caps `plan: 64`, `claim: 512`, `claim_multimodal: 128`, sibling `sentinel: 256`), while secret-free, float-free provider/model and fallback-hop run records are kept separately in sibling `.decision-audit-provenance.json` (`0600`, `<= 32 KiB`, `<= 32` runs).
>   - Visual Lane (**beta / experimental**; when `google_cloud` or `gemini` is active; resolved first and disjoint from Text Lane; scientific-figure calibration remains partial due to Vertex AI Preview throttling): up to 3 unique cited verified PDF pages per review triggered by low body text (`< 150` chars), large raster images (`> 25%` page area), or figure/table/chart/graph/panel/map cues on pages with visual objects may be extracted strictly in memory (`1.2 MB` routing cap / `1.2 MiB` client part cap per page, `<= 4 MiB` total raw bytes, zero disk writes) as metadata-stripped, annotation-free single-page PDF slices (`application/pdf`, `resolution: "high"`), falling back to full-colour RGB Sub-filtered PNGs (`>= 110` DPI floor) when interactive annotations/forms are present or a PDF slice exceeds the cap (never sent to TypeSafe AI or OpenRouter).

### Tier 2 Commands (1-Key API Setup)

#### Option A: Google AI Studio (`gemini-decision-2`, unlocks `claim_multimodal_audit_v4`)

1. Confirm availability at **https://aistudio.google.com/docs/available-regions**, then create a key at **https://aistudio.google.com/apikey**.
2. Save it privately on macOS or Windows (input is hidden):
   ```text
   essay-writer --set-keys --key gemini
   ```
3. Verify with a free model-list check (zero paid `/decisions` calls):
   ```text
   essay-writer --test-keys --key gemini
   ```

#### Option B: TypeSafe AI (`jev-1.16.0`, strictly text-only / Text Lane only)

Production Essay Writer keeps TypeSafe strictly text-only and **never** sends experimental `TypeSafe-Danger-Zone-*` headers or PDF/image inputs.

1. Create a key from your TypeSafe AI account (`api.typesafe.ai`, `TYPESAFE_API_KEY`).
2. Save it privately on macOS or Windows (input is hidden):
   ```text
   essay-writer --set-keys --key typesafe
   ```
3. Verify with a free model-list check (zero paid inference calls):
   ```text
   essay-writer --test-keys --key typesafe
   ```

#### Option C: OpenRouter (Live Decisions API Lookup + Built-In Fallback)

1. Create a key at **https://openrouter.ai/keys**.
2. Check OpenRouter's live **Decisions API** model list (never normal chat LLMs) for current IDs and pricing, and confirm the student's choice. Leaving `ESSAY_WRITER_DECISION_MODEL` unset keeps multi-provider `auto` pairing active and discovers current Decisions API models upfront via unauthenticated `GET /api/v1/models?endpoints=/api/v1/decisions` (trying verified-free models first, then the cheapest paid models when funded, and falling back to the built-in list (`perplexity/pplx-decider-v1.3:free`, the built-in Liquid decision model fallback, and `microsoft/microsoft-decision-1.1`) only when lookup fails or is offline). If you do record a `vendor/model` override, set `ESSAY_WRITER_DECISION_MODEL` in `setup.secrets.json` or MCP `"env"` directly (not `--set-keys`), and note that a `vendor/model` value disables Gemini (including Visual Lane) and TypeSafe AI in `auto` mode and pins OpenRouter to that single model. Essay Writer sends no forced ZDR wire override — it honours account-level OpenRouter BYOK privacy settings — and prevents paid model calls on \$0 / free-tier accounts via `GET /api/v1/key` (plus optional `GET /api/v1/credits`) and an HTTP `402` session latch.
3. Save the key privately on macOS or Windows (input is hidden):
   ```text
   essay-writer --set-keys --key openrouter
   ```
4. Verify with a free key-status check (zero paid `/decisions` calls):
   ```text
   essay-writer --test-keys --key openrouter
   ```

### Tier 3 Steps (Google Cloud — Six Common Setup Traps)

Follow these steps in exact order to avoid the six most common Google Cloud setup traps.

#### Trap 1: Claim Credits First & Upgrade Out of Free Trial

If your Google account includes eligible Google Cloud or Developer Program credits (depending on your plan), claim them before enabling any APIs, then move the billing account out of **Free Trial** mode:

1. Visit **https://developers.google.com/program/my-benefits** while signed in to your Google account to check and claim any eligible Google Cloud credit benefit, and attach it to a Google Cloud Billing account.
2. Create a dedicated Google Cloud project (for example, `my-essay-research-2026`) and note its **Project ID** (lowercase letters, digits, and hyphens, 6–30 characters — not the display name).
3. **Upgrade out of Free Trial:** New Google Cloud billing accounts start in **Free Trial** mode, which heavily throttles `gemini-decision-2` with HTTP `429` (`rate_limited`) errors even when unused credits remain. Open **Billing -> Overview** and click **Upgrade** to activate a full paid billing account (remaining Welcome or Developer Program credits stay intact and are spent first before your payment method is charged). If Google Cloud offers to redirect you to **Foundation Builder** after upgrading, skip it.
4. **Confirm project billing link:** Open **Billing -> Account management**, make sure your essay **Project ID** is linked to that upgraded billing account, and leave **Organisation** set to `None selected` / `No organisation` for personal accounts. Billing upgrades can take **15–60 minutes** to take effect on Vertex AI.

#### Trap 2: Set a Spend Cap on Vertex AI + a Catch-All Budget Alert

Even when using cloud credits, configure both a hard service pause cap and a catch-all alert right away:

1. **Enforce a Spend Cap on Vertex AI (`aiplatform.googleapis.com`):** In Google Cloud Console's billing/spend-cap controls, enable native **Spend cap enforcement** on **Agent Platform API / Vertex AI** (`aiplatform.googleapis.com`) with a small gross monthly cap (for example, **$5–$10/month**) so Vertex AI usage pauses if it reaches the cap.
2. **Add an Alerts-Only Catch-All Budget:** Open **Billing -> Budgets & alerts -> Create budget**, scope it to your essay project across **All services**, set it to **Alerts only** at **$5/month**, and keep email alerts enabled at 50%, 90%, and 100% as an anti-hack catch-all. Keep unused billable APIs (such as **Compute Engine**) disabled on the project.

#### Trap 3: Enable the Right API (`aiplatform.googleapis.com`)

Google Cloud has several similarly named AI APIs. Enable the exact API used by `gemini-decision-2`:

1. Open **APIs & Services -> Library** in your project.
2. Search for and enable the **Agent Platform API** / Vertex AI API (**`aiplatform.googleapis.com`**).
3. **Do not** enable **Cloud Vision API** by mistake — Vision API is for image OCR, not Decisions API, and will leave `gemini-decision-2` returning HTTP 403 errors.

#### Trap 4: Skip JSON Service-Account Keys

Do **not** create a service account or download a service-account `.json` key file.

- Long-lived service-account JSON keys are an unnecessary security risk on a student laptop.
- Essay Writer intentionally refuses service-account JSON files and only reads standard local user Application Default Credentials (`"type": "authorized_user"`, regular non-symlink file `<= 64 KB`).

#### Trap 5: Install the Official Google Cloud CLI (No Piped Shell Scripts) & Sign In Safely

1. Install the official Google Cloud CLI from **https://cloud.google.com/sdk/docs/install** using Google's official signed macOS or Windows installer/package (or your OS package manager). Never pipe `curl` output directly into a shell.
2. Run the one-time user sign-in command:
   ```text
   gcloud auth application-default login
   ```
3. **Consent-screen trap:** When your browser opens Google's permission prompt, **tick ONLY the first box for Google Cloud Platform data access**. Leave any extra Workspace, Drive, or Gmail tick boxes unticked.
4. Bind your quota project so calls bill against your chosen project (and any linked credit):
   ```text
   gcloud auth application-default set-quota-project YOUR_PROJECT_ID
   ```

#### Trap 6: Save Privately via the Mac or Windows Pop-up (Never in Chat)

On macOS or Windows, save your Project ID through the private native pop-up:

```text
essay-writer --set-keys --key google_cloud
```

(Or run `essay-writer --set-keys` and pick **Google Cloud Project (Gemini Decision 2)**.)

- Saving works completely offline and writes `GOOGLE_CLOUD_PROJECT` and `ESSAY_WRITER_DECISION_RERANK="1"` to `~/.essay-writer/setup.secrets.json` (mode `0600` on POSIX, protected NTFS ACL on Windows).
- Verify your setup with a free OAuth2 token-refresh check (zero paid `/decisions` calls):
  ```text
  essay-writer --test-keys --key google_cloud
  ```

---

## Switch Providers Without Deleting Keys

If you have more than one provider saved (for example, both Google Cloud and TypeSafe AI, or OpenRouter) or want to pause smarter paper filtering temporarily without deleting saved keys, set a provider preference:

- **Cross-platform command (macOS, Windows 10/11, and Linux):**
  ```text
  essay-writer --set-provider gemini
  essay-writer --set-provider typesafe
  essay-writer --set-provider openrouter
  essay-writer --set-provider google_cloud
  essay-writer --set-provider local
  essay-writer --set-provider auto
  ```
  - `auto` (default): tries configured providers in order (**Google AI Studio** → **TypeSafe AI** → **OpenRouter** → **Google Cloud**) and falls back to the free built-in local ranking if needed. When both a text-only provider (TypeSafe AI or OpenRouter) and a Gemini provider are saved, the Gemini provider handles Visual Lane PDF/chart checks.
  - `google_cloud`, `gemini`, `typesafe`, or `openrouter`: pins smarter paper filtering strictly to that single provider (falling back directly to the free local ranking if it fails or is not yet configured — never silently calling another saved provider) and saves `ESSAY_WRITER_DECISION_RERANK="1"`.
  - `local` (aliases: `free_only`, `free`): pauses cloud filtering onto the free built-in local ranking with zero network calls while keeping all saved keys intact. This setting applies globally across essays until you switch back with `essay-writer --set-provider auto` (or another provider).
- **Verify active mode:** Check `essay_system(action="health")` in chat or run `essay-writer --health` after switching to confirm `decision_reranker.mode` and `decision_reranker.provider_preference`.
- **Environment variable override:** Setting `ESSAY_WRITER_DECISION_PROVIDER` (`auto`, `google_cloud`, `gemini`, `typesafe`, `openrouter`, or `local`) in your shell or MCP environment overrides the saved preference for that session without modifying `setup.secrets.json`.

---

## Optional Semantic Plan & Claim Auditing (`--set-audit`)

By default, saving a decision provider key or switching providers enables only **paper metadata filtering** (`ESSAY_WRITER_DECISION_RERANK`). Optional **semantic plan evidence auditing** (Stop 1 `semantic_plan_warnings`) and **claim-to-page grounding prioritisation** (Phase 4 `essay_review(inspect)`) stay **off** until turned on separately:

- **Turn on or off (macOS, Windows 10/11, and Linux):**
  ```text
  essay-writer --set-audit on
  essay-writer --set-audit off
  ```
  - Writes `ESSAY_WRITER_DECISION_AUDIT="1"` or `"0"` locally in `~/.essay-writer/setup.secrets.json` (mode `0600` on POSIX, protected NTFS ACL on Windows) without altering saved keys, reranker opt-in, or provider preferences.
  - When `ESSAY_WRITER_DECISION_AUDIT=1` and a Gemini provider (`google_cloud` or `gemini`) is active, Phase 4 uses **Two-Lane Claim Grounding** (Visual Lane resolved first, strictly disjoint from Text Lane). TypeSafe AI and OpenRouter handle Text Lane only and never receive PDF slices or page images.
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
  essay-writer --clear-key typesafe
  essay-writer --clear-key openrouter
  ```
  - Clearing a provider automatically removes a saved `ESSAY_WRITER_DECISION_PROVIDER` pin that pointed to the removed provider, so any other saved provider stays active under `auto` instead of dropping to `local_only`.
  - When clearing a decision provider leaves no decision keys saved, Essay Writer automatically removes both `ESSAY_WRITER_DECISION_RERANK` and `ESSAY_WRITER_DECISION_AUDIT` as well so you return cleanly to Free Local (default) mode, while preserving an explicit `local` pause if you set one.
- **Instant temporary disable:** Setting `ESSAY_WRITER_DECISION_RERANK=0` or `ESSAY_WRITER_DECISION_AUDIT=0` (or `false`, `off`, `no`) in your environment **always** disables that feature immediately, even if enabled in `setup.secrets.json`.
- **Free-only OpenRouter mode:** Setting `ESSAY_WRITER_DECISION_FREE_ONLY=1` (in your environment or `setup.secrets.json`) enforces free-only OpenRouter decision models even on funded accounts, skipping credit lookups and paid `/decisions` calls.

---

## Troubleshooting & Health Codes

| Signal / Code | Meaning | 1-Step Fix |
| --- | --- | --- |
| `adc_missing` / `adc_ready: false` / `adc_present: false` / `adc_authorized_user: false` | Google Cloud project ID is saved, but local Application Default Credentials are missing (or not an `authorized_user` login). | Install the official Google Cloud CLI (`https://cloud.google.com/sdk/docs/install`), then run `gcloud auth application-default login` (first Google Cloud box only) and `gcloud auth application-default set-quota-project YOUR_PROJECT_ID`. |
| `status: "error"` (invalid ADC message) | Local ADC file (under `~/.config/gcloud/application_default_credentials.json` on macOS/Linux, `%APPDATA%\gcloud\application_default_credentials.json` on Windows, or `$CLOUDSDK_CONFIG/application_default_credentials.json` when `CLOUDSDK_CONFIG` is set) is damaged, a symlink, or a service-account JSON file instead of a regular `authorized_user` login. | Remove that file (or run `gcloud auth application-default revoke`), then run `gcloud auth application-default login`, `gcloud auth application-default set-quota-project YOUR_PROJECT_ID`, and `essay-writer --test-keys --key google_cloud`. |
| `unauthorized` / `auth_failed` / `HTTP 401` / `HTTP 403` | Rejected API key or Google Cloud project missing `aiplatform.googleapis.com` / billing quota link. (Generic policy/WAF HTTP `403` responses are treated as `forbidden_policy` rather than tripping credential exclusions or wiping a valid saved key.) | For Google Cloud, enable `aiplatform.googleapis.com` (Agent Platform / Vertex AI API, not Vision API) and run `gcloud auth application-default set-quota-project YOUR_PROJECT_ID`; for AI Studio, TypeSafe AI, or OpenRouter, replace or clear the key with `essay-writer --set-keys --key <gemini|typesafe|openrouter>` or `essay-writer --clear-key <gemini|typesafe|openrouter>`. |
| `429` / `rate_limited` / `529` / `overloaded` | Temporary rate limiting, Vertex AI Free Trial throttling (even with unused credits), Vertex AI `global` Preview Dynamic Shared Quota (DSQ) throttling (which can also affect paid Google Cloud accounts), the 15–60 minute post-upgrade delay, or temporary service overload (`HTTP 529`). Essay Writer automatically fails over to the next configured provider (in `auto` mode) or the free built-in local ranking so your work never stalls. | For Google Cloud, open **Billing -> Overview -> Upgrade** (checking your project ID is linked under **Billing -> Account management**) and wait 15–60 minutes; or configure TypeSafe AI (`essay-writer --set-keys --key typesafe`) or OpenRouter (`essay-writer --set-keys --key openrouter`) with `essay-writer --set-provider auto`. |
| `free_quota_exhausted` | OpenRouter's `:free` request pool limit was reached (`HTTP 429` with `X-RateLimit-Remaining: 0`). Essay Writer latches the free pool until `X-RateLimit-Reset` (or a short default cooldown), skips remaining `:free` models immediately, and falls back to funded models, another configured provider, or free built-in local checks. | Wait for the pool reset, add another provider (`essay-writer --set-keys --key <gemini\|typesafe\|google_cloud>`), or check your key with `essay-writer --test-keys --key openrouter`. |
| `ESSAY_WRITER_DECISION_RERANK=0` or `ESSAY_WRITER_DECISION_PROVIDER` set in environment | An environment variable is overriding saved settings in `~/.essay-writer/setup.secrets.json` for this session. | Unset `ESSAY_WRITER_DECISION_RERANK` / `ESSAY_WRITER_DECISION_PROVIDER` in your shell or MCP host `"env"` block and restart your host, then confirm with `essay-writer --health`. |

---

## Linux and Windows (Non-macOS Environment Variables)

Both **macOS** and **Windows 10/11** support the native `--set-keys` pop-up (macOS dialog / Windows WinForms pop-up). On **Linux** — or in headless or locked-down Windows sessions (such as SSH or PowerShell Constrained Language Mode) — add keys directly into your own MCP host `"env"` block, shell environment, or `setup.secrets.json` — **never paste keys into chat**:

```json
{
  "env": {
    "ESSAY_WRITER_DECISION_RERANK": "1",
    "OPENROUTER_API_KEY": "YOUR_OPENROUTER_API_KEY"
  }
}
```

(For Google Cloud instead of OpenRouter, replace `"OPENROUTER_API_KEY"` with `"GOOGLE_CLOUD_PROJECT": "YOUR_PROJECT_ID"` after completing `gcloud auth application-default login` and `gcloud auth application-default set-quota-project YOUR_PROJECT_ID`. For TypeSafe AI, use `"TYPESAFE_API_KEY": "YOUR_TYPESAFE_API_KEY"`.)

1. **Explicit opt-in is required:** Set `ESSAY_WRITER_DECISION_RERANK=1`. Existing provider keys in your shell without `ESSAY_WRITER_DECISION_RERANK=1` never trigger external calls.
2. **Choose one or more providers (`auto` order: `gemini` → `typesafe` → `openrouter` → `google_cloud`):**
   - **Google AI Studio (easiest visual-capable option):** Confirm regional availability at `https://aistudio.google.com/docs/available-regions`, then set `GEMINI_API_KEY` in your MCP `"env"` block or shell environment.
   - **TypeSafe AI (Text Lane only):** Set `TYPESAFE_API_KEY` in your MCP `"env"` block or shell environment (defaults to `jev-1.16.0`).
   - **OpenRouter (easiest global 1-key text option):** Set `OPENROUTER_API_KEY` in your MCP `"env"` block or shell environment. Leaving `ESSAY_WRITER_DECISION_MODEL` unset keeps upfront live OpenRouter Decisions API model discovery (`GET /api/v1/models?endpoints=/api/v1/decisions`, verified-free first, cheapest paid when funded, `$0` credit gating, and built-in 3-model offline fallback) and multi-provider `auto` pairing active.
   - **Google Cloud (advanced / cloud credits):** Install the official Google Cloud CLI from `https://cloud.google.com/sdk/docs/install`, run `gcloud auth application-default login` (ticking only the first Google Cloud data box) and `gcloud auth application-default set-quota-project YOUR_PROJECT_ID`, and set `GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID`.
3. **Optional model override (read carefully):** Set `ESSAY_WRITER_DECISION_MODEL` via MCP `"env"` or `setup.secrets.json` directly (not `--set-keys`) only if you want to pin a single model. Leaving it unset keeps upfront live OpenRouter model discovery (`$0` credit gating + built-in 3-model offline fallback) and multi-provider `auto` pairing active; setting a `vendor/model` override disables Gemini (including Visual Lane) and TypeSafe AI in `auto` mode and pins OpenRouter to that single model.
4. **Verify:** If you added variables in your MCP host `"env"` JSON block, **restart or reload your MCP host** and verify in chat via `essay_system(action="health")` to confirm `decision_reranker.enabled` is `true` and `decision_reranker.mode` shows your chosen provider. Running `essay-writer --health` in a separate shell reads shell environment variables and `setup.secrets.json` (not the MCP host's `"env"` block), while `essay-writer --test-keys` specifically probes keys saved in `setup.secrets.json` (and `--clear-key` manages `setup.secrets.json` on all platforms).

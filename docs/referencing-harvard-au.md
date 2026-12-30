# Australian Harvard Referencing (`harvard_au` — UNSW / Classic Australian)

Essay Writer and Camp Cite implement **Harvard (Australian / UNSW)** (`style_id: "harvard_au"`) as a dedicated style alongside **Harvard (Cite Them Right, UK)** (`harvard_ctr`; [referencing-harvard.md](referencing-harvard.md)) and **APA 7th Edition** (`apa7`; [referencing-apa.md](referencing-apa.md)).

`harvard_au` formatting, disambiguation, and missing-field diagnostics execute solely through the pinned Lean 4 `camp-cite-cli` (`v0.6.1`) kernel (`camp_cite.styles.harvard_au`), while Python retains Problem 2 raw-text checking, parsing, and `.docx` I/O.

- **Link 1 (handbook to spec):** human-reviewed traceability ledger and maintainer review mapping UNSW Sydney Harvard rules (and documented AGPS/Australian Government Style Manual, AGLC4, and APA adaptations) to the Lean implementation — a documented review process, not a mathematical proof of an English-language guide. Dated `2026-12-30` local official-guide reference checks in `camp-cite-lean` (v0.5.0 baseline; pinned kernel is now `v0.6.1`) passed `100/100` (100.0%, all 25/25 implemented leaves including all 10 newly verified fallback/AI types) for Australian Harvard (UNSW + AGLC4 + AGPS/Australian Government Style Manual + APA adaptations), alongside `231/231` (100.0%, all 176 implemented leaf types; 24 rare physical/genealogical types remain explicitly refused) for UK Harvard (*Cite Them Right*, 13th ed.), `184/184` (100.0%, all 33/33 implemented leaves; 4 rare types remain explicitly refused) for APA 7th Edition, and `57/57` (100.0%, 19/19 per style) on the public synthetic cross-style bank. No verbatim copyrighted examples are committed to this repository.
- **Link 2 (Lean proofs):** `9,832` kernel-checked Lean 4 theorems (standard axioms only, `0 sorry`) inside `camp-cite-cli` checking core structural guarantees — the sorting algorithm and ordering rules, safe JSON encoding/decoding, refusing unsupported source types, and formatting examples checked at build time — rather than proving every style-book rule across all inputs.

## Identity, Aliases & Source Basis

- **Canonical `style_id`:** `harvard_au`
- **Display name:** `Harvard (Australian / UNSW)`
- **Accepted aliases:** `australian_harvard`, `au_harvard`, `harvard_australian`, `unsw_harvard`, `harvard_unsw`, `agps_harvard`, `harvard_agps`
  - Bare `harvard` always resolves to `harvard_ctr` (UK / Cite Them Right).
  - `uts_harvard`, `usyd_harvard`, and bare `agps` are intentionally not aliased to `harvard_au` because institutional guides diverge (see [Institutional Variations Across Australian Universities](#institutional-variations-across-australian-universities) below).
- **Default bibliography heading:** `References` (Word import and Camp Cite `check()` also accept `Reference list` and `List of references`).
- **Primary specification:** UNSW Sydney Harvard Referencing Guide (including the 18 November 2024 guide and the 27 February 2025 UNSW Generative AI referencing guidance), supplemented by AGPS 6th Edition / APA / AGLC adaptations where UNSW does not publish a dedicated template.

## Core In-Text Rules (Official UNSW Guide)

| Rule | `harvard_au` Behaviour |
|---|---|
| **Author–year separator** | **No comma** for author-led entries: `(Karskens 1997, p. 23)`. **Comma** for title-led films: `(*My Brilliant Career*, 1979)`. |
| **Page / pinpoint locators** | Comma after year: `(Smith 2020, p. 45)`, `(Smith 2020, pp. 23-38)`. Generates hyphens matching UNSW examples; `check()` and Version 2 Word re-linking accept both ASCII hyphens and AGPS en-dashes (`–`). |
| **2–3 authors** | Parenthetical uses `&`: `(Gerster & Basset 1987)`, `(Larsen, Green & Withers 1987)`. Narrative uses `and`: `Gerster and Basset (1987)`, `Larsen, Green and Withers (1987)`. |
| **4+ authors (`et al.`)** | **Roman** `et al.` (with full stop, never italic) from **4 or more authors**: `(Leeder et al. 1996, p. 78)` / `Leeder et al. (1996)`. The reference list always names **all** authors in full (never `et al.`). |
| **Same-surname disambiguation** | Inverted spaced undotted initials: `(Smith, A K 1979)` / `(Smith, J A 1979)`. Version 2 Word import and `check()` also accept leading-initial forms such as `(J Smith 2020)`. |
| **Group / organisation abbreviations** | First mention spells out the full organisation name: `(Australian Bureau of Statistics 2005)`. Subsequent mentions use the verified abbreviation: `(ABS 2005)`. |
| **Same author, multiple works** | Collapsed chronological years separated by commas: `(Smith 1981, 1984, 1985)` and `(Dawkins 1972a, 1972b)` (suffix letters ordered by title, no space). |
| **Multi-source clusters** | Semicolon-separated, ordered alphabetically by lead author then chronologically: `(Allen 2022; Baker 2018; King 2020)`. `check()` accepts both alphabetical and chronological multi-author clusters without false errors. |
| **Secondary citations** | `(Gibbs 1981, p. 39, cited in Bowden & Marton 1998, p. 35)` — supports optional primary and secondary locators, roman `cited in`, and no author–year comma. Only the opened secondary source appears in **References**. |
| **No date** | Roman `n.d.`: `(ArtsNSW n.d.)`, and `n.d.a` / `n.d.b` when colliding. Never `no date`. |

## Core Reference List Rules (Official UNSW Guide)

- **Ordering:** Alphabetical by first author surname (or organisation, or title when authorless), then chronological for the same author, then by title for same-year works (`2020a`, `2020b`).
- **Authors:** `Surname, Initial(s)` with **undotted stacked initials** (`Karskens, G`, `Leeder, SR`), `&` before the final author (no Oxford comma), all authors listed in full. Edited collections place the role before the year: `Hudson, W & Bolton, G (eds) 1997,` (singular `(ed.)` with dot, plural `(eds)` without dot).
- **Year:** Unparenthesised and followed by a comma: `1997,`, `2020a,`, `n.d.,`, `in press,`.
- **Title casing:** Minimal (sentence) case for book, chapter, article, report, thesis, and news titles; maximal (Title) case for journal and newspaper titles.
- **Separators, edition & publication details:** Comma-separated elements ending with a full stop; **`Publisher, Place.`** (`Hyland House, Melbourne.`). Second and later editions use `2nd edn` (no full stop).
- **Online access & DOI:**
  - Online web tail: `, accessed Day Month Year, <URL>.` (`check()` and parsing also accept AGPS/RMIT `viewed` and bare URLs).
  - Journal / e-book DOI: `, DOI:10.xxxx.` and omits the `accessed` date when a DOI is present (unless the source is flagged `is_dynamic_web=True`). `check()` and parsing also accept `doi:` and `https://doi.org/`.

## All 17 `SourceType` Templates & Provenance (`Basis`)

| # | `SourceType` | Basis | `harvard_au` Reference Template |
|---|---|---|---|
| 1 | `journal_article` | **Official UNSW Guide** | `Author, I Year, 'Article title', *Journal Title*, vol. X, no. Y, pp. 253-265, DOI:10.xxxx.` (or `, accessed Day Month Year, <URL>.` when online without DOI) |
| 2 | `book` | **Official UNSW Guide** | `Author, I Year, *Book title*, 2nd edn, Publisher, Place.` (omit edition if 1st/absent; e-books add `, DOI:10.xxxx.` or `, accessed Day Month Year, <URL>.`) |
| 3 | `book_chapter` | **Official UNSW Guide** | `Author, I Year, 'Chapter title', in W Hudson & G Bolton (eds), *Book title*, Publisher, Place, pp. 23-38.` (singular `(ed.)`, plural `(eds)`) |
| 4 | `report` | **Official UNSW Guide** | `Author/Org Year, *Report title*, Cat. no. / Report No. X, Publisher/Institution, Place.` (preserves `report_number` label verbatim; optional online tail) |
| 5 | `thesis` | **Official UNSW Guide** | `Author, I Year, 'Thesis title', PhD thesis, Institution.` (roman title; includes Place only if supplied; optional `, accessed Day Month Year from Database.` or `, accessed Day Month Year, <URL>.`) |
| 6 | `webpage` | **Official UNSW Guide** | `Author/Org Year, *Page title*, Site/Publisher, accessed Day Month Year, <URL>.` (title-led when authorless) |
| 7 | `news_article` | **Official UNSW Guide** | `Author, I Year, 'Article title', *Newspaper Title*, Day Month, p. 21.` (or `, accessed Day Month Year, <URL>.`; title-led when authorless) |
| 8 | `preprint` | **APA-based Adaptation** *(per UNSW fallback rule)* | `Author, I Year, 'Preprint title', *Repository/Archive*, preprint, DOI:10.xxxx.` (or `, accessed Day Month Year, <URL>.`) |
| 9 | `other` | **AGPS 6th / UNSW Fallback** | Clean UNSW comma-separated author, year, title, publisher, and optional online tail; emits a non-blocking `GENERIC_FALLBACK_USED` warning (`verdict="ready"`, never blocking export) when no specific template matches |
| 10 | `software` | **Official UNSW AI Guide (27 Feb 2025)** + **APA Adaptation** (generic software) | **AI/LLM:** `OpenAI. 2025, *ChatGPT* [Large language model], Retrieved Month Day, Year, from https://chatgpt.com/.` — **Generic software/apps:** `Creator Year, *Title*, version X [Computer software / Mobile app], Publisher, Place.` (or online tail) |
| 11 | `social_media` | **Official UNSW Guide** | `Gillard, J 2016, 'Post text or description', Twitter post, 7 March, accessed 15 April 2016, <URL>.` (roman `<Platform> post`; real name in-text `(Gillard 2016)`; handle used only when real name is unknown) |
| 12 | `audiovisual` | **Official UNSW Guide** | **Film (title-led):** `*My Brilliant Career*, 1979, motion picture, Studio, Place.` (in-text `(*My Brilliant Career*, 1979)`) — **TV:** `*Title* Year, television program, Network, Place, Day Month.` — **Online video:** `*Title* Year, online video, Day Month, Platform/Creator, accessed Day Month Year, <URL>.` (creator-led when author supplied) — **Podcast:** `*Lingua Franca* 2007, podcast radio programme, Broadcaster, Day Month, accessed Day Month Year, <URL>.` |
| 13 | `legislation` | **AGLC / Australian Legal Adaptation** *(not on UNSW guide)* | Australian-first (`AU` maps to `(Cth)`; state codes `(NSW)`/`(Vic)`/`(Qld)`/`(WA)`/`(SA)`/`(Tas)`/`(ACT)`/`(NT)` preserved verbatim): `*Privacy Act 1988* (Cth).` — UK/HK/CN/US/EU verbatim `legal_citation` + optional `translated_title` + smart year deduplication; in-text `(*Privacy Act 1988* (Cth), s. 13)` |
| 14 | `case_law` | **AGLC / Australian Legal Adaptation** *(not on UNSW guide)* | Australian-first: `*Mabo v Queensland (No 2)* (1992) 175 CLR 1.` / `[2020] HCA 1` — UK/HK/CN/US/EU verbatim `legal_citation` + optional `translated_title` + smart year/court deduplication; italic case name in-text and reference (`(*Mabo v Queensland (No 2)* 1992)`) |
| 15 | `conference_paper` | **Official UNSW Guide** (unpublished) + **AGPS 6th Adaptation** (published) | **Unpublished:** `Author, I Year, 'Paper title', paper presented at the Conference Name, Institution, Location, Day-Day Month.` (roman) — **Published:** `Author, I Year, 'Paper title', in I Editor (ed.), *Proceedings Title*, Publisher, Place, pp. 12-20.` |
| 16 | `dataset` | **AGPS 6th / APA Adaptation** *(ABS-aligned)* | `Author/Org Year, *Dataset title*, version X, dataset, Archive/Publisher, DOI:10.xxxx.` (preserves `Cat. no.` / `archive_id` when present; or `, accessed Day Month Year, <URL>.`) |
| 17 | `standard` | **AGPS 6th / APA Adaptation** | `Issuing Body Year, *Standard title*, Standard Code, Publisher, Place.` (e.g., `Standards Australia 2020, *Title*, AS/NZS ISO 9001:2016, Standards Australia, Sydney.` or online tail; never invents Place) |

## Institutional Variations Across Australian Universities

Australian universities share the classic AGPS-influenced comma-separated Harvard backbone, but individual library guides differ on minor formatting conventions. `harvard_au` implements the **UNSW Sydney** guide faithfully and documents known differences honestly so students can check their own rubric:

- **Monash University:** Follows closely on unparenthesised `Year,`, comma-separated entries, and `et al.` from 4+ authors, though Monash's local Harvard guide has subtle punctuation variations on edited collections and online access wording (some faculties also prescribe APA 7th).
- **University of Queensland (UQ):** Uses AGPS-derived author-date conventions in select schools while most UQ faculties use APA 7th; some UQ Harvard templates use `viewed` or omit angle brackets around URLs.
- **University of Adelaide:** Closely aligned with UNSW / AGPS 6th, with minor local preferences on `viewed` vs `accessed` and DOI formatting (`https://doi.org/...` vs `DOI:10.xxxx`).
- **University of Sydney (USYD):** Publishes 2019-era local tweaks (including dotted initials and `https://doi.org/` preferences in several templates) rather than strict UNSW undotted stacked initials.
- **RMIT University:** Uses `viewed Day Month Year, <URL>` and en-dash page ranges in several templates, and adopts `et al.` thresholds that can differ by school.
- **University of Technology Sydney (UTS):** Retired its legacy UTS Harvard guide in favour of APA 7th and AGLC4. Essay Writer does not flip bare `"Harvard"` on a UTS brief to `harvard_au`, and only selects `harvard_au` when a brief explicitly requests `"UTS Harvard"`.
- **Upstream CSL `style-manual-australian-government.csl`:** Uses `et al.` from **3+ authors**, whereas the official UNSW Sydney guide (and `harvard_au`) uses `et al.` from **4+ authors** and names all 2–3 authors in-text.

## Brief Auto-Detection Precedence

When `essay_intake(action="read_brief")` inspects an assignment brief or mark scheme, it strips `References` / `Reading list` / `Recommended Reading` / `Further reading` sections and reference lines first, applies unified negation (`Do not use UNSW Harvard; use APA 7th`), and resolves Harvard variants in strict order:

1. Explicit `Cite Them Right` / `CTR Harvard` / `UK Harvard` -> `harvard_ctr` (wins even on an Australian university cover sheet).
2. Explicit `Australian Harvard` / `AGPS Harvard` / `AGPS 6th` / `UNSW Harvard` (or explicit `UTS Harvard`; never matching `AGLC`) -> `harvard_au`.
3. Bare `Harvard` combined with an official Australian Harvard-teaching university name or `.edu.au` domain in the referencing instruction, rubric, or institutional header context (excluding publishers like `Press`/`Publishing`/`ePRESS`/`Books`, bare cities/surnames, retired/non-Harvard universities, ambiguous `University of Newcastle` without `.edu.au`, and dual-region UK/HK + AU briefs) -> `harvard_au`.
4. Bare `Harvard` (or UK/HK university briefs) -> `harvard_ctr`.
5. An Australian university cover sheet without any mention of `Harvard` selects no style automatically.
6. A brief allowing `"Harvard or APA 7th"` sets `choice_required=True` and offers the resolved Harvard variant (`harvard_au` or `harvard_ctr`) alongside `apa7`.

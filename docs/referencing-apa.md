# APA 7th Edition Referencing

This document records the **APA 7th Edition** rules implemented by `camp_cite.styles.apa7` (`style_id: "apa7"`), based on the *Publication Manual of the American Psychological Association* (7th ed., 2020) and the official APA Style Blog (September 9, 2025 *Citing generative AI in APA Style* update), with initial design reference to the official CSL specification (`apa.csl`) (standalone CSL comparison is pending; dated local official-guide reference checks are recorded below).

For `apa7`, formatting, disambiguation, and missing-field diagnostics execute solely through the pinned Lean 4 `camp-cite-cli` (`v0.6.1`) kernel (`camp_cite.styles.apa7`), while Python retains Problem 2 raw-text checking, parsing, and `.docx` I/O.

- **Link 1 (handbook to spec):** human-reviewed traceability ledger and maintainer review mapping *Publication Manual of the American Psychological Association* (7th ed.) rules to the Lean implementation — a documented review process, not a mathematical proof of an English-language book. Dated `2026-12-30` local official-guide reference checks in `camp-cite-lean` (v0.5.0 baseline; pinned kernel is now `v0.6.1`) passed `184/184` (100.0%, all 33/33 implemented leaves; 4 rare types remain explicitly refused) for APA 7th Edition, alongside `231/231` (100.0%, all 176 implemented leaf types; 24 rare physical/genealogical types remain explicitly refused) for UK Harvard (*Cite Them Right*, 13th ed.), `100/100` (100.0%, all 25/25 implemented leaves including all 10 newly verified fallback/AI types) for Australian Harvard (UNSW + AGLC4 + AGPS/Australian Government Style Manual + APA adaptations), and `57/57` (100.0%, 19/19 per style) on the public synthetic cross-style bank. No verbatim copyrighted examples are committed to this repository.
- **Link 2 (Lean proofs):** `9,832` kernel-checked Lean 4 theorems (standard axioms only, `0 sorry`) inside `camp-cite-cli` checking core structural guarantees — the sorting algorithm and ordering rules, safe JSON encoding/decoding, refusing unsupported source types, and formatting examples checked at build time — rather than proving every style-book rule across all inputs.

Essay Writer supports three referencing styles; this guide covers **APA 7th Edition** (`apa7`). The other supported styles are documented in [referencing-harvard.md](referencing-harvard.md) (Cite Them Right, UK, 13th ed., `harvard_ctr`, default when a brief is silent) and [referencing-harvard-au.md](referencing-harvard-au.md) (Australian / UNSW, `harvard_au`), both also executed through the pinned Lean 4 `camp-cite-cli` (`v0.6.1`) kernel.

## Official Handbook Section Map

| `SourceType` | APA 7th Edition Anchor | Notes |
|---|---|---|
| `journal_article` | Ch. 10 §10.1 (Periodicals) | Design reference: `apa.csl` (standalone check pending) |
| `book` | Ch. 10 §10.2 (Books & Reference Works) | Omits publisher city/location |
| `book_chapter` | Ch. 10 §10.3 (Edited Book Chapters) | Natural-order editors with `(Ed.)` / `(Eds.)` |
| `report` | Ch. 10 §10.4 (Reports & Gray Literature) | Omits publisher when identical to sole group author |
| `thesis` | Ch. 10 §10.6 (Dissertations & Theses) | Published (database/archive) vs. unpublished patterns |
| `webpage` | Ch. 10 §10.16 (Webpages & Websites) & §10.1 (Blog Posts) | `Retrieved Month Day, Year, from URL` only when `is_dynamic_web=True` |
| `news_article` | Ch. 10 §10.1 (Newspaper & Magazine Articles) | Full date for news; volume/issue/pages when magazine |
| `preprint` | Ch. 10 §10.8 (Unpublished & Informally Published Works) | Supports `preprint` & `manuscript` |
| `software` | Ch. 10 §10.10 (Software & Apps) + **APA Style Blog (Sept 9, 2025)** | Covers specific AI chats, general AI tools/LLMs, statistical software, and mobile apps |
| `social_media` | Ch. 10 §10.15 (Social Media) | X, Instagram, LinkedIn, TikTok, Facebook, Reddit (`u/` preserved without `@`) |
| `audiovisual` | Ch. 10 §10.12 (Film & TV), §10.13 (Podcasts & Music/Audio — `10.13_music`), §10.14 (Online Videos) | Per-contributor roles, standalone films/videos/webinars, TV & podcast episodes, and music albums/songs (`10.13_music`, including re-recordings) |
| `legislation` | Ch. 11 §11.5–11.6 (US Bluebook) + **jurisdiction-faithful international adaptations** | Non-US rules (UK, HK, China/PRC, AU, EU) are jurisdiction-faithful international adaptations preserving native statutory citations |
| `case_law` | Ch. 11 §11.4 (US Bluebook) + **jurisdiction-faithful international adaptations** | Non-US rules (UK, HK, China/PRC, AU, EU) are jurisdiction-faithful international adaptations; roman reference + italicised in-text case name |
| `conference_paper` | Ch. 10 §10.5 (Conference Presentations & Proceedings) | Published proceedings (periodical or edited book) & unpublished presentations/posters/keynotes |
| `dataset` | Ch. 10 §10.9 (Data Sets & Unpublished Raw Data) | Single semicolon-joined identifier/version parenthesis |
| `standard` | Ch. 10 §10.4 (Reports & Gray Literature — Technical Standards) | Verbatim standard code in parentheses (never prefixed with `Report No.`) |
| `other` | General APA 7th Ch. 9 fallback | Formats supplied fields without inventing missing metadata; emits a non-blocking `GENERIC_FALLBACK_USED` warning (`verdict="ready"`) when no specific template matches |

## In-Text Citations

- **One author:** `(Smith, 2020)` or narrative `Smith (2020)`.
- **Two authors:** use an ampersand `&` inside parentheses `(Smith & Jones, 2020)` and the word `and` in narrative prose `Smith and Jones (2020)`.
- **Three or more authors:** shorten to `et al.` from the **very first citation**: `(Smith et al., 2020)` or `Smith et al. (2020)`. `et al.` is upright (not italicised).
- **`et al.` collision expansion:** if two distinct 3+ author works from the same year shorten to the same form, list as many authors as needed to distinguish them (`(Smith, Jones, et al., 2020)` vs. `(Smith, Patel, et al., 2020)`). Never use `et al.` to stand for a single remaining author; list all authors instead (`(Adams, Baker, & Carter, 2019)`).
- **Lead-author initial disambiguation:** if different first authors in the same document share a surname (even in different years), include first-author initials in every in-text citation: `(A. Smith, 2020)` and `(B. Smith, 2018)`.
- **Group authors with verified abbreviations:** when a group author carries a verified `organisation_abbreviation`, introduce it on the first citation (`(World Health Organization [WHO], 2020)` or `World Health Organization (WHO, 2020)`) and use the abbreviation on all subsequent citations (`(WHO, 2020)` / `WHO (2020)`). Abbreviations are never invented when absent, and the reference list always prints the full organisation name.
- **Multiple works in one citation:** sort alphabetically in reference-list order, separated by semicolons: `(Brown, 2019; Smith, 2020)`. Collapse consecutive works by the same author with commas in chronological order (`n.d.` first, then years ascending, then `in press`): `(Smith, n.d.-a, n.d.-b, 2018a, 2018b, 2020, in press)`.
- **Disambiguation suffixes:** same author and same date receive lowercase letters in reference-list order: `2020a` / `2020b`, and hyphenated `n.d.-a` / `n.d.-b` or `in press-a` / `in press-b` for non-numeric dates.
- **Locators:** `(Smith, 2020, p. 12)`, `(Smith, 2020, pp. 12–14)` (expanded en-dash ranges, e.g. `123–145`), `(Smith, 2020, para. 4)`, `(Smith, 2020, Chapter 2)`, `(Smith, 2020, Section 3)`, `(Smith, 2020, Table 1)`, `(Smith, 2020, line 10)`, `(Spielberg, 1993, 01:12:05)`. Jurisdiction-faithful statute pinpoints preserve their native prefix: `§ 12101`, `s. 13`, `ss. 13–15`, `art. 5`, `cl. 2`, `sch. 1`.
- **Legal sources (APA Ch. 11):**
  - **Legislation:** roman, full or `short_title` (never truncated to 4 words): `(Americans With Disabilities Act, 1990, § 12101)` or `(Equality Act 2010, s. 13)` (omits duplicate year when already embedded in the Act title; omits `n.d.` on undated consolidated statutes such as `(Personal Data (Privacy) Ordinance)`).
  - **Case law:** **italicised** case name in text (APA §11.4), roman in the reference list: `(*Brown v. Board of Education*, 1954)` or narrative `*Brown v. Board of Education* (1954)`.
- **Social media:** uses the real author name when present (`(World Health Organization, 2024)`), never the handle; uses `(@handle, 2024)` or `(u/researcher, 2024)` only when handle-only.
- **Secondary citations:** use `as cited in` — `(Primary Author, Year, as cited in Secondary Author, Year, p. N)`. Only the secondary source read appears in **References**.
- **No-author works:** cite a shortened title in Title Case — italicised for standalone works (`(*Global Health Report*, 2020)`) and in double quotation marks for articles or chapters (`("Study Finds," 2020)`).
- **Suppressed author / date (`suppress_author`, `suppress_date`):** suppressing the author emits `(2020)` or `(2020, p. 12)`; suppressing the date emits `(Smith, p. 12)`; suppressing both emits `(p. 12)`.

## Reference List

### Author and Sorting Rules

- **Inverted names with spaced initials:** `Surname, A. B., & Surname, C. D.` (comma before `&` even with two authors). Hyphenated given names retain the hyphen without spaces (`J.-P.`). Generational suffixes follow the initials after a comma (`Smith, J., Jr.`).
- **Up to 20 authors:** list all authors with `, & ` before the final author.
- **21 or more authors:** list the first 19 authors, followed by `, ... ` and the final author (no `&`).
- **Non-dropping particles, mononyms, and static-ordering names:** non-dropping particles stay attached before the surname and sort under the particle (`van der Berg, A.` sorts under `V`). Mononyms (`Plato.`) and static-ordering names (`Zhang Wei.`) are never inverted.
- **Alphabetical order:** apostrophes are disregarded in author sorting (`Oakley` before `O'Connor`); single-author entries precede multi-author entries by the same first author; same author group sorts `n.d.` before dated works (chronologically, including seasonal order Spring–Winter and full-date ordering for webpages, news, social media, audiovisual, unpublished conference presentations, and AI chats), followed by `in press` / `forthcoming`, then alphabetically by title ignoring leading `a`, `an`, or `the`. For sub-agencies with a `parent_organisation`, the specific agency appears in the author slot and alphabetical sort key while the parent organisation appears in the publisher slot (APA 7th 9.11 & 9.44).

### Supported Source Types (17/17)

Most work titles in the reference list use **sentence case** (with acronyms, mixed-case tokens, and Roman numerals protected; titles with `parsed_reference` provenance are never re-cased). Sentence-ending full stops are placed inside closing double quotation marks (e.g., `“Dr. House.”`). Legal titles, case names, software names, and social-media post text preserve their verbatim casing. Journal and newspaper titles use **Title Case** and italics. DOIs and URLs are printed bare (`https://doi.org/...` or `https://...`) with **no `Available at:` prefix** and **no trailing full stop**.

1. **Journal article (`journal_article`):**
   `Author, A. A. (2020). Article title in sentence case. *Journal Title*, *12*(3), 45–60. https://doi.org/10.xxxx/xxxx`
2. **Book (`book`):**
   `Author, A. A. (2020). *Book title in sentence case* (2nd ed.). Publisher Name. https://doi.org/10.xxxx/xxxx`
3. **Book chapter (`book_chapter`):**
   `Author, A. A. (2020). Chapter title in sentence case. In E. Editor & F. Editor (Eds.), *Book title in sentence case* (2nd ed., pp. 12–34). Publisher Name.`
4. **Report (`report`):**
   `World Health Organization. (2020). *Report title in sentence case* (Report No. 123). https://...`
5. **Thesis / Dissertation (`thesis`):**
   Published: `Author, A. A. (2020). *Thesis title in sentence case* [Doctoral dissertation, University Name]. Archive Name. https://...`
   Unpublished: `Author, A. A. (2020). *Thesis title in sentence case* [Unpublished doctoral dissertation]. University Name.`
6. **Webpage (`webpage`) and blog post (`post-weblog` / `blog`):**
   Static (`is_dynamic_web=False`): `Author, A. A. (2020, May 14). *Page title in sentence case*. Site Name. https://...`
   Dynamic (`is_dynamic_web=True` with `accessed_date`): `Author, A. A. (n.d.). *Page title in sentence case*. Site Name. Retrieved May 14, 2020, from https://...`
   Blog post (`post-weblog` / `blog`): `Author, A. A. (2020, May 14). Post title in sentence case. *Blog Name*. https://...`
7. **News and magazine articles (`news_article`, `article-magazine` / `magazine`):**
   News: `Author, A. A. (2020, May 14). Article title in sentence case. *Newspaper Name*. https://...`
   Magazine: `Author, A. A. (2017, January). Article title in sentence case. *Monitor on Psychology*, *48*(1), 30.`
8. **Preprint (`preprint`) and unpublished manuscript (`manuscript`):**
   Preprint: `Author, A. A. (2020). *Title in sentence case*. arXiv. https://doi.org/10.xxxx/xxxx`
   Manuscript: `Author, A. A. (2016). *Title in sentence case* [Unpublished manuscript]. Department, University.`
9. **Software, mobile apps, and generative AI / LLMs (`software`, §10.10 + Sept 9, 2025 APA Style Blog):**
   Specific AI chat: `Anthropic. (2025, March 14). *Summary of qualitative coding themes* [Generative AI chat]. Claude Sonnet 4. https://claude.ai/share/...`
   General AI tool: `OpenAI. (2025). *ChatGPT* [Large language model]. https://chatgpt.com`
   Statistical/coding software & mobile apps: `IBM Corp. (2023). *IBM SPSS Statistics* (Version 29) [Computer software]. https://www.ibm.com/spss`
10. **Social media (`social_media`, §10.15):**
    `World Health Organization [@WHO]. (2024, May 14). *Global immunization update #VaccinesWork* [Image attached] [Post]. X. https://x.com/WHO/status/...`
    (Full stop follows `[@handle].`; Reddit `u/` is preserved without `@`; handle-only accounts emit `@handle.` without brackets; exact post capitalisation, hashtags, and upright emojis are preserved; ephemeral posts without a URL emit a `check()` warning.)
11. **Audiovisual (`audiovisual`, §10.12–10.14):**
    Film: `Bong, J.-H. (Director). (2019). *Gisaengchung* [Parasite] [Film]. Barunson E&A.`
    TV episode: `Favreau, J. (Writer), & Filoni, D. (Director). (2019, November 12). Chapter 1: The Mandalorian (Season 1, Episode 1) [TV series episode]. In J. Favreau (Executive Producer), *The Mandalorian*. Lucasfilm.`
    Podcast episode: `Vedantam, S. (Host). (2024, May 14). The hidden brain (No. 443) [Audio podcast episode]. In *Hidden Brain*. NPR. https://...`
    Music album (`10.13_music`): `Vance, E. (2021). *Nocturnes for strings* [Album]. Northstar Records.`
    Song on an album / re-recording (`10.13_music`): `Vance, E. (2021). Harbor light [Song]. On *Nocturnes for strings*. Northstar Records. (Original work recorded 1998)`
    Online video: `TED. (2023, June 5). *How cities adapt to extreme heat* [Video]. YouTube. https://www.youtube.com/watch?v=...`
12. **Legislation (`legislation`, §11.5–11.6 + jurisdiction-faithful international adaptations):**
    Roman title leads (never italicised); preserves `title` and `legal_citation` verbatim; deduplicates embedded years; omits `(n.d.)` on undated consolidated statutes:
    US: `Americans With Disabilities Act of 1990, 42 U.S.C. § 12101 et seq. (1990).`
    UK (international adaptation): `Equality Act 2010, c. 15. https://www.legislation.gov.uk/ukpga/2010/15`
    HK (international adaptation): `Personal Data (Privacy) Ordinance, Cap. 486. https://www.elegislation.gov.hk/hk/cap486`
    China/PRC (international adaptation): `Personal Information Protection Law of the People's Republic of China [中华人民共和国个人信息保护法], Order No. 91 (2021). https://...`
    AU (international adaptation): `Privacy Act 1988 (Cth). https://...`
    EU (international adaptation): `Regulation (EU) 2016/679. https://...`
13. **Case law (`case_law`, §11.4 + jurisdiction-faithful international adaptations):**
    Roman case name in reference list, **italicised** in-text; deduplicates embedded years and courts already encoded in `legal_citation`:
    US: `Brown v. Board of Education, 347 U.S. 483 (1954).`
    UK (international adaptation): `R (Miller) v Prime Minister, [2019] UKSC 41. https://...`
    China/PRC (international adaptation): `Zhang v. Li [张某诉李某], （2021）最高法民终123号 (Supreme People's Court). https://...`
14. **Conference papers & presentations (`conference_paper`, §10.5):**
    Published proceedings: `Author, A. A. (2023). Paper title in sentence case. In E. Editor (Ed.), *Proceedings title in sentence case* (pp. 12–20). Publisher. https://doi.org/...`
    Unpublished presentation: `Author, A. A. (2024, July 14–18). *Paper title in sentence case* [Conference presentation]. Annual Conference Name, London, United Kingdom.`
15. **Datasets (`dataset`, §10.9):**
    `Author, A. A. (2023). *Dataset title in sentence case* (ICPSR 36966; Version V1) [Data set]. Inter-university Consortium for Political and Social Research. https://doi.org/...`
16. **Technical standards (`standard`, §10.4):**
    `International Organization for Standardization. (2018). *Occupational health and safety management systems* (ISO Standard No. 45001:2018). https://www.iso.org/standard/63787.html`
17. **Other (`other`):**
    Clean general APA 7th fallback formatting supplied fields without inventing missing metadata, emitting a non-blocking `GENERIC_FALLBACK_USED` warning (`verdict="ready"`, never blocking export) so the entry can be verified against the manual.

### Default References Layout

When an assignment brief does not specify References formatting, `apa7` provides these fallback layout defaults:

- Heading: centred bold **References** on a new page (`page_break_before: true`)
- Spacing: double-spaced (`line_spacing: 2.0`, `space_after_pt: 0.0`)
- Indent: 0.5-inch hanging indent

## Key Differences from Harvard (Cite Them Right, UK)

| Feature | APA 7th Edition (`apa7`) | Harvard (Cite Them Right, UK) (`harvard_ctr`) |
|---|---|---|
| `et al.` threshold in text | 3+ authors from first cite (upright `et al.`) | 4+ authors from first cite (italic *et al.*) |
| Two-author connector | `&` in parentheses, `and` in narrative | `and` everywhere |
| Multiple sources in brackets | Alphabetical order; same-author years collapsed | Chronological order (oldest first) |
| Missing year | `n.d.` (`n.d.-a`, `n.d.-b`) | `no date` (`no date a`, `no date b`) |
| Secondary citations | `as cited in` | `cited in` |
| Page ranges | En-dash (`12–14`); no `pp.` on journal articles | En-dash (`12–14`); `pp.` on journal articles |
| Publisher city on books | Omitted | Omitted (13th ed.) |
| Edition label | `2nd ed.` | `2nd edn.` |
| DOI / URL prefix & ending | Bare `https://doi.org/...` or `https://...`, no trailing full stop | `Available at: https://doi.org/...` or `Available at: URL` (no trailing full stop after DOI/URL) |
| Retrieval / access dates | Only on dynamic/unarchived webpages (`is_dynamic_web=True`) | Printed as `(Accessed: D Month YYYY).` on URL-only online sources and `(in press)` works (omitted on published DOI works) |
| Group-author abbreviations | Introduced on first cite `[ABBR]`, then `ABBR` | Full name retained |
| Reference author cap | Up to 20 listed; 21+ uses first 19 `, ... ` last | All authors listed |
| Legal in-text styling | Statutes roman `(Equality Act 2010)`; cases italic `(*Brown v. Board of Education*, 1954)` | Statutes italic `(*Equality Act 2010*)`; cases single-quoted `('R v. Smith', 2018)` |
| Films | Director-led: `Director, A. (Director). (Year). *Title* [Film].` | Title-led: `*Title* (Year) Directed by A. Director [Film].` |

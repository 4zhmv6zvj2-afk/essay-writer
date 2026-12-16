# APA 7th Edition Referencing

This document records the **APA 7th Edition** rules implemented by `camp_cite.styles.apa7` (`style_id: "apa7"`), based on the *Publication Manual of the American Psychological Association* (7th ed., 2020) and audited against the official CSL specification (`apa.csl`).

Harvard (Cite Them Right, UK) is a separate style documented in [referencing-harvard.md](referencing-harvard.md).

## In-Text Citations

- **One author:** `(Smith, 2020)` or narrative `Smith (2020)`.
- **Two authors:** use an ampersand `&` inside parentheses `(Smith & Jones, 2020)` and the word `and` in narrative prose `Smith and Jones (2020)`.
- **Three or more authors:** shorten to `et al.` from the **very first citation**: `(Smith et al., 2020)` or `Smith et al. (2020)`. `et al.` is upright (not italicized).
- **`et al.` collision expansion:** if two distinct 3+ author works from the same year shorten to the same form, list as many authors as needed to distinguish them (`(Smith, Jones, et al., 2020)` vs. `(Smith, Patel, et al., 2020)`). Never use `et al.` to stand for a single remaining author; list all authors instead (`(Adams, Baker, & Carter, 2019)`).
- **Lead-author initial disambiguation:** if different first authors in the same document share a surname (even in different years), include first-author initials in every in-text citation: `(A. Smith, 2020)` and `(B. Smith, 2018)`.
- **Group authors with verified abbreviations:** when a group author carries a verified `organisation_abbreviation`, introduce it on the first citation (`(World Health Organization [WHO], 2020)` or `World Health Organization (WHO, 2020)`) and use the abbreviation on all subsequent citations (`(WHO, 2020)` / `WHO (2020)`). Abbreviations are never invented when absent, and the reference list always prints the full organisation name.
- **Multiple works in one citation:** sort alphabetically in reference-list order, separated by semicolons: `(Brown, 2019; Smith, 2020)`. Collapse consecutive works by the same author with commas in chronological order (`n.d.` first, then years ascending, then `in press`): `(Smith, n.d.-a, n.d.-b, 2018a, 2018b, 2020, in press)`.
- **Disambiguation suffixes:** same author and same date receive lowercase letters in reference-list order: `2020a` / `2020b`, and hyphenated `n.d.-a` / `n.d.-b` or `in press-a` / `in press-b` for non-numeric dates.
- **Locators:** `(Smith, 2020, p. 12)`, `(Smith, 2020, pp. 12–14)` (expanded en-dash ranges, e.g. `123–145`), `(Smith, 2020, para. 4)`, `(Smith, 2020, Chapter 2)`, `(Smith, 2020, Section 3)`, `(Smith, 2020, Table 1)`, `(Smith, 2020, line 10)`, `(Smith, 2020, 1:23:45)`.
- **Secondary citations:** use `as cited in` — `(Primary Author, Year, as cited in Secondary Author, Year, p. N)`. Only the secondary source read appears in **References**.
- **No-author works:** cite a shortened title in Title Case — italicized for standalone works (`(*Global Health Report*, 2020)`) and in double quotation marks for articles or chapters (`("Study Finds," 2020)`).
- **Suppressed author:** emits `(2020)` or `(2020, p. 12)`.

## Reference List

### Author and Sorting Rules

- **Inverted names with spaced initials:** `Surname, A. B., & Surname, C. D.` (comma before `&` even with two authors). Hyphenated given names retain the hyphen without spaces (`J.-P.`). Generational suffixes follow the initials after a comma (`Smith, J., Jr.`).
- **Up to 20 authors:** list all authors with `, & ` before the final author.
- **21 or more authors:** list the first 19 authors, followed by `, ... ` and the final author (no `&`).
- **Non-dropping particles, mononyms, and static-ordering names:** non-dropping particles stay attached before the surname and sort under the particle (`van der Berg, A.` sorts under `V`). Mononyms (`Plato.`) and static-ordering names (`Zhang Wei.`) are never inverted.
- **Alphabetical order:** apostrophes are disregarded in author sorting (`Oakley` before `O'Connor`); single-author entries precede multi-author entries by the same first author; same author group sorts `n.d.` before dated works (chronologically, including seasonal order Spring–Winter), followed by `in press` / `forthcoming`, then alphabetically by title ignoring leading `a`, `an`, or `the`. For sub-agencies with a `parent_organisation`, the specific agency appears in the author slot and alphabetical sort key while the parent organisation appears in the publisher slot (APA 7th 9.11 & 9.44).

### Supported Source Types

All titles in the reference list use **sentence case** (with acronyms, mixed-case tokens, and Roman numerals protected; titles with `parsed_reference` provenance are never re-cased). Journal and newspaper titles use **Title Case** and italics. DOIs and URLs are printed bare (`https://doi.org/...` or `https://...`) with **no `Available at:` prefix** and **no trailing period**.

1. **Journal article (`journal_article`):**
   `Author, A. A. (2020). Article title in sentence case. *Journal Title*, *12*(3), 45–60. https://doi.org/10.xxxx/xxxx`
   (Italic volume, upright issue in parentheses, no `pp.`, en-dash page ranges, `Article e1234` for e-locators.)
2. **Book (`book`):**
   `Author, A. A. (2020). *Book title in sentence case* (2nd ed.). Publisher Name. https://doi.org/10.xxxx/xxxx`
   (No publisher city/location in APA 7th; publisher omitted when identical to the author.)
3. **Book chapter (`book_chapter`):**
   `Author, A. A. (2020). Chapter title in sentence case. In E. Editor & F. Editor (Eds.), *Book title in sentence case* (2nd ed., pp. 12–34). Publisher Name.`
   (Editors use initials before surname; `(Ed.)` / `(Eds.)`; chapter pages include `p.` / `pp.` with an en-dash; no publisher city.)
4. **Report (`report`):**
   `World Health Organization. (2020). *Report title in sentence case* (Report No. 123). https://...`
   (Publisher omitted when identical to the group author.)
5. **Thesis / Dissertation (`thesis`):**
   Published: `Author, A. A. (2020). *Thesis title in sentence case* [Doctoral dissertation, University Name]. Archive Name. https://...`
   Unpublished: `Author, A. A. (2020). *Thesis title in sentence case* [Unpublished doctoral dissertation]. University Name.`
6. **Webpage (`webpage`) and blog post (`post-weblog` / `blog`):**
   Static (`is_dynamic_web=False`): `Author, A. A. (2020, May 14). *Page title in sentence case*. Site Name. https://...`
   Dynamic (`is_dynamic_web=True` with `accessed_date`): `Author, A. A. (n.d.). *Page title in sentence case*. Site Name. Retrieved May 14, 2020, from https://...`
   Blog post (`post-weblog` / `blog`): `Author, A. A. (2020, May 14). Post title in sentence case. *Blog Name*. https://...`
   (Site name omitted only when identical to a sole corporate/group author. Retrieval dates are omitted on stable webpages.)
7. **News and magazine articles (`news_article`, `article-magazine` / `magazine`):**
   News: `Author, A. A. (2020, May 14). Article title in sentence case. *Newspaper Name*. https://...`
   Magazine: `Author, A. A. (2017, January). Article title in sentence case. *Monitor on Psychology*, *48*(1), 30.`
8. **Preprint (`preprint`) and unpublished manuscript (`manuscript`):**
   Preprint: `Author, A. A. (2020). *Title in sentence case*. arXiv. https://doi.org/10.xxxx/xxxx`
   Manuscript: `Author, A. A. (2016). *Title in sentence case* [Unpublished manuscript]. Department, University.`

A general `other` fallback formats basic fields without inventing missing metadata. Reserved niche source types (`conference_paper`, `dataset`, `software`, `legislation`, `case_law`, `standard`, `audiovisual`) are flagged in `plan.extra["unsupported_source_types"]` and rendered safely without fabricating legal or domain-specific fields.

### Default References Layout

When an assignment brief does not specify References formatting, `apa7` provides these fallback layout defaults:

- Heading: centered bold **References** on a new page (`page_break_before: true`)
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
| Page ranges | En-dash (`12–14`); no `pp.` on journal articles | Hyphen (`12-14`); `pp.` on journal articles |
| Publisher city on books | Omitted | Included (`Place: Publisher`) |
| Edition label | `2nd ed.` | `2nd edn.` |
| DOI / URL prefix & ending | Bare `https://doi.org/...` or `https://...`, no trailing period | `Available at: doi:...` or `Available at: URL` |
| Retrieval / access dates | Only on dynamic/unarchived webpages (`is_dynamic_web=True`) | Printed as `(Accessed: D Month YYYY)` on web sources |
| Group-author abbreviations | Introduced on first cite `[ABBR]`, then `ABBR` | Full name retained |
| Reference author cap | Up to 20 listed; 21+ uses first 19 `, ... ` last | All authors listed |

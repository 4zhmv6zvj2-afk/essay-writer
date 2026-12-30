# Harvard Referencing

Essay Writer supports three referencing styles; this guide covers **Harvard (Cite Them Right, UK, 13th ed.)** (`style_id: "harvard_ctr"`, default when a brief is silent). The other supported styles are documented in [referencing-harvard-au.md](referencing-harvard-au.md) (Australian / UNSW, `harvard_au`) and [referencing-apa.md](referencing-apa.md) (APA 7th Edition, `apa7`). Do not invent a source type that this note does not cover, and do not copy habits from old scripts as if they were the handbook.

The rules below are an author-date Harvard style. Where two examples in this note disagree, follow the later one.

## Plymouth Cite Them Right

Plymouth Cite Them Right **is** Harvard referencing. It is this Harvard style, not a second style. A brief, a course page, or a library guide that names Plymouth Cite Them Right is naming the style this note records.

- There is no separate Plymouth style to switch on. A missing Plymouth switch is not a missing feature.
- Nothing about the referencing changes: the same citations and the same reference list print either way.
- This paragraph is internal guidance for the agent that runs the tool. The Word file does not print it, and the essay does not announce its referencing method.

## Where the style lives

- This note is the checked handbook.
- EndNote style to select: **Harvard**
- CSL file: none checked in. Do not invent a CSL file from memory or from an old script.
- The author-date rules in this note follow *Cite Them Right* (13th ed.) patterns across 17 `SourceType` templates. For `harvard_ctr`, formatting, disambiguation, and diagnostics execute through the pinned Lean 4 `camp-cite-cli` (`v0.6.2`) kernel (`camp_cite.styles.harvard_ctr`), while Python retains Problem 2 raw-text checking, saved-line styling fallback, parsing, and `.docx` I/O.
  - **Link 1 (handbook to spec):** human-reviewed traceability ledger and maintainer review mapping *Cite Them Right* (13th ed.) rules to the Lean implementation — a documented review process, not a mathematical proof of an English-language book. Dated `2026-12-30` local official-guide reference checks in `camp-cite-lean` (v0.5.0 baseline; pinned kernel is now `v0.6.2`) passed `231/231` (100.0%, all 176 implemented leaf types; 24 rare physical/genealogical types remain explicitly refused) for UK Harvard (*Cite Them Right*, 13th ed.), `184/184` (100.0%, all 33/33 implemented leaves; 4 rare types remain explicitly refused) for APA 7th Edition, `100/100` (100.0%, all 25/25 implemented leaves including all 10 newly verified fallback/AI types) for Australian Harvard (UNSW + AGLC4 + AGPS/Australian Government Style Manual + APA adaptations), and `57/57` (100.0%, 19/19 per style) on the public synthetic cross-style bank. No verbatim copyrighted examples are committed to this repository.
  - **Link 2 (Lean proofs):** `9,832` kernel-checked Lean 4 theorems (standard axioms only, `0 sorry`) inside `camp-cite-cli` checking core structural guarantees — the sorting algorithm and ordering rules, safe JSON encoding/decoding, refusing unsupported source types, and formatting examples checked at build time — rather than proving every style-book rule across all inputs.

`harvard_au` (Australian / UNSW; see `docs/referencing-harvard-au.md`) and `apa7` (APA 7th Edition; see `docs/referencing-apa.md`) are separate supported styles, both also executed by the pinned Lean 4 `camp-cite-cli` (`v0.6.2`) kernel.

## Official Handbook Section Map (Cite Them Right, 13th ed.)

| `SourceType` | Cite Them Right (13th ed.) Section | In-Text Shape |
|---|---|---|
| `journal_article` | Journal articles | `(Surname, Year, p. N)` |
| `book` | Books | `(Surname, Year, p. N)` |
| `book_chapter` | Chapters in edited books | `(Surname, Year, p. N)` |
| `report` | Reports | `(Organisation, Year)` |
| `thesis` | Theses and dissertations | `(Surname, Year)` |
| `webpage` | Web pages with individual/corporate authors | `(Author, Year)` |
| `news_article` | Newspaper and magazine articles | `(Author, Year)` |
| `preprint` | Preprints / unpublished manuscripts | `(Author, Year)` |
| `software` | Computer programs/software & Generative AI | `(Creator, Year)` — never invent student name for private prompts |
| `social_media` | Social media (G26.2) | `(Author, Year)` or `(@handle, Year)` if handle-only |
| `audiovisual` | Audiovisual media (Films, Videos, Podcasts, TV, Webinars) | Films title-led `(*Title*, Year)`; videos/podcasts `(Creator, Year)` |
| `legislation` | Legal material — Legislation (UK, HK, CN, AU, US, EU) | Italicised title `(*Equality Act 2010*, s. 13)` |
| `case_law` | Legal material — Cases (UK, HK, CN, AU, US, EU) | Single-quoted case name `('R v. Smith', 2018)` |
| `conference_paper` | Conferences (published proceedings & unpublished papers) | `(Author, Year)` |
| `dataset` | Datasets | `(Author, Year)` |
| `standard` | Standards (BSI, ISO, IEEE, ASTM) | `(Organisation, Year)` |
| `other` | General author-date fallback (emits a non-blocking `GENERIC_FALLBACK_USED` warning with `verdict="ready"` when no explicit `ctr_section` is set) | `(Author, Year)` |

## What the tutorial requires

Harvard here is an author-date system. Two parts: a citation in the text, and a full entry in a list headed **References**. The list contains the sources you cited, in alphabetical order by the first author's family name, or by the organisation, or by the title when there is no author. A reader must be able to find the source from the entry.

### In the text

- Family name and year: `(Khan, 2021)` or `Khan (2021)`.
- A paraphrase or quotation of one particular point includes the page: `(Li, 2019, p. 32)` or `Li (2019, p. 32)`. A range uses an en-dash and full numbers: `pp. 31–32` (never elided like `pp. 90–9`). Unpaginated online sources may cite paragraph numbers (`para. 5` / `paras. 4–6`). Statute pinpoints preserve native labels (`s. 13`, `ss. 13–15`, `art. 5`, `cl. 2`, `sch. 1`, `§ 12101`).
- A summary of a whole article, report, or page can sit at the end of the sentence and does not need a page.
- Two or three authors: every family name, joined with **and**.
- Four or more authors: the first author and italicised *et al.* every time you cite them. The reference list still names every author, unless the tutor has allowed `et al.` in the list for more than four.
- A brief that tells the student to spell every author in the text does not replace this rule. Two or three authors are still all named. Four or more still use `et al.` in the text. The reference list still names every author.
- Several sources in one pair of brackets, oldest first. Works from the same year go in alphabetical order: `(Midgley, 1994; Smith, 1994; UNCHS, 1996; Gandelsonas, 2002)`.
- No personal author: cite the organisation that produced the work.
- No author and no organisation: cite the title.
- Films and legislation are cited by italicised title (`(*Parasite*, 2019)`, `(*Equality Act 2010*, s. 13)` — omitting a duplicate comma-year when the year is already in the Act title). Cases are cited in single quotation marks (`('R v. Smith', 2018)`).
- A short quotation uses double quotation marks and includes the page. A longer quotation is indented, has no quotation marks, and includes the page. The library FAQ treats about three lines as the break.
- An omission inside a quotation is an ellipsis. Words you insert are in square brackets. Do not change the meaning.
- A source you have not read: find the original if you can. If you cannot, name it with “quoted in” or “cited in”, and put only the work you read in the reference list.
- Common knowledge in the subject need not be cited. If you are unsure, cite it. Ideas, quotations, and information that are not common knowledge are cited. The assignment sets how many sources, when it sets a number.

### Reference list

Follow the *Cite Them Right* (13th ed.) reference-list rules below; ignore older `6th ed.` examples or guides that print `et al.` in the reference list after three authors.

- Heading: **References**.
- Order: alphabetical by the first author's family name, or by the organisation, or by the title when there is no author, then by year, then by title. Films, legislation, and cases sort by title. Two works with the same author and year are `2018a` and `2018b`, in title order, in the list and in the text.
- Every author, in the order the source gives them.
- A second or later edition is written `2nd edn.`
- Reference-list work titles use sentence case, keeping the first word after a colon lowercase (except proper nouns and acronyms); periodical titles (journals, magazines, newspapers) and software/mobile app titles keep Title Case.
- Place of publication is omitted for books, chapters, conference proceedings, films, reports, and standards (13th ed.).
- Italicise the title of a book, a report, a film, legislation, software, technical standard, or conference proceedings. An article title, dataset title (G17.3), social media post, or case name is in single quotation marks and is not italic. The journal title or law report/database name is italic, with the main words capitalised.
- No-author books omit the full stop after the year: `*Title* (1990) Publisher.`
- A website or other web page (and any URL-only online source without a DOI, or any `(in press)` / `(pre-proof)` advance online work) ends with the access date in parentheses: `(Accessed: Day Month Year).` A published online journal article or work with a DOI does not include an access date.
- Any online source uses **Available at:** before `https://doi.org/...` or the URL, with **no trailing full stop** when the entry ends directly in a DOI or URL (entries ending in `(Accessed: Day Month Year).` keep their closing full stop).

Patterns from *Cite Them Right* (13th ed.):

- Book: `Surname, Initial. (Year) Title. 6th edn. Publisher.` The title is italic.
- Journal article: `Surname, Initial. (Year) 'Article title', Journal Title, volume(issue), pp. start–end. Available at: https://doi.org/10.xxxx/xxxxx` The journal title is italic (no trailing full stop after DOI; `, article 1157` for article numbers).
- Advance online article (G2.2): `Surname, Initial. (Year) 'Article title', Journal Title (in press). Available at: https://doi.org/10.xxxx/xxxxx (Accessed: Day Month Year).`
- Organisation web page: `Organisation (Year) Title. Available at: URL (Accessed: 17 May 2022).` The title is italic.
- Chapter: `Surname, Initial. (Year) 'Chapter title', in Editor (ed.) Book title. 5th edn. Publisher, pp. start–end.` The book title is italic.
- Software / Generative AI (G23 & G33):
  - Software / third-party online AI work: `Creator (Year) *Title* (Version X) [Computer program / Mobile app / Large language model / Digital art]. Available at: URL (Accessed: Day Month Year).` (Omit `(Accessed: ...)` when a DOI is present.)
  - Private AI response (G33.1): `AI Company (Year) Tool response to Receiver, Day Month.` (roman).
  - Shareable AI prompt URL (G33.3): `AI Company (Year) AI-generated text by Tool with prompt '...', Day Month. Available at: URL (Accessed: Day Month Year).` (roman).
- Social media (G26.2): `Author [@handle] (Year) 'Post title or excerpt' [Platform] Day Month. Available at: URL (Accessed: Day Month Year).` (Platform stays in roman square brackets, not italic.)
- Audiovisual:
  - Film (title-led): `*Title* (Year) Directed by I. Surname [Film]. Studio.` (or `Available at: URL (Accessed: Day Month Year).` when streamed).
  - Online video: `Creator/Channel (Year) *Title*. Day Month. Available at: URL (Accessed: Day Month Year).`
  - Podcast: `Presenter/Host (Year) *Series: Episode title* [Podcast]. Day Month. Available at: URL (Accessed: Day Month Year).`
  - TV programme: `*Programme Title* (Year) Production Company. Available at: URL (Accessed: Day Month Year).`
- Legislation (UK, HK, CN, AU, US, EU):
  - UK Act: `*Equality Act 2010, c. 15*. Available at: URL (Accessed: Day Month Year).`
  - HK Ordinance: `*Personal Data (Privacy) Ordinance* (Cap. 486). Available at: URL (Accessed: Day Month Year).`
  - CN / AU / US / EU: `*Title* [Translated Title] (Year), <legal_citation>. Available at: URL (Accessed: Day Month Year).` (Omits duplicate year when already embedded in title/citation and omits `(no date)` on undated consolidated statutes.)
- Case law (UK, HK, CN, AU, US, EU):
  - `'Case Name' (Year) Court, <legal_citation>. *Law Report / Database*. Available at: URL (Accessed: Day Month Year).` (Case name in single quotes; law report or database italic; omits duplicate year when already embedded in a neutral citation such as `[2019] UKSC 41`.)
- Conference paper:
  - Published proceedings: `Author (Year) 'Paper title', in Editor (ed.) *Proceedings title*. Conference Name, Location, Day–Day Month. Publisher, pp. 12–20.`
  - Unpublished presentation: `Author (Year) 'Paper title', *Conference Name*. Conference Location, Day–Day Month.`
- Dataset (G17.3): `Author (Year) 'Dataset title' (Version X). Archive/Publisher. Available at: https://doi.org/...` (or URL + `(Accessed: Day Month Year).` when no DOI; dataset title is single-quoted and roman).
- Technical standard (G17.1): `Issuing Organisation (Year) *Standard Code: Standard title*. Publisher.` (or `Available at: URL (Accessed: Day Month Year).`; never repeat the code if the title already starts with it, and never invent publisher).

Older guides and worked examples occasionally show `et al.` in a reference-list entry or `6th ed.` chapter formatting; follow the *Cite Them Right* (13th ed.) rules above instead.

## What the Word file prints today

The `harvard_ctr` plugin in `src/camp_cite/styles/harvard_ctr/` executes formatting, disambiguation, and missing-field diagnostics through the pinned Lean 4 `camp-cite-cli` (`v0.6.2`) binary (wired into Essay Writer via `src/essay_writer/citations/camp_cite_adapter.py` and `src/essay_writer/word/render.py`), while Python handles Problem 2 raw-text checks, saved-line run styling fallback, parsing, and `.docx` I/O. Every compiled student-facing Word deliverable (`<module>-final.docx`) using `harvard_ctr` uses this same list. A surname alone is not an entry.

- Heading: **References**.
- A journal title, law report/database name, book title, report title, film title, legislation title, software/standard title, or conference proceedings title is italic. An article title, dataset title (G17.3), social media post, or case name is in single quotation marks and is not italic.
- A gathered DOI is `Available at: https://doi.org/` plus that DOI (no trailing full stop when ending in a bare DOI or URL). A gathered web address is `Available at:` plus the address. A webpage, URL-only online source without a DOI, or `(in press)` / `(pre-proof)` advance online work ends with `(Accessed: Day Month Year).` when an access date is present. Missing locators stay blank.
- An article number stays in the article-number slot, after the volume and issue (`article 1157`). A page from a matching look-up stays: a range is `pp. start–end` and a single page is `p. N`, even when the opened PDF has no lone printed page lines. A page value with no look-up mark that the opened file does not print stays blank. A look-up page value that is an article number, not a page, is stored and printed in the article-number slot. When neither a page nor an article number is on the opened file or the look-up, the page field stays blank. The PDF viewer index is not a page.
- Entries follow the same alphabetical order by the first author's family name, or by the organisation, or by the title when there is no author, then by year, then by title, with `2018a` / `2018b` in title order in the list and in the text. The list does not rewrite four authors as `et al.` Films, legislation, and cases sort by title.
- Secondary citations written with the UK Harvard `"cited in"` marker render as `(Original Author, Year, cited in Secondary Author, Year)` in the text, and only the opened secondary work appears in **References**.
- A missing page, DOI, volume, or journal stays blank. Do not invent it. A blank is an honest gap, not a guess.
- A figure or table source line is the gathered author and year. It is never a web address.

## Local subject notes

Optional module notes on this computer (a personal notes folder). Layout matches `Essay-writer/<module>/` (for example `Essay-writer/MOD1004AA/`). This tool does not invent that note. A passage from those notes may be cited only when it has been opened and read, keeping the matching excerpt.

## What a reference may contain

Fields from the gathered text, or blank locator fields filled by a matching free look-up on that same gathered source (Crossref, OpenAlex, doi.org, Unpaywall). A look-up fills a blank field only. When the gathered file prints its own value, the file's value is the one gathered.

Missing pages, DOIs, volumes, access dates, and journal titles stay blank when there is no gathered text and no matching look-up. The tool does not invent them.

## What is not a source

- Background framing notes or brief-clarification answers in chat frame the question; they are not evidence.
- Student names and student numbers are not written.

Do not invent sources for any citation this tool emits.

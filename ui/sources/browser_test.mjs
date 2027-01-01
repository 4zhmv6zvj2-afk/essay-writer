import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SOURCES_HTML_PATH = path.resolve(__dirname, "../../src/essay_ui/assets/sources.html");
const HARD_TIMEOUT_MS = 60_000;
const REQUIRE_BROWSER =
  process.argv.includes("--require-browser") ||
  process.env.ESSAY_WRITER_REQUIRE_UI_BROWSER === "1";

const VIEWPORTS = [
  { name: "desktop", width: 1040, height: 900 },
  { name: "sidepane", width: 440, height: 820 },
  { name: "narrow", width: 420, height: 800 },
];
const THEMES = ["light", "dark"];

const IFRAME_CSP = [
  "default-src 'none'",
  "script-src 'unsafe-inline'",
  "style-src 'unsafe-inline'",
  "img-src data:",
  "connect-src 'none'",
  "frame-ancestors 'self'",
  "base-uri 'none'",
  "form-action 'none'",
].join("; ");

const HOST_CSP = [
  "default-src 'none'",
  "script-src 'unsafe-inline'",
  "style-src 'unsafe-inline'",
  "frame-src 'self'",
  "base-uri 'none'",
  "form-action 'none'",
].join("; ");

function isExecutableFile(candidate) {
  if (!candidate) {
    return false;
  }
  try {
    const stat = fs.statSync(candidate);
    if (!stat.isFile()) {
      return false;
    }
    if (process.platform !== "win32") {
      fs.accessSync(candidate, fs.constants.X_OK);
    }
    return true;
  } catch {
    return false;
  }
}

function findBrowserBinary() {
  if (Object.hasOwn(process.env, "UI_BROWSER_BIN") && process.env.UI_BROWSER_BIN !== "") {
    return isExecutableFile(process.env.UI_BROWSER_BIN) ? process.env.UI_BROWSER_BIN : null;
  }

  const names =
    process.platform === "win32"
      ? ["google-chrome.exe", "chrome.exe", "chromium.exe", "chromium-browser.exe"]
      : ["google-chrome", "chromium", "chromium-browser"];

  const pathEnv = process.env.PATH ?? "";
  if (pathEnv) {
    for (const dir of pathEnv.split(path.delimiter)) {
      if (!dir) {
        continue;
      }
      for (const name of names) {
        const candidate = path.join(dir, name);
        if (isExecutableFile(candidate)) {
          return candidate;
        }
      }
    }
  }

  const fallbackCandidates = [];
  if (process.platform === "darwin") {
    fallbackCandidates.push(
      "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
      "/Applications/Chromium.app/Contents/MacOS/Chromium",
      "/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary",
    );
  } else if (process.platform === "win32") {
    for (const envKey of ["ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"]) {
      const base = process.env[envKey];
      if (!base) {
        continue;
      }
      fallbackCandidates.push(
        path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
        path.join(base, "Chromium", "Application", "chrome.exe"),
      );
    }
  } else {
    fallbackCandidates.push(
      "/usr/bin/google-chrome",
      "/usr/bin/chromium",
      "/usr/bin/chromium-browser",
      "/snap/bin/chromium",
    );
  }

  for (const candidate of fallbackCandidates) {
    if (isExecutableFile(candidate)) {
      return candidate;
    }
  }
  return null;
}

function makeFixtures() {
  const sourcesState = {
    schema_version: 1,
    ui_language: "en",
    active_essay_id: "URB7010-1",
    essay_title: "Urban Climate Interventions",
    essay_question: "How can cities reduce urban heat and transport emissions?",
    phase: "VERIFY_AND_REVISE",
    referencing_style: "harvard_ctr",
    referencing_style_label: "Harvard (Cite Them Right)",
    read_only: false,
    can_trash_archived: false,
    trash_scope: "",
    trash_state_sha256: "",
    review_passed: false,
    review_is_current: true,
    manuscript_revision: 2,
    manuscript_sha_short: "aaaaaaaa",
    review_sha_short: "aaaaaaaa",
    empty_reason: null,
    decision_ai_audit: null,
    ai_use_declaration: null,
    projects: [
      {
        essay_id: "URB7010-1",
        module: "URB7010",
        title: "Urban Climate Interventions",
        phase: "VERIFY_AND_REVISE",
        version_archived: false,
        version_archived_reason: null,
        status_label: "In progress",
        read_only: false,
      },
      {
        essay_id: "ARC7020-1",
        module: "ARC7020",
        title: "Completed Coastal Mobility Review",
        phase: "COMPILE",
        version_archived: true,
        version_archived_reason: "compiled",
        status_label: "Archived",
        read_only: true,
      },
    ],
    counts: {
      total: 3,
      cited: 1,
      planned: 1,
      unused: 1,
      retracted: 0,
      missing_pdf: 0,
    },
    sources: [
      {
        source_id: "S1",
        status: "cited",
        retracted: false,
        missing_pdf: false,
        pdf_file_uri: null,
        title: "Urban Heat Mitigation",
        authors: ["Smith, Alice", "Jones, Bob"],
        year: "2024",
        short_citation: "Smith & Jones (2024)",
        doi: "10.1000/heat.2024",
        journal: "Urban Studies",
        locator: "10.1000/heat.2024",
        formatted_reference:
          "Smith, A. and Jones, B. (2024) 'Urban Heat Mitigation', Urban Studies.",
        key_findings: ["Tree canopy lowers peak surface temperatures by 2-4 C."],
        planned_claims: [
          {
            claim_id: "C1",
            section_id: "sec-1",
            section_heading: "Cooling Measures",
            rhetorical_move: "argument",
            claim_text: "Canopy cools dense districts.",
            page: "12",
            quote_or_fact: "Tree canopy lowers peak temperatures by 2-4 C.",
          },
        ],
        draft_sections: [
          {
            section_id: "sec-1",
            heading: "Cooling Measures",
            pages: ["12"],
            citation_count: 1,
          },
        ],
        draft_citations: [
          {
            section_id: "sec-1",
            section_heading: "Cooling Measures",
            sentence_id: "s1",
            text: "Canopies cool dense streets.",
            page: "12",
            kind: "sentence",
            backing_quote: "Tree canopy lowers peak temperatures by 2-4 C.",
            backing_page: "12",
          },
        ],
        review_notes: [
          {
            section_id: "sec-1",
            sentence_id: "s1",
            severity: "advisory",
            essay_claim: "Canopies cool all streets equally.",
            source_says: "Peak surface temperatures dropped on shaded blocks.",
            suggested_fix: "Qualify the claim to shaded blocks.",
          },
        ],
        verification_status: "review_flagged",
        decision_verdicts: {
          supported: 1,
          overclaims: 1,
          contradicted: 0,
          not_addressed: 0,
          uncertain: 0,
          total: 2,
        },
        translated_title: "",
        summary_localized: "",
        quotes: ["Green canopies lower peak surface temperatures."],
        printed_pages: ["12"],
        pdf_page_index_map: { "12": 1 },
        pdf_total_pages: 1,
        title_casing: "raw",
        title_casing_advisories: [],
        citation_style_id: "harvard_ctr",
        citation_section_rule_id: "G2.1",
        citation_verdict: "ready",
        source_origin: "crossref",
        missing_fields: [],
        citation_diagnostics: [],
        manual_citation: null,
      },
      {
        source_id: "S2",
        status: "planned",
        retracted: false,
        missing_pdf: false,
        pdf_file_uri: null,
        title: "Transit Density and Emissions",
        authors: ["Patel, Priya"],
        year: "2023",
        short_citation: "Patel (2023)",
        doi: "10.1000/transit.2023",
        journal: "Transport Policy",
        locator: "10.1000/transit.2023",
        formatted_reference:
          "Patel, P. (2023) 'Transit Density and Emissions', Transport Policy.",
        key_findings: ["Rail corridors reduce household car use."],
        planned_claims: [
          {
            claim_id: "C2",
            section_id: "sec-2",
            section_heading: "Transit Policy",
            rhetorical_move: "synthesis",
            claim_text: "Rail corridors curb transport emissions.",
            page: "45",
            quote_or_fact: "Higher rail access correlates with lower car trips.",
          },
        ],
        draft_sections: [],
        draft_citations: [],
        review_notes: [],
        verification_status: "reviewed_supported",
        decision_verdicts: null,
        translated_title: "",
        summary_localized: "",
        quotes: ["Higher rail access correlates with lower car trips."],
        printed_pages: ["45"],
        pdf_page_index_map: {},
        pdf_total_pages: null,
        title_casing: "raw",
        title_casing_advisories: [],
        citation_style_id: "harvard_ctr",
        citation_section_rule_id: "G1.1",
        citation_verdict: "needs_input",
        source_origin: "unverified",
        missing_fields: ["publisher"],
        citation_diagnostics: [
          {
            code: "MISSING_PUBLISHER",
            severity: "warning",
            message: "Missing publisher name for this book.",
            location: "",
            source_id: "S2",
            suggestion: "Confirm the publisher from the original source.",
          },
        ],
        manual_citation: null,
      },
      {
        source_id: "S3",
        status: "planned",
        retracted: false,
        missing_pdf: false,
        pdf_file_uri: null,
        title: "Legacy Archival Map",
        authors: ["Ng, Mei"],
        year: "2022",
        short_citation: "Ng (2022)",
        doi: null,
        journal: null,
        locator: "",
        formatted_reference: "",
        key_findings: ["Archival street grid shows historic canal alignment."],
        planned_claims: [
          {
            claim_id: "C3",
            section_id: "sec-2",
            section_heading: "Transit Policy",
            rhetorical_move: "context",
            claim_text: "Historic rights of way shaped modern transit corridors.",
            page: "1",
            quote_or_fact: "Canal alignments remained intact through 1950.",
          },
        ],
        draft_sections: [],
        draft_citations: [],
        review_notes: [],
        verification_status: "unreviewed",
        decision_verdicts: null,
        translated_title: "",
        summary_localized: "",
        quotes: ["Canal alignments remained intact through 1950."],
        printed_pages: ["1"],
        pdf_page_index_map: {},
        pdf_total_pages: null,
        title_casing: "raw",
        title_casing_advisories: [],
        citation_style_id: "harvard_ctr",
        citation_section_rule_id: "G19.18",
        citation_verdict: "refused",
        source_origin: "user_entered",
        missing_fields: ["ctr_section"],
        citation_diagnostics: [
          {
            code: "UNSUPPORTED_SECTION",
            severity: "error",
            message: "Section G19.18 is not supported by the verified citation kernel.",
            location: "",
            source_id: "S3",
            suggestion: "Choose a supported Cite Them Right section.",
          },
        ],
        manual_citation: null,
      },
    ],
    activity: {
      schema_version: 1,
      ui_language: "en",
      roles: [
        {
          role_id: "you",
          label: "You",
          description: "Brief and feedback.",
          badge: "Student",
          status_label: "Active",
          tone: "info",
          step_count: 1,
        },
        {
          role_id: "writer",
          label: "Writer",
          description: "Drafting and revision.",
          badge: "Draft 2",
          status_label: "Revising",
          tone: "info",
          step_count: 2,
        },
        {
          role_id: "fact_check",
          label: "Fact Check",
          description: "Claim support checks.",
          badge: "1 issue",
          status_label: "Flagged",
          tone: "warn",
          step_count: 1,
        },
        {
          role_id: "reviewer",
          label: "Reviewer",
          description: "Independent review.",
          badge: "Round 1",
          status_label: "Needs revision",
          tone: "warn",
          step_count: 1,
        },
      ],
      flow_edges: [
        {
          edge_id: "you_to_writer",
          from_node: "you",
          to_node: "writer",
          label: "Plan approved",
          tone: "ok",
          active: true,
          event_ids: ["ev-brief"],
        },
        {
          edge_id: "writer_to_fact_check",
          from_node: "writer",
          to_node: "fact_check",
          label: "Draft 2",
          tone: "info",
          active: true,
          event_ids: ["ev-draft2"],
        },
        {
          edge_id: "fact_check_to_reviewer",
          from_node: "fact_check",
          to_node: "reviewer",
          label: "Facts checked ✓",
          tone: "ok",
          active: true,
          event_ids: ["ev-draft2"],
        },
        {
          edge_id: "reviewer_to_writer",
          from_node: "reviewer",
          to_node: "writer",
          label: "1 change requested",
          tone: "warn",
          active: true,
          event_ids: ["ev-1"],
        },
        {
          edge_id: "reviewer_to_final",
          from_node: "reviewer",
          to_node: "final",
          label: "Needs changes",
          tone: "warn",
          active: false,
          event_ids: [],
        },
      ],
      events: [
        {
          event_id: "ev-brief",
          kind: "brief_saved",
          sender_role: "you",
          recipient_role: "writer",
          sender_label: "You",
          recipient_label: "Writer",
          title: "Brief saved",
          summary: "Your assignment brief and requirements were saved.",
          timestamp: "2026-01-15T09:10:00Z",
          round_label: "",
          review_round: null,
          status_label: "Brief saved",
          tone: "info",
          draft_match_label: "",
          draft_is_current: false,
          updated_sections: [],
          examiner_summary: "",
          requested_changes: [],
          claim_checks: [],
          fact_check_items: [],
          deliverables: [],
        },
        {
          event_id: "ev-plan",
          kind: "plan_drafted",
          sender_role: "writer",
          recipient_role: "you",
          sender_label: "Writer",
          recipient_label: "You",
          title: "Essay plan drafted",
          summary: "A structured essay plan was prepared for your review.",
          timestamp: "2026-01-15T09:25:00Z",
          round_label: "",
          review_round: null,
          status_label: "Plan drafted",
          tone: "info",
          draft_match_label: "",
          draft_is_current: false,
          updated_sections: [],
          examiner_summary: "",
          requested_changes: [],
          claim_checks: [],
          fact_check_items: [],
          deliverables: [],
        },
        {
          event_id: "ev-draft2",
          kind: "draft_saved",
          sender_role: "writer",
          recipient_role: "fact_check",
          sender_label: "Writer",
          recipient_label: "Fact Check",
          title: "Draft 2 saved",
          summary: "Saved a new version of your essay ready for automatic checks.",
          timestamp: "2026-01-15T09:45:00Z",
          round_label: "",
          review_round: null,
          status_label: "Draft 2",
          tone: "info",
          draft_match_label: "",
          draft_is_current: false,
          updated_sections: ["Cooling Measures"],
          examiner_summary: "",
          requested_changes: [],
          claim_checks: [],
          fact_check_items: [],
          deliverables: [],
        },
        {
          event_id: "ev-1",
          kind: "review_round",
          sender_role: "reviewer",
          recipient_role: "writer",
          sender_label: "Reviewer",
          recipient_label: "Writer",
          title: "Round 1 — 1 change requested",
          summary: "Qualify the canopy cooling claim to shaded blocks.",
          timestamp: "2026-01-15T10:00:00Z",
          round_label: "Round 1",
          review_round: 1,
          status_label: "1 change requested",
          tone: "warn",
          draft_match_label: "Checked against your latest draft ✓",
          draft_is_current: true,
          updated_sections: ["Cooling Measures"],
          examiner_summary: "One citation needs tighter wording.",
          requested_changes: [],
          claim_checks: [],
          fact_check_items: [],
          deliverables: [],
        },
      ],
      readiness: {
        is_ready: false,
        headline: "Revision in progress",
        detail: "Resolve the flagged claim before compiling the final Word file.",
        status_label: "Needs revision",
        tone: "warn",
        deliverables: [],
      },
      latest_draft_number: 2,
      review_round_count: 1,
      empty_reason: null,
      decision_checks: {
        papers_ranked: 2,
        plan_check: null,
        claim_check: {
          stage_id: "claim_check",
          title: "Claim check",
          checked_count: 2,
          issue_count: 1,
          pills: [
            { label: "Goes further than paper", count: 1, tone: "warn" },
            { label: "Supported", count: 1, tone: "ok" },
          ],
          items: [
            {
              status_label: "Goes further than paper",
              tone: "warn",
              source_label: "Smith & Jones (2024)",
              claim_text: "Canopies cool all streets equally.",
              source_quote: "Peak surface temperatures dropped on shaded blocks.",
              section_label: "Cooling Measures",
            },
          ],
        },
        pdf_page_check: null,
        used_local_backup: false,
        verified_pdf_count: 2,
        cited_count: 1,
        quote_count: 2,
        missing_pdf_count: 0,
        retracted_count: 0,
      },
      tutor_comments: [],
      tutor_comment_count: 0,
    },
  };

  const writingSheetState = {
    schema_version: 1,
    ui_language: "en",
    active_essay_id: "URB7010-1",
    essay_title: "Urban Climate Interventions",
    phase: "MICRO_SHEET_AND_DRAFTING",
    read_only: false,
    plan_approved: true,
    can_edit: true,
    writing_sheet_status: "pending",
    recommended_points: 2,
    target_words: 1200,
    has_draft: false,
    saved_note_count: 0,
    total_note_words: 0,
    empty_reason: null,
    points: [
      {
        section_id: "sec-1",
        heading: "Cooling Measures",
        heading_subtitle: "",
        target_words: 600,
        goal: "Explain urban canopy cooling evidence for shaded streets across dense commercial corridors. Assess why nocturnal heat retention in asphalt limits vegetation-only interventions and requires complementary cool-pavement design. Compare afternoon canopy cooling with nocturnal heat retention and equity trade-offs across lower-income metropolitan wards.",
        guide_paragraph: "Urban tree canopy expansion substantially lowers peak afternoon street-level surface temperatures along shaded commercial corridors (@S1, p. 12). However, nocturnal heat stored in dense asphalt surfaces limits vegetation-only interventions, motivating complementary cool-pavement design and equitable maintenance funding across lower-income metropolitan wards.",
        guide_is_fallback: false,
        sources: [
          {
            source_id: "S1",
            short_citation: "Smith & Jones (2024)",
            title: "Urban Heat Mitigation",
            page: "12",
            excerpt: "Tree canopy lowers peak temperatures by 2-4 C.",
            summary: "Shaded blocks record lower afternoon heat.",
          },
        ],
        note_text: "",
        word_count: 0,
      },
      {
        section_id: "sec-2",
        heading: "Transit Policy",
        heading_subtitle: "",
        target_words: 600,
        goal: "Synthesise evidence on rail corridors and private car use.",
        guide_paragraph: "Synthesise evidence on rail corridors and private car use across high-density metropolitan districts.",
        guide_is_fallback: true,
        sources: [],
        note_text: "",
        word_count: 0,
      },
    ],
  };

  const draftState = {
    schema_version: 1,
    active_essay_id: "URB7010-1",
    essay_title: "Urban Climate Interventions",
    essay_title_subtitle: "",
    referencing_style: "harvard_ctr",
    phase: "VERIFY_AND_REVISE",
    ui_language: "en",
    read_only: false,
    ir_sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    draft_version: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    total_word_count: 420,
    selected_section_id: "sec-1",
    selected_section_word_count: 210,
    review_state: "flagged",
    draft_approved_for_compile: false,
    total_note_count: 1,
    reviewer_note_count: 1,
    decision_note_count: 0,
    filter_mode: "section",
    query: "",
    truncated: false,
    advisories: [],
    sections: [
      {
        section_id: "sec-1",
        index: 1,
        heading: "Cooling Measures",
        heading_subtitle: "",
        word_count: 210,
        note_count: 1,
        drafted: true,
      },
      {
        section_id: "sec-2",
        index: 2,
        heading: "Transit Policy",
        heading_subtitle: "",
        word_count: 210,
        note_count: 0,
        drafted: true,
      },
    ],
    paragraphs: [
      {
        section_id: "sec-1",
        section_index: 1,
        section_heading: "Cooling Measures",
        paragraph_index: 1,
        sentences: [
          {
            section_id: "sec-1",
            section_index: 1,
            section_heading: "Cooling Measures",
            sentence_id: "s1",
            paragraph_index: 1,
            sentence_index: 1,
            prose_text:
              "Urban tree canopies significantly lower afternoon surface temperatures in shaded blocks.",
            display_text:
              "Urban tree canopies significantly lower afternoon surface temperatures in shaded blocks (Smith & Jones, 2024, p. 12).",
            raw_text:
              "Urban tree canopies significantly lower afternoon surface temperatures in shaded blocks [@S1, p. 12].",
            citation_summary: "(Smith & Jones, 2024, p. 12)",
            citations: [
              {
                source_id: "S1",
                formatted: "(Smith & Jones, 2024, p. 12)",
                page: "12",
                title: "Urban Heat Mitigation",
                summary: "Shaded blocks cool by 2-4 C.",
                excerpt: "Tree canopy lowers peak temperatures by 2-4 C.",
                pdf_page_index: 1,
                pdf_total_pages: 1,
              },
            ],
            origin: "assistant",
            notes: [
              {
                source_kind: "reviewer",
                severity: "advisory",
                label: "Qualify scope",
                detail: "Specify shaded streets rather than all urban blocks.",
                source_says: "Peak surface temperatures dropped on shaded blocks.",
                suggested_fix: "Qualify to shaded streets.",
                source_id: "S1",
              },
            ],
          },
          {
            section_id: "sec-1",
            section_index: 1,
            section_heading: "Cooling Measures",
            sentence_id: "s2",
            paragraph_index: 1,
            sentence_index: 2,
            prose_text:
              "Rail corridors also correlate with fewer private car trips in dense districts.",
            display_text:
              "Rail corridors also correlate with fewer private car trips in dense districts (Patel, 2023, p. 45).",
            raw_text:
              "Rail corridors also correlate with fewer private car trips in dense districts [@S2, p. 45].",
            citation_summary: "(Patel, 2023, p. 45)",
            citations: [
              {
                source_id: "S2",
                formatted: "(Patel, 2023, p. 45)",
                page: "45",
                title: "Transit Density and Emissions",
                summary: "Rail corridors reduce car trips.",
                excerpt: "Higher rail access correlates with lower car trips.",
                pdf_page_index: null,
                pdf_total_pages: null,
              },
            ],
            origin: "assistant",
            notes: [],
          },
        ],
      },
    ],
  };

  const archivedSourcesState = {
    schema_version: 1,
    ui_language: "en",
    active_essay_id: "ARC7020-1",
    essay_title: "Completed Coastal Mobility Review",
    essay_question: "How do coastal bus lanes improve commuter reliability?",
    phase: "COMPILE",
    referencing_style: "harvard_ctr",
    referencing_style_label: "Harvard (Cite Them Right)",
    read_only: true,
    can_trash_archived: true,
    trash_scope: "module",
    trash_state_sha256: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    review_passed: true,
    review_is_current: true,
    manuscript_revision: 3,
    manuscript_sha_short: "bbbbbbbb",
    review_sha_short: "bbbbbbbb",
    empty_reason: null,
    decision_ai_audit: null,
    ai_use_declaration: null,
    projects: sourcesState.projects,
    counts: {
      total: 1,
      cited: 1,
      planned: 0,
      unused: 0,
      retracted: 0,
      missing_pdf: 0,
    },
    sources: [sourcesState.sources[0]],
    activity: sourcesState.activity,
  };

  const emptySourcesState = {
    schema_version: 1,
    ui_language: "en",
    active_essay_id: null,
    essay_title: "",
    essay_question: "",
    phase: "",
    referencing_style: "",
    referencing_style_label: "",
    read_only: false,
    can_trash_archived: false,
    trash_scope: "",
    trash_state_sha256: "",
    review_passed: null,
    review_is_current: false,
    manuscript_revision: null,
    manuscript_sha_short: "",
    review_sha_short: "",
    empty_reason: "No essay projects found yet.",
    decision_ai_audit: null,
    ai_use_declaration: null,
    projects: [],
    counts: {
      total: 0,
      cited: 0,
      planned: 0,
      unused: 0,
      retracted: 0,
      missing_pdf: 0,
    },
    sources: [],
    activity: {
      schema_version: 1,
      ui_language: "en",
      roles: sourcesState.activity.roles.map((r) =>
        Object.assign({}, r, { status_label: "Not started", tone: "neutral", step_count: 0 }),
      ),
      flow_edges: sourcesState.activity.flow_edges.map((e) =>
        Object.assign({}, e, { tone: "neutral", active: false, event_ids: [] }),
      ),
      events: [],
      readiness: {
        is_ready: false,
        headline: "Not ready yet",
        detail:
          "Your final Word file will appear here once your plan is approved, drafted, reviewed, and exported.",
        status_label: "Not started",
        tone: "neutral",
        deliverables: [],
      },
      latest_draft_number: null,
      review_round_count: 0,
      empty_reason: "No activity saved yet.",
      decision_checks: null,
      tutor_comments: [],
      tutor_comment_count: 0,
    },
  };

  const draftStateSec2 = {
    schema_version: 1,
    active_essay_id: "URB7010-1",
    essay_title: "Urban Climate Interventions",
    essay_title_subtitle: "",
    referencing_style: "harvard_ctr",
    phase: "VERIFY_AND_REVISE",
    ui_language: "en",
    read_only: false,
    ir_sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    draft_version: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    total_word_count: 420,
    selected_section_id: "sec-2",
    selected_section_word_count: 210,
    review_state: "flagged",
    draft_approved_for_compile: false,
    total_note_count: 1,
    reviewer_note_count: 1,
    decision_note_count: 0,
    filter_mode: "section",
    query: "",
    truncated: false,
    advisories: [],
    sections: draftState.sections,
    paragraphs: [
      {
        section_id: "sec-2",
        section_index: 2,
        section_heading: "Transit Policy",
        paragraph_index: 1,
        sentences: [
          {
            section_id: "sec-2",
            section_index: 2,
            section_heading: "Transit Policy",
            sentence_id: "s3",
            paragraph_index: 1,
            sentence_index: 1,
            prose_text:
              "Dedicated rail and bus corridors curb commuter car dependency across outer rings.",
            display_text:
              "Dedicated rail and bus corridors curb commuter car dependency across outer rings (Patel, 2023, p. 45).",
            raw_text:
              "Dedicated rail and bus corridors curb commuter car dependency across outer rings [@S2, p. 45].",
            citation_summary: "(Patel, 2023, p. 45)",
            citations: [
              {
                source_id: "S2",
                formatted: "(Patel, 2023, p. 45)",
                page: "45",
                title: "Transit Density and Emissions",
                summary: "Rail corridors reduce car trips.",
                excerpt: "Higher rail access correlates with lower car trips.",
                pdf_page_index: null,
                pdf_total_pages: null,
              },
            ],
            origin: "assistant",
            notes: [],
          },
        ],
      },
    ],
  };

  return {
    sourcesState,
    archivedSourcesState,
    emptySourcesState,
    writingSheetState,
    draftState,
    draftStateSec2,
  };
}

function escapeJsonForScript(data) {
  return JSON.stringify(data)
    .replaceAll("<", "\\u003c")
    .replaceAll("\u2028", "\\u2028")
    .replaceAll("\u2029", "\\u2029");
}

function buildHostHtml(fixtures) {
  const safeFixtures = escapeJsonForScript(fixtures);
  return `<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Companion UI Browser Host</title>
    <style>
      html, body {
        margin: 0;
        padding: 0;
        width: 100%;
        height: 100%;
        overflow: hidden;
        background: #ffffff;
      }
      #app-frame {
        display: block;
        width: 100%;
        height: 100vh;
        border: 0;
      }
    </style>
  </head>
  <body>
    <iframe
      id="app-frame"
      title="Essay Writer Companion"
      src="/app/sources.html"
      sandbox="allow-scripts allow-same-origin"
    ></iframe>
    <script type="application/json" id="host-fixtures">${safeFixtures}</script>
    <script>
      (() => {
        const frame = document.getElementById("app-frame");
        const fixtures = JSON.parse(document.getElementById("host-fixtures").textContent);
        let initialized = false;
        let currentTheme = "light";
        let emptyMode = false;
        let archivedTrashed = false;
        let editCounter = 0;
        let uiLangOverride = null;
        let sourcesOverride = null;
        let archivedSourcesOverride = null;
        let manualFailureMode = null;
        let manualDelayMs = 0;
        let liveSourcesState = JSON.parse(JSON.stringify(fixtures.sourcesState));
        const cspViolations = [];
        const toolCalls = [];
        let liveWritingSheet = JSON.parse(JSON.stringify(fixtures.writingSheetState));
        let liveDraftSec1 = JSON.parse(JSON.stringify(fixtures.draftState));
        let liveDraftSec2 = JSON.parse(JSON.stringify(fixtures.draftStateSec2));

        function resetRuntimeState() {
          emptyMode = false;
          archivedTrashed = false;
          editCounter = 0;
          uiLangOverride = null;
          sourcesOverride = null;
          archivedSourcesOverride = null;
          manualFailureMode = null;
          manualDelayMs = 0;
          liveSourcesState = JSON.parse(JSON.stringify(fixtures.sourcesState));
          toolCalls.length = 0;
          liveWritingSheet = JSON.parse(JSON.stringify(fixtures.writingSheetState));
          liveDraftSec1 = JSON.parse(JSON.stringify(fixtures.draftState));
          liveDraftSec2 = JSON.parse(JSON.stringify(fixtures.draftStateSec2));
        }

        frame.addEventListener("load", () => {
          const doc = frame.contentDocument;
          if (doc) {
            doc.addEventListener("securitypolicyviolation", (event) => {
              cspViolations.push(event.violatedDirective + ": " + event.blockedURI);
            });
          }
        });

        function postToFrame(payload) {
          if (frame.contentWindow) {
            frame.contentWindow.postMessage(payload, "*");
          }
        }

        function currentProjects() {
          if (archivedTrashed) {
            return fixtures.sourcesState.projects.filter((p) => p.essay_id !== "ARC7020-1");
          }
          return fixtures.sourcesState.projects;
        }

        function handleToolCall(name, args) {
          const safeArgs = args && typeof args === "object" ? args : {};
          toolCalls.push({ name, args: safeArgs });
          if (name === "essay_ui_sources_state") {
            if (emptyMode) {
              return { isError: false, structuredContent: fixtures.emptySourcesState };
            }
            if (safeArgs.essay_id === "ARC7020-1" && !archivedTrashed) {
              const baseArch = archivedSourcesOverride || fixtures.archivedSourcesState;
              return {
                isError: false,
                structuredContent: Object.assign({}, baseArch, {
                  ui_language: uiLangOverride || baseArch.ui_language,
                  projects: currentProjects(),
                }),
              };
            }
            const baseMain = sourcesOverride || liveSourcesState;
            return {
              isError: false,
              structuredContent: Object.assign({}, baseMain, {
                ui_language: uiLangOverride || baseMain.ui_language,
                projects: currentProjects(),
              }),
            };
          }
          if (name === "essay_ui_source_set_manual_citation") {
            if (manualFailureMode === "readonly") {
              return {
                isError: true,
                structuredContent: {
                  ok: false,
                  error_code: "version-archived-readonly",
                  summary: "This version is read-only.",
                },
              };
            }
            if (manualFailureMode === "error") {
              return {
                isError: true,
                structuredContent: {
                  ok: false,
                  error_code: "manual-citation-not-refused",
                  summary: "Could not save manual citation.",
                },
              };
            }
            const baseMain = sourcesOverride || liveSourcesState;
            const isClear = Boolean(safeArgs.clear);
            const nextSources = baseMain.sources.map((src) => {
              if (src.source_id !== safeArgs.source_id) {
                return src;
              }
              if (isClear) {
                return Object.assign({}, src, {
                  citation_verdict: "refused",
                  manual_citation: null,
                });
              }
              return Object.assign({}, src, {
                citation_verdict: "manual_unverified",
                manual_citation: {
                  in_text: String(safeArgs.in_text || ""),
                  reference_text: String(safeArgs.reference_text || ""),
                },
              });
            });
            const nextState = Object.assign({}, baseMain, {
              ui_language: uiLangOverride || baseMain.ui_language,
              sources: nextSources,
              projects: currentProjects(),
            });
            if (sourcesOverride) {
              sourcesOverride = nextState;
            } else {
              liveSourcesState = nextState;
            }
            return { isError: false, structuredContent: nextState };
          }
          if (name === "essay_ui_writing_sheet") {
            if (emptyMode) {
              return {
                isError: false,
                structuredContent: Object.assign({}, fixtures.writingSheetState, {
                  active_essay_id: null,
                  essay_title: "",
                  phase: "",
                  plan_approved: false,
                  can_edit: false,
                  saved_note_count: 0,
                  total_note_words: 0,
                  points: [],
                  empty_reason: "No essay projects found yet.",
                }),
              };
            }
            if (safeArgs.essay_id === "ARC7020-1" && !archivedTrashed) {
              return {
                isError: false,
                structuredContent: Object.assign({}, fixtures.writingSheetState, {
                  active_essay_id: "ARC7020-1",
                  essay_title: "Completed Coastal Mobility Review",
                  phase: "COMPILE",
                  read_only: true,
                  can_edit: false,
                }),
              };
            }
            if (safeArgs.action === "skip") {
              liveWritingSheet = Object.assign({}, liveWritingSheet, {
                writing_sheet_status: "skipped",
              });
              return { isError: false, structuredContent: liveWritingSheet };
            }
            if (safeArgs.action === "save" || safeArgs.action === "autosave") {
              const incoming = Array.isArray(safeArgs.notes) ? safeArgs.notes : [];
              const bySec = new Map(
                incoming.map((n) => [String(n.section_id || ""), String(n.text || "")]),
              );
              let savedCount = 0;
              let totalWords = 0;
              const nextPoints = liveWritingSheet.points.map((pt) => {
                const txt = bySec.has(pt.section_id) ? bySec.get(pt.section_id) : pt.note_text;
                const wc = txt.trim() ? txt.trim().split(/\s+/).length : 0;
                if (wc > 0) savedCount += 1;
                totalWords += wc;
                return Object.assign({}, pt, { note_text: txt, word_count: wc });
              });
              liveWritingSheet = Object.assign({}, liveWritingSheet, {
                points: nextPoints,
                saved_note_count: savedCount,
                total_note_words: totalWords,
                writing_sheet_status:
                  safeArgs.action === "save" ? "imported" : liveWritingSheet.writing_sheet_status,
              });
              return { isError: false, structuredContent: liveWritingSheet };
            }
            return { isError: false, structuredContent: liveWritingSheet };
          }
          if (name === "essay_ui_draft_state") {
            if (emptyMode) {
              return {
                isError: false,
                structuredContent: Object.assign({}, fixtures.draftState, {
                  active_essay_id: null,
                  essay_title: "",
                  phase: "",
                  ir_sha256: "",
                  draft_version: "",
                  total_word_count: 0,
                  selected_section_id: null,
                  selected_section_word_count: 0,
                  total_note_count: 0,
                  reviewer_note_count: 0,
                  decision_note_count: 0,
                  sections: [],
                  paragraphs: [],
                }),
              };
            }
            if (safeArgs.essay_id === "ARC7020-1" && !archivedTrashed) {
              return {
                isError: false,
                structuredContent: Object.assign({}, fixtures.draftState, {
                  active_essay_id: "ARC7020-1",
                  essay_title: "Completed Coastal Mobility Review",
                  phase: "COMPILE",
                  read_only: true,
                }),
              };
            }
            if (safeArgs.section_id === "sec-2") {
              return { isError: false, structuredContent: liveDraftSec2 };
            }
            return { isError: false, structuredContent: liveDraftSec1 };
          }
          if (name === "essay_ui_draft_save_section") {
            editCounter += 1;
            const nextSha = String(editCounter).padStart(64, "c");
            const targetSec = safeArgs.section_id === "sec-2" ? liveDraftSec2 : liveDraftSec1;
            const rawMd = String(safeArgs.markdown || "").trim();
            const firstPara = targetSec.paragraphs[0];
            const baseSent = firstPara && firstPara.sentences[0] ? firstPara.sentences[0] : null;
            const displayMd = rawMd
              .replaceAll("[@S1, p. 12]", "(Smith & Jones, 2024, p. 12)")
              .replaceAll("[@S2, p. 45]", "(Patel, 2023, p. 45)");
            const updatedSent = baseSent
              ? Object.assign({}, baseSent, {
                  prose_text: rawMd.replace(/\[@[^\]]+\]/g, "").trim(),
                  display_text: displayMd,
                  raw_text: rawMd,
                  origin: "student_repaired",
                })
              : null;
            const updated = Object.assign({}, targetSec, {
              ir_sha256: nextSha,
              draft_version: nextSha,
              paragraphs: updatedSent
                ? [Object.assign({}, firstPara, { sentences: [updatedSent] })]
                : targetSec.paragraphs,
            });
            if (safeArgs.section_id === "sec-2") {
              liveDraftSec2 = updated;
            } else {
              liveDraftSec1 = updated;
            }
            return { isError: false, structuredContent: updated };
          }
          if (name === "essay_ui_delete_archived") {
            if (
              safeArgs.essay_id === "ARC7020-1" &&
              safeArgs.expected_state_sha256 === fixtures.archivedSourcesState.trash_state_sha256
            ) {
              archivedTrashed = true;
              return {
                isError: false,
                structuredContent: {
                  ok: true,
                  summary: "Moved archived essay ARC7020-1 to the Trash.",
                  data: {
                    trashed: true,
                    canceled: false,
                    scope: "module",
                    module: "ARC7020",
                    essay_id: "ARC7020-1",
                  },
                },
              };
            }
            return {
              isError: true,
              structuredContent: {
                ok: false,
                error_code: "stale-trash-state",
                summary: "Saved data changed before it could be moved to Trash.",
              },
            };
          }
          return { isError: false, structuredContent: {} };
        }

        window.addEventListener("message", (event) => {
          if (event.source !== frame.contentWindow) {
            return;
          }
          const msg = event.data;
          if (!msg || typeof msg !== "object") {
            return;
          }
          if (msg.method === "ui/initialize") {
            postToFrame({
              jsonrpc: "2.0",
              id: msg.id,
              result: {
                protocolVersion: msg.params && msg.params.protocolVersion ? msg.params.protocolVersion : "2026-01-26",
                hostInfo: { name: "ui-browser-test-host", version: "1.0.0" },
                hostCapabilities: {
                  serverTools: {},
                  message: {},
                  updateModelContext: {},
                },
                hostContext: {
                  theme: currentTheme,
                  locale: "en",
                  displayMode: "inline",
                },
              },
            });
          } else if (msg.method === "ui/notifications/initialized") {
            initialized = true;
          } else if (msg.method === "tools/call") {
            const params = msg.params || {};
            const respond = () => {
              const resp = handleToolCall(params.name, params.arguments);
              postToFrame({ jsonrpc: "2.0", id: msg.id, result: resp });
            };
            if (params.name === "essay_ui_source_set_manual_citation" && manualDelayMs > 0) {
              const delay = manualDelayMs;
              setTimeout(respond, delay);
            } else {
              respond();
            }
          } else if (msg.method === "ui/message" || msg.method === "ui/update-model-context") {
            if (msg.id !== undefined) {
              postToFrame({ jsonrpc: "2.0", id: msg.id, result: {} });
            }
          }
        });

        window.__uiHost = {
          isInitialized: () => initialized,
          getTheme: () => currentTheme,
          getCspViolations: () => cspViolations.slice(),
          getToolCalls: () => toolCalls.slice(),
          getBaseSourcesState: () => JSON.parse(JSON.stringify(fixtures.sourcesState)),
          getBaseArchivedState: () => JSON.parse(JSON.stringify(fixtures.archivedSourcesState)),
          setEmptyMode: (flag) => {
            emptyMode = Boolean(flag);
          },
          setManualOptions: (opts) => {
            const safe = opts && typeof opts === "object" ? opts : {};
            manualFailureMode = safe.failureMode ?? null;
            manualDelayMs = Number(safe.delayMs || 0);
          },
          setSourcesOverride: (state) => {
            sourcesOverride = state ? JSON.parse(JSON.stringify(state)) : null;
          },
          setArchivedSourcesOverride: (state) => {
            archivedSourcesOverride = state ? JSON.parse(JSON.stringify(state)) : null;
          },
          setLanguage: (lang) => {
            uiLangOverride = lang || null;
          },
          resetRuntimeState,
          setTheme: (theme) => {
            currentTheme = theme;
            postToFrame({
              jsonrpc: "2.0",
              method: "ui/notifications/host-context-changed",
              params: { theme },
            });
          },
        };
      })();
    </script>
  </body>
</html>`;
}

async function startServer(sourcesHtml, hostHtml) {
  const server = http.createServer((req, res) => {
    const reqUrl = new URL(req.url ?? "/", "http://127.0.0.1");
    if (reqUrl.pathname === "/") {
      res.writeHead(200, {
        "Content-Type": "text/html; charset=utf-8",
        "Content-Security-Policy": HOST_CSP,
        "Cache-Control": "no-store",
      });
      res.end(hostHtml);
      return;
    }
    if (reqUrl.pathname === "/app/sources.html") {
      res.writeHead(200, {
        "Content-Type": "text/html; charset=utf-8",
        "Content-Security-Policy": IFRAME_CSP,
        "Cache-Control": "no-store",
      });
      res.end(sourcesHtml);
      return;
    }
    if (reqUrl.pathname === "/favicon.ico") {
      res.writeHead(204);
      res.end();
      return;
    }
    res.writeHead(404, { "Content-Type": "text/plain; charset=utf-8" });
    res.end("Not found");
  });

  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  const addr = server.address();
  assert(addr && typeof addr === "object", "HTTP server failed to bind");
  return { server, url: `http://127.0.0.1:${addr.port}/` };
}

function isLoopbackHost(hostname) {
  return hostname === "127.0.0.1" || hostname === "localhost" || hostname === "[::1]";
}

async function waitForDevToolsPort(userDataDir, proc, exitState, timeoutMs = 15_000) {
  const activePortPath = path.join(userDataDir, "DevToolsActivePort");
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (exitState.exited) {
      throw new Error(
        `Browser exited prematurely (code=${exitState.code}, signal=${exitState.signal}): ${exitState.stderr}`,
      );
    }
    if (exitState.wsPort !== null) {
      return exitState.wsPort;
    }
    try {
      const content = fs.readFileSync(activePortPath, "utf8");
      const firstLine = content.split(/\r?\n/, 1)[0]?.trim();
      if (firstLine && /^\d+$/.test(firstLine)) {
        const port = Number(firstLine);
        if (port > 0 && port <= 65535) {
          return port;
        }
      }
    } catch {
      // DevToolsActivePort is written once Chrome finishes binding the socket.
    }
    await new Promise((r) => setTimeout(r, 50));
  }
  throw new Error(`Timed out waiting for Chrome DevTools port (pid=${proc.pid}): ${exitState.stderr}`);
}

class CdpClient {
  constructor(wsUrl) {
    const parsed = new URL(wsUrl);
    if (!isLoopbackHost(parsed.hostname)) {
      throw new Error(`Refusing non-loopback CDP endpoint: ${parsed.hostname}`);
    }
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.eventHandlers = new Map();
    this.closedError = null;
  }

  async open(timeoutMs = 10_000) {
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("Timed out connecting to CDP WebSocket")), timeoutMs);
      this.ws.addEventListener("open", () => {
        clearTimeout(timer);
        resolve();
      });
      this.ws.addEventListener("error", () => {
        clearTimeout(timer);
        reject(new Error("CDP WebSocket connection error"));
      });
    });

    this.ws.addEventListener("message", (event) => {
      const payload = JSON.parse(String(event.data));
      if (payload.id !== undefined) {
        const entry = this.pending.get(payload.id);
        if (!entry) {
          return;
        }
        this.pending.delete(payload.id);
        if (payload.error) {
          entry.reject(new Error(`CDP ${entry.method} failed: ${payload.error.message}`));
        } else {
          entry.resolve(payload.result ?? {});
        }
      } else if (payload.method) {
        const handlers = this.eventHandlers.get(payload.method);
        if (handlers) {
          for (const handler of handlers) {
            handler(payload.params ?? {});
          }
        }
      }
    });

    this.ws.addEventListener("close", () => {
      this.closedError = new Error("CDP WebSocket closed unexpectedly");
      for (const entry of this.pending.values()) {
        entry.reject(this.closedError);
      }
      this.pending.clear();
    });
  }

  on(method, handler) {
    let list = this.eventHandlers.get(method);
    if (!list) {
      list = [];
      this.eventHandlers.set(method, list);
    }
    list.push(handler);
  }

  send(method, params = {}) {
    if (this.closedError) {
      return Promise.reject(this.closedError);
    }
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject, method });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  close() {
    try {
      this.ws.close();
    } catch {
      // Ignore close errors during teardown.
    }
  }
}

async function evalValue(cdp, expression) {
  const result = await cdp.send("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  if (result.exceptionDetails) {
    const desc =
      result.exceptionDetails.exception?.description ?? result.exceptionDetails.text ?? "exception";
    throw new Error(`CDP evaluation failed: ${desc}`);
  }
  return result.result?.value;
}

async function waitFor(cdp, label, expression, timeoutMs = 10_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const val = await evalValue(cdp, expression);
    if (val) {
      return val;
    }
    await new Promise((r) => setTimeout(r, 40));
  }
  throw new Error(`Timed out waiting for: ${label}`);
}

async function clickPoint(cdp, x, y) {
  await cdp.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y });
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mousePressed",
    x,
    y,
    button: "left",
    clickCount: 1,
  });
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mouseReleased",
    x,
    y,
    button: "left",
    clickCount: 1,
  });
}

async function pressEscape(cdp) {
  await cdp.send("Input.dispatchKeyEvent", {
    type: "keyDown",
    key: "Escape",
    code: "Escape",
    windowsVirtualKeyCode: 27,
    nativeVirtualKeyCode: 27,
  });
  await cdp.send("Input.dispatchKeyEvent", {
    type: "keyUp",
    key: "Escape",
    code: "Escape",
    windowsVirtualKeyCode: 27,
    nativeVirtualKeyCode: 27,
  });
}

async function clickInFrame(cdp, selector) {
  const encodedSelector = JSON.stringify(selector);
  const point = await evalValue(
    cdp,
    `(() => {
      const frame = document.getElementById("app-frame");
      const doc = frame.contentDocument;
      const el = doc.querySelector(${encodedSelector});
      if (!el) return null;
      el.scrollIntoView({ block: "center", inline: "nearest" });
      const fr = frame.getBoundingClientRect();
      const er = el.getBoundingClientRect();
      if (er.width <= 0 || er.height <= 0) return null;
      return { x: fr.left + er.left + er.width / 2, y: fr.top + er.top + er.height / 2 };
    })()`,
  );
  assert(point, `Element not clickable or missing: ${selector}`);
  await evalValue(cdp, "new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))");
  const refreshed = await evalValue(
    cdp,
    `(() => {
      const frame = document.getElementById("app-frame");
      const el = frame.contentDocument.querySelector(${encodedSelector});
      if (!el) return null;
      const fr = frame.getBoundingClientRect();
      const er = el.getBoundingClientRect();
      if (er.width <= 0 || er.height <= 0) return null;
      return { x: fr.left + er.left + er.width / 2, y: fr.top + er.top + er.height / 2 };
    })()`,
  );
  assert(refreshed, `Element disappeared before click: ${selector}`);
  await clickPoint(cdp, refreshed.x, refreshed.y);
}

async function assertNoHorizontalOverflow(cdp, label) {
  const metrics = await evalValue(
    cdp,
    `(() => {
      const frame = document.getElementById("app-frame");
      const doc = frame.contentDocument;
      const win = frame.contentWindow;
      return {
        scrollWidth: doc.documentElement.scrollWidth,
        innerWidth: win.innerWidth,
        bodyWidth: doc.body.getBoundingClientRect().width,
      };
    })()`,
  );
  assert(
    metrics.scrollWidth <= metrics.innerWidth + 2,
    `${label}: horizontal overflow (scrollWidth=${metrics.scrollWidth}, innerWidth=${metrics.innerWidth})`,
  );
}

async function assertTabRendered(cdp, tabId, contentSelector, label) {
  await clickInFrame(cdp, `#${tabId}`);
  await waitFor(
    cdp,
    `${label} tab selected`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const tab = doc.getElementById(${JSON.stringify(tabId)});
      const content = doc.getElementById("content");
      return Boolean(tab && tab.getAttribute("aria-selected") === "true" && content && content.querySelector(${JSON.stringify(contentSelector)}));
    })()`,
  );
  const box = await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const el = doc.querySelector(${JSON.stringify(contentSelector)});
      const rect = el.getBoundingClientRect();
      return { width: rect.width, height: rect.height };
    })()`,
  );
  assert(box.width > 0 && box.height > 0, `${label}: content bounding box is empty`);
  await assertNoHorizontalOverflow(cdp, label);
}

async function checkProgressViewsFlow(cdp, viewport, label) {
  const flowMetrics = await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const win = document.getElementById("app-frame").contentWindow;
      const flowBtn = doc.querySelector('[data-progress-view="flow"]');
      const timelineBtn = doc.querySelector('[data-progress-view="timeline"]');
      const liveBadge = doc.querySelector(".live-indicator");
      const nodes = Array.from(doc.querySelectorAll(".flow-node"));
      const loopBtn = doc.querySelector(".flow-loop-btn");
      const activePaths = Array.from(doc.querySelectorAll(".flow-edge-path-active"));
      const visibleActive = activePaths.find((p) => {
        const r = p.getBoundingClientRect();
        return r.width > 0 || r.height > 0;
      });
      return {
        flowPressed: flowBtn ? flowBtn.getAttribute("aria-pressed") : null,
        timelinePressed: timelineBtn ? timelineBtn.getAttribute("aria-pressed") : null,
        liveVisible: Boolean(liveBadge && liveBadge.getBoundingClientRect().width > 0),
        nodeCount: nodes.length,
        nodeIds: nodes.map((n) => n.dataset.nodeId),
        minTargetOk: nodes.every((n) => {
          const r = n.getBoundingClientRect();
          return r.width >= 24 && r.height >= 24;
        }),
        hasLoopBtn: Boolean(loopBtn && loopBtn.getBoundingClientRect().width > 0),
        activeEdgeCount: activePaths.length,
        activeAnimName: visibleActive ? win.getComputedStyle(visibleActive).animationName : null,
      };
    })()`,
  );
  assert.equal(flowMetrics.flowPressed, "true", `${label}: Flow graph view must be active by default`);
  assert.equal(flowMetrics.timelinePressed, "false", `${label}: Timeline view must start unselected`);
  assert.equal(flowMetrics.liveVisible, true, `${label}: Live indicator must show on active essay`);
  assert.equal(flowMetrics.nodeCount, 5, `${label}: Flow graph must render 5 workflow nodes`);
  assert.deepEqual(
    flowMetrics.nodeIds,
    ["you", "writer", "fact_check", "reviewer", "final"],
    `${label}: Flow graph node order mismatch`,
  );
  assert.equal(flowMetrics.minTargetOk, true, `${label}: Flow nodes must meet >=24x24px target size`);
  assert.equal(flowMetrics.hasLoopBtn, true, `${label}: Ochre revision loop button must render`);
  assert(flowMetrics.activeEdgeCount > 0, `${label}: Active flow edge path must render`);
  assert.notEqual(flowMetrics.activeAnimName, "none", `${label}: Active flow edge should animate under default motion`);

  await clickInFrame(cdp, '.flow-node[data-node-id="fact_check"]');
  await waitFor(
    cdp,
    `${label}: Clicking Fact check node focuses Fact check detail panel`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const node = doc.querySelector('.flow-node[data-node-id="fact_check"]');
      const panel = doc.querySelector(".detail-panel");
      return Boolean(node && node.getAttribute("aria-pressed") === "true" && panel && panel.querySelector(".check-scorecard"));
    })()`,
  );

  await clickInFrame(cdp, ".flow-loop-btn");
  await waitFor(
    cdp,
    `${label}: Clicking ochre revision loop focuses Reviewer detail panel`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const loopBtn = doc.querySelector(".flow-loop-btn");
      const panel = doc.querySelector(".detail-panel");
      return Boolean(loopBtn && loopBtn.getAttribute("aria-pressed") === "true" && panel && panel.textContent.includes("One citation needs tighter wording."));
    })()`,
  );
  await assertNoHorizontalOverflow(cdp, `${label} [Flow graph]`);

  await cdp.send("Emulation.setEmulatedMedia", {
    features: [{ name: "prefers-reduced-motion", value: "reduce" }],
  });
  const reducedMotionCheck = await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const win = document.getElementById("app-frame").contentWindow;
      const activePaths = Array.from(doc.querySelectorAll(".flow-edge-path-active"));
      const visibleActive = activePaths.find((p) => {
        const r = p.getBoundingClientRect();
        return r.width > 0 || r.height > 0;
      });
      if (!visibleActive) return null;
      const cs = win.getComputedStyle(visibleActive);
      return { animationName: cs.animationName, strokeDasharray: cs.strokeDasharray };
    })()`,
  );
  await cdp.send("Emulation.setEmulatedMedia", { features: [] });
  assert(reducedMotionCheck, `${label}: Active edge missing during reduced-motion check`);
  assert.equal(
    reducedMotionCheck.animationName,
    "none",
    `${label}: Active edge must be static under prefers-reduced-motion: reduce`,
  );
  assert.equal(
    reducedMotionCheck.strokeDasharray,
    "none",
    `${label}: Active edge must render solid stroke under prefers-reduced-motion: reduce`,
  );

  await clickInFrame(cdp, '[data-progress-view="timeline"]');
  await waitFor(
    cdp,
    `${label}: Timeline view renders chronological milestones`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      return doc.querySelectorAll(".timeline-item-btn").length >= 4;
    })()`,
  );
  const timelineInfo = await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const items = Array.from(doc.querySelectorAll(".timeline-item-btn"));
      const times = items.map((el) => (el.querySelector(".timeline-time")?.textContent || "").trim());
      return {
        count: items.length,
        titles: items.map((el) => (el.querySelector(".timeline-title")?.textContent || "").trim()),
        allHaveClock: times.every((t) => /\\d{2}:\\d{2}/.test(t)),
      };
    })()`,
  );
  assert.equal(timelineInfo.count, 4, `${label}: Timeline must show all 4 chronological milestones`);
  assert.equal(timelineInfo.titles[0], "Brief saved", `${label}: First timeline milestone must be Brief saved`);
  assert.equal(timelineInfo.titles[1], "Essay plan drafted", `${label}: Second timeline milestone must be Essay plan drafted`);
  assert.equal(timelineInfo.allHaveClock, true, `${label}: Every timeline milestone must include local HH:MM clock`);

  await clickInFrame(cdp, '.timeline-item-btn[data-event-id="ev-brief"]');
  await waitFor(
    cdp,
    `${label}: Clicking Brief saved milestone focuses detail panel`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const item = doc.querySelector('.timeline-item-btn[data-event-id="ev-brief"]');
      const panel = doc.querySelector(".detail-panel");
      return Boolean(item && item.getAttribute("aria-pressed") === "true" && panel && panel.textContent.includes("Brief saved"));
    })()`,
  );
  await assertNoHorizontalOverflow(cdp, `${label} [Timeline]`);

  await clickInFrame(cdp, '[data-progress-view="flow"]');
  await waitFor(
    cdp,
    `${label}: Switch back to Flow graph`,
    `Boolean(document.getElementById("app-frame").contentDocument.querySelector(".flow-stage"))`,
  );
}

async function checkSourcesPopover(cdp, label) {
  await clickInFrame(cdp, ".verify-trigger-btn");
  await waitFor(
    cdp,
    `${label}: Check claim popover opens`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const btn = doc.querySelector(".verify-trigger-btn");
      const panel = doc.querySelector(".proof-panel");
      if (!btn || !panel) return false;
      const rect = panel.getBoundingClientRect();
      return btn.getAttribute("aria-expanded") === "true" && rect.width > 0 && rect.height > 0;
    })()`,
  );
  await pressEscape(cdp);
  await waitFor(
    cdp,
    `${label}: Escape dismisses Check claim popover`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const btn = doc.querySelector(".verify-trigger-btn");
      const panel = doc.querySelector(".proof-panel");
      if (!btn || !panel) return false;
      const style = doc.defaultView.getComputedStyle(panel);
      return btn.getAttribute("aria-expanded") === "false" && style.display === "none";
    })()`,
  );

  await waitFor(
    cdp,
    `${label}: S1 renders ready provenance line with rule ID and origin, no note`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const row = doc.querySelector('article[data-source-id="S1"]');
      if (!row) return false;
      const prov = row.querySelector(".cite-prov");
      if (!prov) return false;
      const txt = prov.textContent || "";
      return (
        txt.includes("rule G2.1") &&
        txt.includes("from Crossref") &&
        !txt.includes("\\u00b7") &&
        !row.querySelector(".source-cite-meta") &&
        !row.querySelector(".source-cite-callout") &&
        !row.querySelector(".attention-item")
      );
    })()`,
  );

  await clickInFrame(cdp, 'article[data-source-id="S2"] .source-row-toggle');
  await waitFor(
    cdp,
    `${label}: S2 renders needs_input and unverified in one attention-item note`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const row = doc.querySelector('article[data-source-id="S2"]');
      if (!row) return false;
      const prov = row.querySelector(".cite-prov");
      const notes = row.querySelectorAll(".attention-item");
      if (!prov || notes.length !== 1) return false;
      const provTxt = prov.textContent || "";
      const noteTxt = notes[0].textContent || "";
      return (
        provTxt.includes("rule G1.1") &&
        !provTxt.includes("\\u00b7") &&
        noteTxt.includes("Needs input") &&
        noteTxt.includes("Add publisher to finish this citation.") &&
        noteTxt.includes("We couldn't match these details to a published record.")
      );
    })()`,
  );

  await clickInFrame(cdp, 'article[data-source-id="S3"] .source-row-toggle');
  await waitFor(
    cdp,
    `${label}: S3 renders refused UNSUPPORTED_SECTION note with collapsed Enter manually below it`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const row = doc.querySelector('article[data-source-id="S3"]');
      if (!row) return false;
      const prov = row.querySelector(".cite-prov");
      const note = row.querySelector(".attention-item");
      const details = row.querySelector("details.manual-entry");
      if (!prov || !note || !details) return false;
      const provTxt = prov.textContent || "";
      const noteTxt = note.textContent || "";
      return (
        !provTxt.includes("rule ") &&
        !provTxt.includes("\\u00b7") &&
        !row.querySelector(".source-ref-block") &&
        !note.contains(details) &&
        !details.open &&
        noteTxt.includes("Not supported in Harvard") &&
        noteTxt.includes("not supported by the verified citation kernel")
      );
    })()`,
  );
}

async function refreshSourcesInFrame(cdp, label) {
  await clickInFrame(cdp, "#refresh-btn");
  await waitFor(
    cdp,
    `${label}: refresh completed`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const btn = doc.getElementById("refresh-btn");
      return Boolean(btn && !btn.disabled && doc.querySelector(".source-list"));
    })()`,
  );
}

async function selectModuleInFrame(cdp, moduleCode) {
  await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const sel = doc.getElementById("project-select");
      if (!sel) throw new Error("Missing #project-select");
      sel.value = ${JSON.stringify(moduleCode)};
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    })()`,
  );
}

async function ensureSourceExpanded(cdp, sourceId) {
  await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const btn = doc.querySelector('article[data-source-id=${JSON.stringify(sourceId)}] .source-row-toggle');
      if (!btn) throw new Error("Missing source toggle for " + ${JSON.stringify(sourceId)});
      if (btn.getAttribute("aria-expanded") !== "true") {
        btn.click();
      }
    })()`,
  );
}

async function checkManualAndEdgeCitationFlows(cdp) {
  await cdp.send("Emulation.setDeviceMetricsOverride", {
    width: 1280,
    height: 820,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await evalValue(cdp, `window.__uiHost.resetRuntimeState(); window.__uiHost.setTheme("light");`);
  await clickInFrame(cdp, "#tab-sources");
  await refreshSourcesInFrame(cdp, "manual reset");

  await ensureSourceExpanded(cdp, "S3");
  await waitFor(
    cdp,
    "S3 collapsed Enter manually disclosure rendered",
    `Boolean(document.getElementById("app-frame").contentDocument.querySelector('article[data-source-id="S3"] details.manual-entry'))`,
  );
  await clickInFrame(cdp, 'article[data-source-id="S3"] details.manual-entry > summary');
  await waitFor(
    cdp,
    "S3 manual form opens with Save disabled",
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const saveBtn = doc.querySelector('[data-focus-key="manual-save:S3"]');
      return Boolean(saveBtn && saveBtn.disabled);
    })()`,
  );

  await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const inEl = doc.querySelector('textarea[data-manual-source-id="S3"][data-manual-field="in_text"]');
      const refEl = doc.querySelector('textarea[data-manual-source-id="S3"][data-manual-field="reference_text"]');
      inEl.value = "a".repeat(201);
      inEl.dispatchEvent(new Event("input", { bubbles: true }));
      refEl.value = "Ng, M. (2022). Legacy Archival Map.";
      refEl.dispatchEvent(new Event("input", { bubbles: true }));
    })()`,
  );
  await waitFor(
    cdp,
    "Over-limit pasted text is not truncated and shows aria-live counter with is-over",
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const inEl = doc.querySelector('textarea[data-manual-source-id="S3"][data-manual-field="in_text"]');
      const counter = doc.querySelector('article[data-source-id="S3"] .char-count');
      const saveBtn = doc.querySelector('[data-focus-key="manual-save:S3"]');
      return Boolean(
        inEl && inEl.value.length === 201 &&
        counter && !counter.hidden && counter.classList.contains("is-over") &&
        counter.getAttribute("aria-live") === "polite" &&
        counter.textContent.includes("201 / 200") &&
        saveBtn && saveBtn.disabled
      );
    })()`,
  );

  await evalValue(
    cdp,
    `(() => {
      window.__uiHost.setManualOptions({ failureMode: "error", delayMs: 0 });
      const doc = document.getElementById("app-frame").contentDocument;
      const inEl = doc.querySelector('textarea[data-manual-source-id="S3"][data-manual-field="in_text"]');
      inEl.value = "(Ng, 2022)";
      inEl.dispatchEvent(new Event("input", { bubbles: true }));
    })()`,
  );
  await clickInFrame(cdp, '[data-focus-key="manual-save:S3"]');
  await waitFor(
    cdp,
    "Save failure shows notice-bar error and keeps typed draft",
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const notice = doc.getElementById("notice-bar");
      const inEl = doc.querySelector('textarea[data-manual-source-id="S3"][data-manual-field="in_text"]');
      return Boolean(
        notice && !notice.hidden && notice.dataset.kind === "error" &&
        notice.textContent.includes("Couldn't save. Try again.") &&
        inEl && inEl.value === "(Ng, 2022)" &&
        !doc.querySelector('article[data-source-id="S3"] .manual-badge')
      );
    })()`,
  );

  await evalValue(
    cdp,
    `window.__uiHost.setManualOptions({ failureMode: "readonly", delayMs: 0 });`,
  );
  await clickInFrame(cdp, '[data-focus-key="manual-save:S3"]');
  await waitFor(
    cdp,
    "Read-only refusal maps to Open the current version copy",
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const notice = doc.getElementById("notice-bar");
      return Boolean(
        notice && !notice.hidden && notice.dataset.kind === "error" &&
        notice.textContent.includes("Open the current version to enter it.")
      );
    })()`,
  );

  await evalValue(
    cdp,
    `window.__uiHost.setManualOptions({ failureMode: null, delayMs: 250 });`,
  );
  await clickInFrame(cdp, '[data-focus-key="manual-save:S3"]');
  await waitFor(
    cdp,
    "Refresh button is disabled while manual citation save is in flight",
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const refreshBtn = doc.getElementById("refresh-btn");
      return Boolean(refreshBtn && refreshBtn.disabled);
    })()`,
  );
  await waitFor(
    cdp,
    "Manual save renders hollow ochre badge, collapsed meta text without U+00B7, in-text row, actions, and re-enabled Refresh",
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const row = doc.querySelector('article[data-source-id="S3"]');
      const refreshBtn = doc.getElementById("refresh-btn");
      if (!row) return false;
      const metaManual = row.querySelector(".source-row-meta .source-row-manual");
      const dot = row.querySelector(".status-dot-manual");
      const badge = row.querySelector(".manual-badge");
      const prov = row.querySelector(".cite-prov");
      const inText = row.querySelector(".manual-intext-value");
      return Boolean(
        refreshBtn && !refreshBtn.disabled &&
        metaManual && metaManual.textContent === "Manual / unverified" &&
        !(metaManual.previousSibling && (metaManual.previousSibling.textContent || "").includes("\\u00b7")) &&
        dot && badge && badge.textContent.includes("Manual / unverified") &&
        inText && inText.textContent === "(Ng, 2022)" &&
        prov && prov.textContent === "Entered by you, not checked" &&
        row.querySelector('[data-focus-key="manual-edit:S3"]') &&
        row.querySelector('[data-focus-key="manual-clear:S3"]')
      );
    })()`,
  );
  await evalValue(
    cdp,
    `window.__uiHost.setManualOptions({ failureMode: null, delayMs: 0 });`,
  );

  await clickInFrame(cdp, '[data-focus-key="manual-edit:S3"]');
  await waitFor(
    cdp,
    "Edit reopens prefilled inline form",
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const inEl = doc.querySelector('textarea[data-manual-source-id="S3"][data-manual-field="in_text"]');
      return Boolean(inEl && inEl.value === "(Ng, 2022)");
    })()`,
  );
  await clickInFrame(cdp, '[data-focus-key="manual-cancel:S3"]');
  await waitFor(
    cdp,
    "Cancel restores saved manual view",
    `Boolean(document.getElementById("app-frame").contentDocument.querySelector('article[data-source-id="S3"] .manual-badge'))`,
  );

  await clickInFrame(cdp, '[data-focus-key="manual-clear:S3"]');
  await waitFor(
    cdp,
    "Clear inline confirmation moves focus immediately to Keep",
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const keepBtn = doc.querySelector('[data-focus-key="manual-clear-keep:S3"]');
      return Boolean(keepBtn && doc.activeElement === keepBtn && doc.querySelector(".manual-confirm-row"));
    })()`,
  );
  await pressEscape(cdp);
  await waitFor(
    cdp,
    "Escape cancels Clear confirmation and focuses Clear",
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const clearBtn = doc.querySelector('[data-focus-key="manual-clear:S3"]');
      return Boolean(clearBtn && doc.activeElement === clearBtn && !doc.querySelector(".manual-confirm-row"));
    })()`,
  );

  await clickInFrame(cdp, '[data-focus-key="manual-clear:S3"]');
  await clickInFrame(cdp, '[data-focus-key="manual-clear-confirm:S3"]');
  await waitFor(
    cdp,
    "Confirm Clear calls clear=true and restores refusal note and collapsed Enter manually",
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const calls = window.__uiHost.getToolCalls();
      const cleared = calls.some((c) => c.name === "essay_ui_source_set_manual_citation" && c.args && c.args.clear === true);
      const details = doc.querySelector('article[data-source-id="S3"] details.manual-entry');
      return Boolean(cleared && details && !details.open && !doc.querySelector('article[data-source-id="S3"] .manual-badge'));
    })()`,
  );

  await evalValue(
    cdp,
    `(() => {
      const base = window.__uiHost.getBaseSourcesState();
      const longRef = "Author, A. (2024). " + "Long title segment ".repeat(90) + "https://example.org/" + "a".repeat(220) + " 10.1000/" + "b".repeat(100);
      base.sources = [
        Object.assign({}, base.sources[0], {
          source_id: "S1",
          citation_verdict: "ready",
          source_origin: "unverified",
          citation_diagnostics: [],
          formatted_reference: longRef.slice(0, 2000),
        }),
        Object.assign({}, base.sources[1], {
          source_id: "S2",
          citation_verdict: "needs_input",
          source_origin: "user_entered",
          missing_fields: ["year", "publisher"],
          citation_diagnostics: [
            { code: "MISSING_YEAR", severity: "warning", message: "Missing year.", location: "", source_id: "S2", suggestion: "" },
            { code: "D1", severity: "error", message: "Error diagnostic one.", location: "", source_id: "S2", suggestion: "Fix error one." },
            { code: "D2", severity: "warning", message: "Warning diagnostic two.", location: "", source_id: "S2", suggestion: "" },
            { code: "D3", severity: "warning", message: "Warning diagnostic three.", location: "", source_id: "S2", suggestion: "" },
            { code: "D4", severity: "info", message: "Info diagnostic four.", location: "", source_id: "S2", suggestion: "" },
          ],
        }),
        Object.assign({}, base.sources[2], {
          source_id: "S3",
          citation_verdict: "refused",
          source_origin: "user_entered",
          citation_diagnostics: [
            { code: "BAD_DATE", severity: "error", message: "Date could not be parsed.", location: "", source_id: "S3", suggestion: "Use a four-digit year." },
          ],
        }),
      ];
      base.counts.total = 3;
      window.__uiHost.setSourcesOverride(base);
    })()`,
  );
  await cdp.send("Emulation.setDeviceMetricsOverride", {
    width: 360,
    height: 780,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await refreshSourcesInFrame(cdp, "edge cases 360");
  await waitFor(
    cdp,
    "ready + unverified renders warning origin text and UNVERIFIED_METADATA fallback",
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const row = doc.querySelector('article[data-source-id="S1"]');
      const warn = row && row.querySelector(".cite-prov-warn");
      const note = row && row.querySelector(".attention-item");
      return Boolean(warn && warn.textContent.includes("Unverified details") && note && note.textContent.includes("We couldn't match these details"));
    })()`,
  );
  await assertNoHorizontalOverflow(cdp, "360px long 2000-char ref and URL/DOI");

  await ensureSourceExpanded(cdp, "S2");
  await waitFor(
    cdp,
    "needs_input caps at 3 lines and shows 2 more disclosure without duplicating MISSING_YEAR",
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const row = doc.querySelector('article[data-source-id="S2"]');
      const note = row && row.querySelector(".attention-item");
      const more = note && note.querySelector("details > summary");
      const txt = note ? note.textContent : "";
      return Boolean(
        txt.includes("Add year and publisher to finish this citation.") &&
        !txt.includes("Missing year.") &&
        more && more.textContent.trim() === "2 more"
      );
    })()`,
  );

  await ensureSourceExpanded(cdp, "S3");
  await waitFor(
    cdp,
    "refused non-UNSUPPORTED_SECTION renders error note without Enter manually",
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const row = doc.querySelector('article[data-source-id="S3"]');
      const errNote = row && row.querySelector(".attention-item-error");
      return Boolean(
        errNote && errNote.textContent.includes("Couldn't format") &&
        errNote.textContent.includes("Date could not be parsed.") &&
        errNote.textContent.includes("Use a four-digit year.") &&
        !row.querySelector("details.manual-entry")
      );
    })()`,
  );

  await evalValue(
    cdp,
    `(() => {
      const arch = window.__uiHost.getBaseArchivedState();
      const base = window.__uiHost.getBaseSourcesState();
      arch.sources = [
        Object.assign({}, base.sources[2], { source_id: "S3" }),
        Object.assign({}, base.sources[2], {
          source_id: "S4",
          title: "Saved Manual Test",
          citation_verdict: "manual_unverified",
          manual_citation: { in_text: "(Ng, 2022)", reference_text: "Ng, M. (2022). Saved." },
        }),
      ];
      arch.counts.total = 2;
      window.__uiHost.setArchivedSourcesOverride(arch);
    })()`,
  );
  await selectModuleInFrame(cdp, "ARC7020");
  await waitFor(
    cdp,
    "Read-only archived essay hides Enter manually and Edit/Clear",
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const s3 = doc.querySelector('article[data-source-id="S3"]');
      return Boolean(s3 && s3.textContent.includes("Open the current version to enter it.") && !s3.querySelector("details.manual-entry"));
    })()`,
  );
  await ensureSourceExpanded(cdp, "S4");
  await waitFor(
    cdp,
    "Read-only saved manual citation shows badge and Copy without Edit/Clear",
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const s4 = doc.querySelector('article[data-source-id="S4"]');
      return Boolean(
        s4 && s4.querySelector(".manual-badge") &&
        s4.querySelector(".source-copy-ref-btn") &&
        !s4.querySelector('[data-focus-key="manual-edit:S4"]') &&
        !s4.querySelector('[data-focus-key="manual-clear:S4"]')
      );
    })()`,
  );

  await evalValue(
    cdp,
    `(() => {
      window.__uiHost.resetRuntimeState();
      window.__uiHost.setManualOptions({ failureMode: null, delayMs: 250 });
    })()`,
  );
  await selectModuleInFrame(cdp, "URB7010");
  await waitFor(
    cdp,
    "Switched back to URB7010-1",
    `Boolean(document.getElementById("app-frame").contentDocument.querySelector('article[data-source-id="S3"]'))`,
  );
  await ensureSourceExpanded(cdp, "S3");
  await clickInFrame(cdp, 'article[data-source-id="S3"] details.manual-entry > summary');
  await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const inEl = doc.querySelector('textarea[data-manual-source-id="S3"][data-manual-field="in_text"]');
      const refEl = doc.querySelector('textarea[data-manual-source-id="S3"][data-manual-field="reference_text"]');
      inEl.value = "(Late, 2022)";
      inEl.dispatchEvent(new Event("input", { bubbles: true }));
      refEl.value = "Late, A. (2022). Ignored.";
      refEl.dispatchEvent(new Event("input", { bubbles: true }));
    })()`,
  );
  await clickInFrame(cdp, '[data-focus-key="manual-save:S3"]');
  await selectModuleInFrame(cdp, "ARC7020");
  await new Promise((resolve) => setTimeout(resolve, 400));
  await waitFor(
    cdp,
    "Late save response from URB7010-1 is ignored after switching to ARC7020-1",
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const strip = doc.getElementById("readonly-strip");
      const refreshBtn = doc.getElementById("refresh-btn");
      return Boolean(strip && !strip.hidden && !doc.querySelector(".manual-badge") && refreshBtn && !refreshBtn.disabled);
    })()`,
  );

  for (const [lang, expected] of [
    ["zh-HK", "手動輸入"],
    ["zh-CN", "手动输入"],
  ]) {
    await evalValue(
      cdp,
      `window.__uiHost.resetRuntimeState(); window.__uiHost.setLanguage(${JSON.stringify(lang)});`,
    );
    await selectModuleInFrame(cdp, "URB7010");
    await waitFor(
      cdp,
      `${lang}: switched to URB7010`,
      `(() => {
        const doc = document.getElementById("app-frame").contentDocument;
        const s3 = doc.querySelector('article[data-source-id="S3"]');
        return Boolean(s3 && doc.documentElement.lang === ${JSON.stringify(lang)});
      })()`,
    );
    await ensureSourceExpanded(cdp, "S3");
    await waitFor(
      cdp,
      `${lang}: localized Enter manually label rendered`,
      `(() => {
        const doc = document.getElementById("app-frame").contentDocument;
        const s3 = doc.querySelector('article[data-source-id="S3"]');
        return Boolean(s3 && s3.textContent.includes(${JSON.stringify(expected)}));
      })()`,
    );
  }
}

async function checkWritingSheetSkipFlow(cdp, label) {
  await clickInFrame(cdp, '[data-focus-key="ws-skip-btn"]');
  await waitFor(
    cdp,
    `${label}: #ws-skip-confirm opens`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const btn = doc.querySelector('[data-focus-key="ws-skip-btn"]');
      const strip = doc.getElementById("ws-skip-confirm");
      if (!btn || !strip) return false;
      const rect = strip.getBoundingClientRect();
      return btn.getAttribute("aria-expanded") === "true" && rect.width > 0 && rect.height > 0;
    })()`,
  );

  await pressEscape(cdp);
  await waitFor(
    cdp,
    `${label}: Escape closes #ws-skip-confirm`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const btn = doc.querySelector('[data-focus-key="ws-skip-btn"]');
      return Boolean(btn && btn.getAttribute("aria-expanded") === "false" && !doc.getElementById("ws-skip-confirm"));
    })()`,
  );

  await clickInFrame(cdp, '[data-focus-key="ws-skip-btn"]');
  await waitFor(
    cdp,
    `${label}: #ws-skip-confirm reopens`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      return Boolean(doc.getElementById("ws-skip-confirm"));
    })()`,
  );

  await clickInFrame(cdp, ".ws-action-bar .btn-primary");
  await waitFor(
    cdp,
    `${label}: empty-notes Save closes #ws-skip-confirm`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const btn = doc.querySelector('[data-focus-key="ws-skip-btn"]');
      const notice = doc.getElementById("notice-bar");
      return Boolean(
        btn &&
        btn.getAttribute("aria-expanded") === "false" &&
        !doc.getElementById("ws-skip-confirm") &&
        notice &&
        !notice.hidden
      );
    })()`,
  );
}

async function checkWritingSheetSaveFlow(cdp, label) {
  const guideCheck = await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const introEl = doc.querySelector(".ws-intro-hint");
      const sec1Block = doc.querySelector('.ws-point[data-section-id="sec-1"] .ws-guide-block');
      const sec1Label = sec1Block && sec1Block.querySelector(".ws-guide-label");
      const goalEl = sec1Block && sec1Block.querySelector(".ws-point-goal");
      const sec2Label = doc.querySelector('.ws-point[data-section-id="sec-2"] .ws-guide-block .ws-guide-label');
      const promptEl = doc.querySelector('.ws-point[data-section-id="sec-1"] label.ws-note-prompt');
      const ta = doc.querySelector('.ws-textarea[data-section-id="sec-1"]');
      if (!introEl || !sec1Block || !sec1Label || !goalEl || !sec2Label || !promptEl || !ta) {
        return {
          ok: false,
          reason: "missing guide/prompt DOM",
          hasIntro: Boolean(introEl),
          hasBlock: Boolean(sec1Block),
          hasLabel: Boolean(sec1Label),
          hasGoal: Boolean(goalEl),
          hasSec2Label: Boolean(sec2Label),
          hasPrompt: Boolean(promptEl),
          hasTa: Boolean(ta),
        };
      }
      const text = (goalEl.textContent || "").trim();
      const style = doc.defaultView.getComputedStyle(goalEl);
      return {
        ok:
          (introEl.textContent || "").includes("Rewrite it in your own words") &&
          (sec1Label.textContent || "").trim() === "Guide paragraph (following your plan)" &&
          (sec2Label.textContent || "").trim() === "Plan guide (from your approved plan)" &&
          Boolean(ta.id) &&
          promptEl.getAttribute("for") === ta.id &&
          text.length > 300 &&
          text.startsWith("Urban tree canopy expansion substantially lowers peak afternoon") &&
          text.endsWith("across lower-income metropolitan wards.") &&
          !text.endsWith("…") &&
          style.textOverflow !== "ellipsis" &&
          goalEl.scrollHeight <= goalEl.clientHeight + 2,
        len: text.length,
        tail: text.slice(-40),
        textOverflow: style.textOverflow,
        scrollHeight: goalEl.scrollHeight,
        clientHeight: goalEl.clientHeight,
        guideText: text,
      };
    })()`,
  );
  assert.equal(
    guideCheck.ok,
    true,
    `${label}: full Writing Sheet guide paragraph renders unclipped with plan labels and linked prompt (${JSON.stringify(guideCheck)})`,
  );

  await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const ta = doc.querySelector('.ws-textarea[data-section-id="sec-1"]');
      if (!ta) throw new Error("Missing Writing Sheet textarea for sec-1");
      ta.value = ${JSON.stringify(guideCheck.guideText)};
      ta.dispatchEvent(new Event("input", { bubbles: true }));
    })()`,
  );
  const hintVisible = await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const hint = doc.querySelector('.ws-point[data-section-id="sec-1"] .ws-similarity-hint');
      const saveBtn = doc.querySelector(".ws-action-bar .btn-primary");
      if (!hint || !saveBtn) return { ok: false, hasHint: Boolean(hint), hasSave: Boolean(saveBtn) };
      const rect = hint.getBoundingClientRect();
      return {
        ok: !hint.hidden && rect.height > 0 && !saveBtn.disabled,
        hidden: hint.hidden,
        height: rect.height,
        saveDisabled: saveBtn.disabled,
      };
    })()`,
  );
  assert.equal(
    hintVisible.ok,
    true,
    `${label}: pasting guide paragraph shows non-blocking .ws-similarity-hint while Save stays enabled (${JSON.stringify(hintVisible)})`,
  );

  const noteText = "In my view, adding trees cools busy retail lanes by afternoon, yet warm pavements still hold heat overnight so cities also need reflective surfaces and fair upkeep budgets.";
  await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const ta = doc.querySelector('.ws-textarea[data-section-id="sec-1"]');
      if (!ta) throw new Error("Missing Writing Sheet textarea for sec-1");
      ta.value = ${JSON.stringify(noteText)};
      ta.dispatchEvent(new Event("input", { bubbles: true }));
    })()`,
  );
  const hintHidden = await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const hint = doc.querySelector('.ws-point[data-section-id="sec-1"] .ws-similarity-hint');
      return { ok: Boolean(hint && hint.hidden), hidden: hint ? hint.hidden : null };
    })()`,
  );
  assert.equal(
    hintHidden.ok,
    true,
    `${label}: rephrasing in own words hides .ws-similarity-hint (${JSON.stringify(hintHidden)})`,
  );

  await clickInFrame(cdp, ".ws-action-bar .btn-primary");
  await waitFor(
    cdp,
    `${label}: essay_ui_writing_sheet save called with typed note`,
    `(() => {
      const calls = window.__uiHost.getToolCalls();
      return calls.some(
        (c) =>
          c.name === "essay_ui_writing_sheet" &&
          c.args &&
          c.args.action === "save" &&
          Array.isArray(c.args.notes) &&
          c.args.notes.some((n) => n.section_id === "sec-1" && String(n.text || "").includes("adding trees cools"))
      );
    })()`,
  );
  await assertNoHorizontalOverflow(cdp, `${label} (after Writing Sheet save)`);
}

async function checkDraftEditAndSectionSwitch(cdp, label) {
  await clickInFrame(cdp, ".draft-edit-btn");
  await waitFor(
    cdp,
    `${label}: Section editor opens with locked citation chips`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      return Boolean(doc.querySelector(".draft-editor-surface") && doc.querySelector(".draft-cite-chip"));
    })()`,
  );
  const editedSentence = "Shaded urban canopies cut afternoon street temperatures sharply ";
  await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const editor = doc.querySelector(".draft-editor-surface");
      const firstPara = editor && editor.querySelector(".draft-edit-para");
      if (!editor || !firstPara) throw new Error("Missing .draft-editor-surface");
      const firstFlag = firstPara.querySelector(".draft-edit-flagged") || firstPara;
      const textNode = Array.from(firstFlag.childNodes).find((n) => n.nodeType === 3);
      if (textNode) {
        textNode.textContent = ${JSON.stringify(editedSentence)};
      }
      editor.dispatchEvent(new Event("input", { bubbles: true }));
    })()`,
  );
  await clickInFrame(cdp, '[data-action="draft-save-section"]');
  await waitFor(
    cdp,
    `${label}: essay_ui_draft_save_section persisted and rendered`,
    `(() => {
      const calls = window.__uiHost.getToolCalls();
      const called = calls.some(
        (c) =>
          c.name === "essay_ui_draft_save_section" &&
          c.args &&
          String(c.args.markdown || "").includes("Shaded urban canopies") &&
          String(c.args.markdown || "").includes("[@S1, p. 12]")
      );
      const doc = document.getElementById("app-frame").contentDocument;
      const firstSent = doc.querySelector(".draft-sent-inline");
      return Boolean(called && !doc.querySelector(".draft-editor-surface") && firstSent && firstSent.textContent.includes("Shaded urban canopies"));
    })()`,
  );

  await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const sel = doc.getElementById("draft-section-select");
      if (!sel) throw new Error("Missing #draft-section-select");
      sel.value = "sec-2";
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    })()`,
  );
  await waitFor(
    cdp,
    `${label}: Draft switches to sec-2 via essay_ui_draft_state`,
    `(() => {
      const calls = window.__uiHost.getToolCalls();
      const called = calls.some(
        (c) => c.name === "essay_ui_draft_state" && c.args && c.args.section_id === "sec-2"
      );
      const doc = document.getElementById("app-frame").contentDocument;
      const body = doc.querySelector(".draft-para-block");
      return Boolean(called && body && body.textContent.includes("Dedicated rail and bus corridors"));
    })()`,
  );
  await assertNoHorizontalOverflow(cdp, `${label} (after Draft section switch)`);
}

async function checkArchivedTrashFlow(cdp, label) {
  await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const sel = doc.getElementById("project-select");
      if (!sel) throw new Error("Missing #project-select");
      sel.value = "ARC7020";
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    })()`,
  );
  await waitFor(
    cdp,
    `${label}: Archived project loads with read-only strip and Move to Trash button`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const btn = doc.querySelector(".btn-trash-archived");
      const strip = doc.getElementById("readonly-strip");
      return Boolean(
        btn &&
        btn.getBoundingClientRect().width > 0 &&
        strip &&
        !strip.hidden &&
        strip.getBoundingClientRect().width > 0 &&
        /read[- ]only/i.test(strip.textContent || "")
      );
    })()`,
  );
  await clickInFrame(cdp, "#tab-progress");
  await waitFor(
    cdp,
    `${label}: Archived Progress tab hides Live badge and active edge animation`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      return Boolean(
        doc.querySelector(".flow-stage") &&
        !doc.querySelector(".live-indicator") &&
        doc.querySelectorAll(".flow-edge-path-active").length === 0
      );
    })()`,
  );
  await assertNoHorizontalOverflow(cdp, `${label} [Archived view]`);

  await assertTabRendered(cdp, "tab-writing-sheet", ".ws-point", `${label} [Archived Writing Sheet]`);
  const wsReadOnly = await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const textareas = Array.from(doc.querySelectorAll(".ws-textarea"));
      return {
        hasActionBar: Boolean(doc.querySelector(".ws-action-bar")),
        hasIntroHint: Boolean(doc.querySelector(".ws-intro-hint")),
        hasNotePrompt: Boolean(doc.querySelector(".ws-note-prompt")),
        hasSimilarityHint: Boolean(doc.querySelector(".ws-similarity-hint")),
        hasGuideBlock: Boolean(doc.querySelector(".ws-guide-block")),
        textareaCount: textareas.length,
        allDisabled: textareas.every((el) => el.disabled),
      };
    })()`,
  );
  assert.equal(wsReadOnly.hasActionBar, false, `${label}: archived Writing Sheet must hide save/skip bar`);
  assert.equal(wsReadOnly.hasIntroHint, false, `${label}: archived Writing Sheet must hide .ws-intro-hint`);
  assert.equal(wsReadOnly.hasNotePrompt, false, `${label}: archived Writing Sheet must hide .ws-note-prompt`);
  assert.equal(wsReadOnly.hasSimilarityHint, false, `${label}: archived Writing Sheet must hide .ws-similarity-hint`);
  assert.equal(wsReadOnly.hasGuideBlock, true, `${label}: archived Writing Sheet keeps .ws-guide-block`);
  assert(wsReadOnly.textareaCount > 0 && wsReadOnly.allDisabled, `${label}: archived Writing Sheet textareas must be disabled`);

  await assertTabRendered(cdp, "tab-draft", ".draft-para-block", `${label} [Archived Draft]`);
  const draftReadOnly = await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const editBtn = doc.querySelector(".draft-edit-btn");
      return {
        editDisabled: Boolean(!editBtn || editBtn.disabled),
        hasEditorSurface: Boolean(doc.querySelector(".draft-editor-surface")),
      };
    })()`,
  );
  assert.equal(draftReadOnly.editDisabled, true, `${label}: archived Draft must disable Edit button`);
  assert.equal(draftReadOnly.hasEditorSurface, false, `${label}: archived Draft must not expose section editor`);

  await clickInFrame(cdp, ".btn-trash-archived");
  await waitFor(
    cdp,
    `${label}: #trash-confirm-strip opens`,
    `Boolean(document.getElementById("app-frame").contentDocument.getElementById("trash-confirm-strip"))`,
  );
  await assertNoHorizontalOverflow(cdp, `${label} [Trash confirm strip]`);

  await clickInFrame(cdp, ".btn-trash-confirm");
  await waitFor(
    cdp,
    `${label}: essay_ui_delete_archived called and UI transitions back to URB7010`,
    `(() => {
      const calls = window.__uiHost.getToolCalls();
      const called = calls.some(
        (c) =>
          c.name === "essay_ui_delete_archived" &&
          c.args &&
          c.args.essay_id === "ARC7020-1" &&
          /^[0-9a-f]{64}$/.test(String(c.args.expected_state_sha256 || ""))
      );
      const doc = document.getElementById("app-frame").contentDocument;
      const sel = doc.getElementById("project-select");
      return Boolean(called && sel && sel.value === "URB7010" && !doc.getElementById("trash-confirm-strip"));
    })()`,
  );
  await assertNoHorizontalOverflow(cdp, `${label} [Post-trash]`);
}

async function checkEmptyStateFlow(cdp, label) {
  await evalValue(cdp, "window.__uiHost.setEmptyMode(true)");
  await clickInFrame(cdp, "#refresh-btn");
  await waitFor(
    cdp,
    `${label}: Empty state renders cleanly`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const empty = doc.querySelector(".empty-state");
      const sel = doc.getElementById("project-select");
      return Boolean(empty && empty.getBoundingClientRect().height > 0 && sel && sel.disabled);
    })()`,
  );
  await assertNoHorizontalOverflow(cdp, `${label} [Empty state]`);

  await evalValue(cdp, "window.__uiHost.resetRuntimeState()");
  await clickInFrame(cdp, "#refresh-btn");
  await waitFor(
    cdp,
    `${label}: Active state restored after empty state check`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const sel = doc.getElementById("project-select");
      return Boolean(sel && !sel.disabled && sel.value === "URB7010");
    })()`,
  );
}

async function checkDraftInlineCitationAndDrawer(cdp, viewport, label) {
  await evalValue(
    cdp,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const cite = doc.querySelector(".draft-sent-inline .draft-cite-inline");
      if (cite) cite.scrollIntoView({ block: "center", inline: "nearest" });
    })()`,
  );
  await evalValue(cdp, "new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))");

  const hitInfo = await evalValue(
    cdp,
    `(() => {
      const frame = document.getElementById("app-frame");
      const doc = frame.contentDocument;
      const win = frame.contentWindow;
      const sent = doc.querySelector(".draft-sent-inline");
      const cite = doc.querySelector(".draft-sent-inline .draft-cite-inline");
      if (!sent || !cite) return null;
      const fr = frame.getBoundingClientRect();
      const clientRects = Array.from(cite.getClientRects()).filter(
        (r) => r.width > 0 && r.height > 0,
      );
      const cr = clientRects[0] ?? cite.getBoundingClientRect();
      const cx = cr.left + cr.width / 2;
      const cy = cr.top + cr.height / 2;
      const hit = doc.elementFromPoint(cx, cy);
      return {
        pointerEvents: win.getComputedStyle(cite).pointerEvents,
        hitIsEnclosingSentence: Boolean(hit && sent.contains(hit) && !cite.contains(hit)),
        clickX: fr.left + cx,
        clickY: fr.top + cy,
        width: cr.width,
        height: cr.height,
      };
    })()`,
  );
  assert(hitInfo && hitInfo.width > 0 && hitInfo.height > 0, `${label}: inline citation missing`);
  assert.equal(
    hitInfo.pointerEvents,
    "none",
    `${label}: inline citation span must have pointer-events: none`,
  );
  assert.equal(
    hitInfo.hitIsEnclosingSentence,
    true,
    `${label}: elementFromPoint on inline citation must hit enclosing sentence span`,
  );

  await clickPoint(cdp, hitInfo.clickX, hitInfo.clickY);
  await waitFor(
    cdp,
    `${label}: Draft annotation panel opens on inline citation click`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const panel = doc.querySelector(".draft-annotation-panel");
      if (!panel) return false;
      const rect = panel.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    })()`,
  );

  await clickInFrame(cdp, '[data-action="draft-open-ask"]');
  await waitFor(
    cdp,
    `${label}: Scoped Ask in chat drawer opens`,
    `(() => {
      const doc = document.getElementById("app-frame").contentDocument;
      const drawer = doc.querySelector(".draft-ask-drawer");
      if (!drawer) return false;
      const rect = drawer.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    })()`,
  );

  if (viewport.width <= 420) {
    const layout = await evalValue(
      cdp,
      `(() => {
        const doc = document.getElementById("app-frame").contentDocument;
        const win = document.getElementById("app-frame").contentWindow;
        const drawer = doc.querySelector(".draft-ask-drawer");
        const dr = drawer.getBoundingClientRect();
        const selectors = [".draft-scope-control", ".draft-ask-textarea", ".draft-ask-send-btn"];
        const controls = selectors.map((sel) => {
          const el = drawer.querySelector(sel);
          if (!el) return { sel, missing: true };
          const r = el.getBoundingClientRect();
          return {
            sel,
            missing: false,
            left: r.left,
            right: r.right,
            top: r.top,
            bottom: r.bottom,
            width: r.width,
            height: r.height,
          };
        });
        return {
          innerWidth: win.innerWidth,
          drawerLeft: dr.left,
          drawerRight: dr.right,
          drawerScrollWidth: drawer.scrollWidth,
          drawerClientWidth: drawer.clientWidth,
          controls,
        };
      })()`,
    );

    assert(
      layout.drawerLeft >= -2 && layout.drawerRight <= layout.innerWidth + 2,
      `${label}: .draft-ask-drawer clipped horizontally (${layout.drawerLeft}..${layout.drawerRight} vs ${layout.innerWidth})`,
    );
    assert(
      layout.drawerScrollWidth <= layout.drawerClientWidth + 2,
      `${label}: .draft-ask-drawer overflows horizontally (${layout.drawerScrollWidth} > ${layout.drawerClientWidth})`,
    );
    for (const ctrl of layout.controls) {
      assert(!ctrl.missing, `${label}: missing Ask control ${ctrl.sel}`);
      assert(ctrl.width > 0 && ctrl.height > 0, `${label}: empty Ask control ${ctrl.sel}`);
      assert(
        ctrl.left >= -2 && ctrl.right <= layout.innerWidth + 2,
        `${label}: Ask control ${ctrl.sel} clipped horizontally (${ctrl.left}..${ctrl.right} vs ${layout.innerWidth})`,
      );
    }
    for (let i = 0; i < layout.controls.length; i += 1) {
      for (let j = i + 1; j < layout.controls.length; j += 1) {
        const a = layout.controls[i];
        const b = layout.controls[j];
        const overlapX = Math.min(a.right, b.right) - Math.max(a.left, b.left);
        const overlapY = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        assert(
          !(overlapX > 1 && overlapY > 1),
          `${label}: Ask controls overlap (${a.sel} and ${b.sel})`,
        );
      }
    }
  }

  await assertNoHorizontalOverflow(cdp, `${label} (drawer open)`);
  await pressEscape(cdp);
  await waitFor(
    cdp,
    `${label}: Escape closes Draft Ask drawer`,
    `(() => !document.getElementById("app-frame").contentDocument.querySelector(".draft-ask-drawer"))()`,
  );
}

async function runMatrix(cdp, url) {
  const errors = [];
  cdp.on("Runtime.exceptionThrown", (params) => {
    const details = params.exceptionDetails ?? {};
    const msg = details.exception?.description ?? details.text ?? "uncaught exception";
    errors.push(`Runtime.exceptionThrown: ${msg}`);
  });
  cdp.on("Runtime.consoleAPICalled", (params) => {
    if (params.type === "error") {
      const text = (params.args ?? []).map((a) => a.value ?? a.description ?? "").join(" ");
      errors.push(`console.error: ${text}`);
    }
  });
  cdp.on("Log.entryAdded", (params) => {
    if (params.entry?.level === "error") {
      errors.push(`Log.error: ${params.entry.text ?? "unknown"}`);
    }
  });

  await cdp.send("Page.enable");
  await cdp.send("Runtime.enable");
  await cdp.send("Log.enable");
  await cdp.send("Emulation.setDeviceMetricsOverride", {
    width: VIEWPORTS[0].width,
    height: VIEWPORTS[0].height,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await cdp.send("Page.navigate", { url });

  await waitFor(
    cdp,
    "host handshake initialized and sources rendered",
    `(() => {
      if (!window.__uiHost || !window.__uiHost.isInitialized()) return false;
      const frame = document.getElementById("app-frame");
      const doc = frame && frame.contentDocument;
      return Boolean(doc && doc.querySelector(".flow-stage"));
    })()`,
  );

  let checksPassed = 0;
  for (const viewport of VIEWPORTS) {
    await cdp.send("Emulation.setDeviceMetricsOverride", {
      width: viewport.width,
      height: viewport.height,
      deviceScaleFactor: 1,
      mobile: false,
    });
    for (const theme of THEMES) {
      const label = `${viewport.name}(${viewport.width}x${viewport.height})/${theme}`;
      await evalValue(cdp, `window.__uiHost.setTheme(${JSON.stringify(theme)})`);
      await waitFor(
        cdp,
        `${label}: data-theme applied`,
        `document.getElementById("app-frame").contentDocument.documentElement.getAttribute("data-theme") === ${JSON.stringify(theme)}`,
      );

      await assertTabRendered(cdp, "tab-progress", ".flow-stage", `${label} [Progress & Review]`);
      await checkProgressViewsFlow(cdp, viewport, `${label} [Progress & Review]`);
      await clickInFrame(cdp, "#version-picker-btn");
      await waitFor(
        cdp,
        `${label}: #version-popover opens`,
        `(() => {
          const doc = document.getElementById("app-frame").contentDocument;
          const pop = doc.getElementById("version-popover");
          return Boolean(pop && !pop.hidden && pop.getBoundingClientRect().width > 0);
        })()`,
      );
      await assertNoHorizontalOverflow(cdp, `${label} [Version popover]`);
      await pressEscape(cdp);
      await waitFor(
        cdp,
        `${label}: Escape closes #version-popover`,
        `Boolean(document.getElementById("app-frame").contentDocument.getElementById("version-popover").hidden)`,
      );

      await assertTabRendered(cdp, "tab-sources", ".verify-trigger-btn", `${label} [Citations & Sources]`);
      await checkSourcesPopover(cdp, `${label} [Citations & Sources]`);

      await assertTabRendered(cdp, "tab-writing-sheet", ".ws-point", `${label} [Writing Sheet]`);
      await checkWritingSheetSkipFlow(cdp, `${label} [Writing Sheet]`);
      await checkWritingSheetSaveFlow(cdp, `${label} [Writing Sheet]`);

      await assertTabRendered(cdp, "tab-draft", ".draft-para-block", `${label} [Draft]`);
      await checkDraftInlineCitationAndDrawer(cdp, viewport, `${label} [Draft]`);
      await checkDraftEditAndSectionSwitch(cdp, `${label} [Draft]`);

      await checkArchivedTrashFlow(cdp, `${label} [Archived Trash]`);
      await checkEmptyStateFlow(cdp, `${label} [Empty State]`);

      const cspViolations = await evalValue(cdp, "window.__uiHost.getCspViolations()");
      assert.deepEqual(cspViolations, [], `${label}: CSP violations detected`);
      checksPassed += 1;
    }
  }

  await checkManualAndEdgeCitationFlows(cdp);
  assert.deepEqual(errors, [], `Browser runtime/console errors detected: ${errors.join(" | ")}`);
  return checksPassed;
}

async function terminateProcess(proc) {
  if (!proc || proc.exitCode !== null || proc.signalCode !== null) {
    return;
  }
  const exited = new Promise((resolve) => proc.once("exit", resolve));
  proc.kill("SIGTERM");
  const timedOut = await Promise.race([
    exited.then(() => false),
    new Promise((resolve) => setTimeout(() => resolve(true), 3000)),
  ]);
  if (timedOut && proc.exitCode === null && proc.signalCode === null) {
    proc.kill("SIGKILL");
    await exited;
  }
}

async function removeTempDir(dir) {
  const retryable = new Set(["ENOTEMPTY", "EBUSY", "EPERM"]);
  for (let attempt = 0; attempt < 5; attempt += 1) {
    try {
      fs.rmSync(dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
      return;
    } catch (err) {
      const code = err && typeof err === "object" ? err.code : undefined;
      if (!retryable.has(code)) {
        throw err;
      }
      if (attempt === 4) {
        console.warn(`WARN: Could not fully remove temp browser profile ${dir}: ${err.message}`);
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
  }
}

async function main() {
  if (process.argv.includes("--dump-fixtures")) {
    process.stdout.write(`${JSON.stringify(makeFixtures())}\n`);
    return;
  }

  const browserBin = findBrowserBinary();
  if (!browserBin) {
    const message = "No Chrome/Chromium binary found (set UI_BROWSER_BIN or install Chrome/Chromium).";
    if (REQUIRE_BROWSER) {
      console.error(`FAIL: ${message}`);
      process.exitCode = 1;
    } else {
      console.log(`SKIP: ${message}`);
    }
    return;
  }

  const sourcesHtml = fs.readFileSync(SOURCES_HTML_PATH, "utf8");
  const hostHtml = buildHostHtml(makeFixtures());
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "ew-ui-browser-"));

  let server = null;
  let proc = null;
  let cdp = null;
  let hardTimer = null;

  try {
    const timeoutPromise = new Promise((_, reject) => {
      hardTimer = setTimeout(() => {
        reject(new Error(`Hard timeout exceeded (${HARD_TIMEOUT_MS}ms)`));
      }, HARD_TIMEOUT_MS);
      hardTimer.unref?.();
    });

    const runPromise = (async () => {
      const started = await startServer(sourcesHtml, hostHtml);
      server = started.server;

      const args = [
        "--headless=new",
        "--disable-gpu",
        "--disable-dev-shm-usage",
        "--remote-debugging-port=0",
        `--user-data-dir=${userDataDir}`,
        "--disable-background-networking",
        "--no-first-run",
        "--no-default-browser-check",
        "about:blank",
      ];
      if (
        (process.platform === "linux" && process.env.CI === "true") ||
        process.env.ESSAY_WRITER_UI_BROWSER_NO_SANDBOX === "1"
      ) {
        args.push("--no-sandbox");
      }

      proc = spawn(browserBin, args, { stdio: ["ignore", "ignore", "pipe"] });
      const exitState = { exited: false, code: null, signal: null, stderr: "", wsPort: null };
      proc.stderr.setEncoding("utf8");
      proc.stderr.on("data", (chunk) => {
        if (exitState.stderr.length < 4096) {
          exitState.stderr += chunk;
        }
        const match = chunk.match(/DevTools listening on ws:\/\/(?:127\.0\.0\.1|localhost|\[::1\]):(\d+)\//);
        if (match) {
          exitState.wsPort = Number(match[1]);
        }
      });
      proc.once("exit", (code, signal) => {
        exitState.exited = true;
        exitState.code = code;
        exitState.signal = signal;
      });

      const port = await waitForDevToolsPort(userDataDir, proc, exitState);
      const targetsResp = await fetch(`http://127.0.0.1:${port}/json/list`);
      assert(targetsResp.ok, `CDP /json/list failed with status ${targetsResp.status}`);
      const targets = await targetsResp.json();
      const pageTarget = targets.find((t) => t.type === "page" && typeof t.webSocketDebuggerUrl === "string");
      assert(pageTarget, "No page target exposed by CDP /json/list");

      cdp = new CdpClient(pageTarget.webSocketDebuggerUrl);
      await cdp.open();

      const matrixCount = await runMatrix(cdp, started.url);
      if (exitState.exited) {
        throw new Error(`Browser exited during checks (code=${exitState.code}, signal=${exitState.signal})`);
      }
      console.log(`PASS: Companion UI real-browser checks passed (${matrixCount} viewport/theme combinations).`);
    })();

    await Promise.race([runPromise, timeoutPromise]);
  } finally {
    if (hardTimer) {
      clearTimeout(hardTimer);
    }
    if (cdp) {
      await Promise.race([
        cdp.send("Browser.close").catch(() => {}),
        new Promise((resolve) => setTimeout(resolve, 1500)),
      ]);
      cdp.close();
    }
    if (server) {
      server.closeAllConnections?.();
      await new Promise((resolve) => server.close(resolve));
    }
    await terminateProcess(proc);
    await removeTempDir(userDataDir);
  }
}

main().catch((err) => {
  console.error(`FAIL: ${err instanceof Error ? err.message : String(err)}`);
  process.exitCode = 1;
});

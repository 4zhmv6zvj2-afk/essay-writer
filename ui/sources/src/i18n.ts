export type UiLang = "en" | "zh-HK" | "zh-CN";

export function normalizeUiLang(raw: unknown): UiLang {
  if (typeof raw !== "string") {
    return "en";
  }
  const cleaned = raw
    .replace(/[\u0000-\u001f\u007f-\u009f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/g, "")
    .trim()
    .toLowerCase()
    .replace(/_/g, "-");
  if (!cleaned) {
    return "en";
  }
  if (
    cleaned === "zh-hk" ||
    cleaned === "yue" ||
    cleaned.startsWith("yue-") ||
    cleaned === "zh-hant" ||
    cleaned === "zh-hant-hk" ||
    cleaned === "zh-tw" ||
    cleaned === "zh-mo" ||
    cleaned === "zh-hant-tw" ||
    cleaned === "zh-hant-mo"
  ) {
    return "zh-HK";
  }
  if (
    cleaned === "zh-cn" ||
    cleaned === "zh-hans" ||
    cleaned === "zh-hans-cn" ||
    cleaned === "zh-sg" ||
    cleaned === "zh-hans-sg"
  ) {
    return "zh-CN";
  }
  return "en";
}

function hasKey(obj: Record<string, unknown>, key: string): boolean {
  return Object.prototype.hasOwnProperty.call(obj, key);
}

type LangTuple = readonly [en: string, hk: string, cn: string];

function pick(lang: UiLang, tuple: LangTuple): string {
  if (lang === "zh-HK") {
    return tuple[1];
  }
  if (lang === "zh-CN") {
    return tuple[2];
  }
  return tuple[0];
}

const UI_STRINGS: Record<string, LangTuple> = {
  "app.title": ["Essay Writer", "Essay Writer", "Essay Writer"],
  "toolbar.moduleLabel": ["Essay module", "論文科目", "论文科目"],
  "toolbar.versionLabel": ["Essay version", "論文版本", "论文版本"],
  "toolbar.groupCurrent": ["Current", "目前使用", "当前使用"],
  "toolbar.groupArchived": ["Archived", "已封存", "已归档"],
  "toolbar.refresh": ["Refresh", "重新整理", "刷新"],
  "toolbar.tabsLabel": ["Essay companion views", "論文輔助檢視", "论文辅助视图"],
  "toolbar.tabProgress": ["Progress & review", "進度與審閱", "进度与审阅"],
  "toolbar.tabProgressShort": ["Progress", "進度", "进度"],
  "toolbar.tabSources": ["Citations & sources", "引用與文獻", "引用与文献"],
  "toolbar.tabSourcesShort": ["Sources", "文獻", "文献"],
  "toolbar.tabWritingSheet": ["Writing sheet", "寫作表", "写作表"],
  "toolbar.tabWritingSheetShort": ["Sheet", "寫作表", "写作表"],
  "toolbar.tabDraft": ["Draft", "草稿", "草稿"],
  "toolbar.tabDraftShort": ["Draft", "草稿", "草稿"],

  "version.current": ["Current", "目前版本", "当前版本"],
  "version.submitted": ["Submitted", "已提交", "已提交"],
  "version.saved": ["Saved version", "已儲存版本", "已保存版本"],
  "version.continueFrom": ["Continue from {v}", "從 {v} 繼續", "从 {v} 继续"],
  "version.startFresh": ["Start fresh", "重新開始", "重新开始"],
  "version.startNew": ["Start new version…", "建立新版本…", "新建版本…"],
  "version.compare": ["Compare versions", "比較版本", "比较版本"],
  "version.compareAction": ["Compare versions…", "比較版本…", "比较版本…"],
  "version.compareRun": ["Compare", "開始比較", "开始比较"],
  "version.compareFrom": ["From version", "來源版本", "来源版本"],
  "version.compareTo": ["To version", "目標版本", "目标版本"],

  "project.archiveInstead": ["Archive instead", "改為封存", "改为归档"],
  "project.deletePermanently": ["Delete permanently", "永久刪除", "永久删除"],
  "backup.restore": ["Restore…", "還原…", "恢复…"],
  "backup.backupFirst": ["Back up the current state first", "先備份目前狀態", "先备份当前状态"],
  "shared.save": ["Save", "儲存", "保存"],
  "chat.sent": ["Sent to chat", "已傳送到對話", "已发送到对话"],
  "draft.flagged": ["Flagged", "已標記", "已标记"],
  "stepper.decisionModel": ["Decision model", "決策模型", "决策模型"],
  "stepper.sentBackToWriter": ["sent back to Writer", "已退回撰寫", "已退回撰写"],
  "stepper.more": ["More", "展開", "展开"],
  "stepper.less": ["Less", "收起", "收起"],
  "stepper.needsAttention": ["Needs your attention", "需要你留意", "需要你留意"],
  "stepper.reviewerSummary": ["Reviewer summary", "審閱摘要", "审阅摘要"],
  "stepper.suggestedPrefix": ["Suggested: ", "建議：", "建议："],
  "stepper.showInDraft": ["Show in draft →", "在草稿中顯示 →", "在草稿中显示 →"],
  "stepper.askInChat": ["Ask in chat", "在對話中詢問", "在对话中询问"],
  "stepper.compileInChat": ["Compile in chat", "在對話中匯出", "在对话中导出"],
  "stepper.ready": ["Ready", "已就緒", "已就绪"],
  "stepper.notReadyGeneric": ["Not ready yet", "尚未就緒", "尚未就绪"],
  "progress.viewFlow": ["Flow graph", "流程圖", "流程图"],
  "progress.viewTimeline": ["Timeline", "時間軸", "时间轴"],
  "progress.viewSwitcherAria": ["Progress view", "進度檢視方式", "进度视图"],
  "progress.live": ["Live", "即時", "实时"],
  "progress.todayLabel": ["Today", "今天", "今天"],
  "progress.timelineAria": ["Chronological essay milestones", "論文進度時間軸", "论文进度时间轴"],
  "progress.revisionLoopAria": ["Revision loop back to Writer", "退回撰寫修訂循環", "退回撰写修订循环"],
  "toolbar.filterLabel": ["Filter sources by status", "按狀態篩選文獻", "按状态筛选文献"],
  "toolbar.noEssays": ["No essays found yet.", "尚未找到論文項目。", "尚未找到论文项目。"],
  "toolbar.loadingEssays": ["Loading essays…", "正在載入論文…", "正在加载论文…"],

  "filter.all": ["All", "全部", "全部"],
  "filter.cited": ["Cited", "已引用", "已引用"],
  "filter.citedAria": ["Cited in draft", "草稿已引用", "草稿已引用"],
  "filter.planned": ["Planned", "計劃中", "计划中"],
  "filter.unused": ["Unused", "未使用", "未使用"],

  "badge.readOnly": ["Read-only", "唯讀", "只读"],
  "badge.reviewOutdated": ["Review outdated", "審閱已過時", "审阅已过期"],
  "badge.retracted": ["Retracted", "已撤稿", "已撤稿"],
  "badge.pdfMissing": ["PDF missing", "缺少 PDF", "缺少 PDF"],
  "badge.noAi": ["No AI", "非 AI", "非 AI"],
  "badge.localBackupUsed": ["Local backup used", "已使用本地備援", "已使用本地备用"],
  "badge.outdatedReview": ["Outdated review", "審閱已過時", "审阅已过期"],
  "badge.needsFixing": ["Needs fixing", "需要修改", "需要修改"],
  "badge.needsRevision": ["Needs revision", "需要修訂", "需要修订"],
  "badge.advisory": ["Advisory", "建議參考", "参考建议"],
  "badge.suggestion": ["Suggestion", "建議", "建议"],
  "badge.supported": ["Supported", "有依據支持", "有依据支持"],
  "badge.noIssuesFound": ["No issues found", "未發現問題", "未发现问题"],
  "badge.checkClaim": ["Check claim", "檢查論點", "检查论点"],
  "badge.notReviewedYet": ["Not reviewed yet", "尚未審閱", "尚未审阅"],
  "badge.visual": ["Visual", "圖表", "图表"],

  "card.openPdf": ["Open PDF", "開啟 PDF", "打开 PDF"],
  "card.askSource": ["Ask about this source", "詢問此文獻", "询问此文献"],
  "card.attached": ["Attached", "已附加", "已附加"],
  "card.whatPaperSays": ["What this paper says", "論文重點", "论文要点"],
  "card.usedInEssay": ["Used in your essay", "用於你的論文", "用于你的论文"],
  "card.planned": ["Planned", "計劃使用", "计划使用"],
  "card.sectionFallback": ["Section", "章節", "章节"],
  "card.yourDraft": ["Your draft:", "你的草稿：", "你的草稿："],
  "card.inYourDraft": ["In your draft:", "你的草稿：", "你的草稿："],
  "card.plannedClaim": ["Planned claim:", "計劃論點：", "计划论点："],
  "card.paperSays": ["Paper says:", "論文原文：", "论文原文："],
  "card.suggestedEdit": ["Suggested edit:", "建議修改：", "建议修改："],
  "card.reference": ["Reference", "參考文獻", "参考文献"],
  "cite.prov.rule": ["{style}, rule {rule}", "{style}，規則 {rule}", "{style}，规则 {rule}"],
  "cite.prov.line": ["{rule}, {origin}", "{rule}，{origin}", "{rule}，{origin}"],
  "cite.origin.crossref": ["from Crossref", "資料來自 Crossref", "资料来自 Crossref"],
  "cite.origin.openalex": ["from OpenAlex", "資料來自 OpenAlex", "资料来自 OpenAlex"],
  "cite.origin.pdf": ["from the PDF", "資料來自 PDF", "资料来自 PDF"],
  "cite.origin.userEntered": ["details typed by you", "資料由你輸入", "资料由你输入"],
  "cite.origin.unverified": ["Unverified details", "資料未核實", "资料未核实"],
  "cite.origin.manual": [
    "Entered by you, not checked",
    "由你輸入，未經檢查",
    "由你输入，未经检查",
  ],
  "cite.needsInput.title": ["Needs input", "需要補充", "需要补充"],
  "cite.needsInput.missing": [
    "Add {fields} to finish this citation.",
    "補上{fields}即可完成這項引用。",
    "补上{fields}即可完成这条引用。",
  ],
  "cite.refused.unsupportedTitle": [
    "Not supported in {style}",
    "{style} 未支援此類來源",
    "{style} 暂不支持此类来源",
  ],
  "cite.refused.unsupportedFallback": [
    "Camp Cite has no checked rule for this source type yet.",
    "Camp Cite 暫時未有此類來源的已核實規則。",
    "Camp Cite 暂时没有此类来源的已核实规则。",
  ],
  "cite.refused.otherTitle": ["Couldn't format", "未能格式化", "无法格式化"],
  "cite.refused.otherFallback": [
    "Something in the details stopped this citation. Check them and try again.",
    "來源資料有問題，請檢查後再試。",
    "来源资料有问题，请检查后再试。",
  ],
  "cite.unverified.fallback": [
    "We couldn't match these details to a published record. Check them against the source.",
    "未能將這些資料對應到已發表紀錄，請對照原文檢查。",
    "未能将这些资料对应到已发表记录，请对照原文检查。",
  ],
  "cite.moreIssues": ["{count} more", "另外 {count} 項", "另外 {count} 项"],
  "manual.open": ["Enter manually", "手動輸入", "手动输入"],
  "manual.hint": [
    "Write it the way your style guide shows. Camp Cite won't check it.",
    "請按你的引用格式指南填寫，Camp Cite 不會檢查。",
    "请按你的引用格式指南填写，Camp Cite 不会检查。",
  ],
  "manual.inText": ["In-text citation", "文內引用", "文内引用"],
  "manual.reference": ["Reference list entry", "參考文獻條目", "参考文献条目"],
  "manual.count": ["{n} / {max}", "{n} / {max}", "{n} / {max}"],
  "manual.tooLong": [
    "Keep it under {max} characters.",
    "請保持在 {max} 字以內。",
    "请控制在 {max} 字以内。",
  ],
  "manual.empty": ["Fill in both fields.", "請填寫兩個欄位。", "请填写两个字段。"],
  "manual.badge": ["Manual / unverified", "手動（未核實）", "手动（未核实）"],
  "manual.inTextRow": ["In text", "文內", "文内"],
  "manual.cancel": ["Cancel", "取消", "取消"],
  "manual.edit": ["Edit", "編輯", "编辑"],
  "manual.clear": ["Clear", "清除", "清除"],
  "manual.keep": ["Keep", "保留", "保留"],
  "manual.clearConfirm": [
    "Clear this manual citation?",
    "要清除這項手動引用嗎？",
    "要清除这条手动引用吗？",
  ],
  "manual.saved": ["Saved", "已儲存", "已保存"],
  "manual.saveFailed": [
    "Couldn't save. Try again.",
    "未能儲存，請再試。",
    "未能保存，请重试。",
  ],
  "manual.readOnly": [
    "Open the current version to enter it.",
    "請開啟目前版本再輸入。",
    "请打开当前版本再输入。",
  ],
  "card.copy": ["Copy", "複製", "复制"],
  "card.copyList": ["Copy list", "複製清單", "复制列表"],
  "card.copied": ["Copied", "已複製", "已复制"],
  "card.copyFailed": ["Copy failed", "複製失敗", "复制失败"],
  "card.verifiedPages": ["Verified pages", "已核對頁碼", "已核对页码"],
  "card.verified": ["Verified", "已核實", "已核实"],
  "card.proofTitle": ["Verification proof", "核實依據", "核实依据"],
  "card.proofNotFound": ["Not found in PDF", "在 PDF 中找不到", "在 PDF 中未找到"],
  "card.proofClosest": ["Closest passage", "最接近的段落", "最接近的段落"],
  "card.proofMatch": ["Match", "比對結果", "比对结果"],
  "card.proofExactText": ["Exact text", "原文相符", "原文相符"],
  "card.proofMethod": ["Method", "核實方式", "核实方式"],
  "card.proofTextLayer": ["PDF text layer", "PDF 文字層", "PDF 文本层"],
  "card.proofClose": ["Close proof", "關閉核實視窗", "关闭核实弹窗"],

  "notice.pdfOpenError": ["Could not open this PDF here.", "無法在此開啟這份 PDF。", "无法在此打开这份 PDF。"],
  "notice.pdfOpenUnsupported": [
    "Opening PDFs directly isn’t supported in this view.",
    "此檢視不支援直接開啟 PDF。",
    "此视图不支持直接打开 PDF。",
  ],
  "notice.wordOpenError": ["Could not open this Word file here.", "無法在此開啟這份 Word 檔。", "无法在此打开这份 Word 文件。"],
  "notice.wordOpenUnsupported": [
    "Opening Word files directly isn’t supported in this view.",
    "此檢視不支援直接開啟 Word 檔。",
    "此视图不支持直接打开 Word 文件。",
  ],
  "notice.attachError": ["Could not attach this source to chat.", "無法將此文獻附加至對話。", "无法将此文献附加至对话。"],
  "notice.loadErrorRetry": [
    "Could not load your sources right now. Try refreshing.",
    "目前無法載入文獻資料，請重新整理再試。",
    "目前无法加载文献资料，请刷新后重试。",
  ],
  "notice.loadError": [
    "Could not load your sources. Try refreshing.",
    "無法載入文獻資料，請重新整理再試。",
    "无法加载文献资料，请刷新后重试。",
  ],

  "empty.loadingProgress": ["Loading progress…", "正在載入進度…", "正在加载进度…"],
  "empty.loadingSources": ["Loading sources…", "正在載入文獻…", "正在加载文献…"],
  "empty.waitingProgress": ["Waiting for your essay progress…", "正在等待論文進度…", "正在等待论文进度…"],
  "empty.waitingSources": ["Waiting for your essay sources…", "正在等待論文文獻…", "正在等待论文文献…"],
  "empty.noSources": [
    "No verified sources have been saved for this essay yet.",
    "此論文尚未儲存已核對的文獻。",
    "此论文尚未保存已核对的文献。",
  ],
  "empty.noFilterMatch": [
    "No sources match this filter.",
    "沒有符合此篩選條件的文獻。",
    "没有符合此筛选条件的文献。",
  ],
  "empty.noCitedSources": [
    "No cited sources yet. Citations appear here as sections are drafted.",
    "尚未有已引用文獻。撰寫章節後，引用紀錄會顯示在這裡。",
    "尚未有已引用文献。撰写章节后，引用记录会显示在这里。",
  ],
  "empty.noPlannedSources": [
    "No planned-only sources right now.",
    "目前沒有僅在計劃中的文獻。",
    "目前没有仅在计划中的文献。",
  ],
  "empty.noUnusedSources": [
    "No unused sources. Everything you collected is in the plan.",
    "沒有未使用的文獻。你收集的文獻都已納入大綱。",
    "没有未使用的文献。你收集的文献都已纳入大纲。",
  ],
  "empty.noProgress": [
    "No progress updates have been saved for this essay yet.",
    "此論文尚未儲存進度更新。",
    "此论文尚未保存进度更新。",
  ],
  "empty.noStepUpdates": [
    "No updates saved for this step yet.",
    "此步驟尚未儲存更新。",
    "此步骤尚未保存更新。",
  ],
  "empty.noWordYet": [
    "Your finished Word file will appear here once approved and exported.",
    "最終確認並匯出後，完成的 Word 檔會顯示在這裡。",
    "最终批准并导出后，完成的 Word 文件会显示在这里。",
  ],
  "empty.noRevisionRounds": [
    "No revision rounds have been sent back yet.",
    "尚未有退回修改的審閱輪次。",
    "尚未有退回修改的审阅轮次。",
  ],
  "empty.noReviewerCheckYet": [
    "The Independent Reviewer has not checked a draft yet.",
    "獨立審閱尚未檢查任何草稿。",
    "独立审阅尚未检查任何草稿。",
  ],

  "proof.revNoIssues": [
    "Reviewer (AI): no issues on your latest draft",
    "獨立審閱（AI）：最新草稿未發現問題",
    "独立审阅（AI）：最新草稿未发现问题",
  ],
  "proof.revDraftChanged": [
    "Reviewer (AI): draft changed since last review",
    "獨立審閱（AI）：草稿於上次審閱後已更改",
    "独立审阅（AI）：草稿在上次审阅后已更改",
  ],
  "proof.revNotReviewed": [
    "Reviewer (AI): not reviewed yet",
    "獨立審閱（AI）：尚未審閱",
    "独立审阅（AI）：尚未审阅",
  ],
  "proof.tailSecondCheck": [
    ", with Decision Model",
    "，並經決策模型覆核",
    "，并经决策模型复核",
  ],
  "proof.tipOutdated": [
    "Draft changed since the last Reviewer (AI) review. Hover or select for details.",
    "草稿於上次獨立審閱（AI）後已更改。停駐或點選以檢視詳情。",
    "草稿在上次独立审阅（AI）后已更改。悬停或点选以查看详情。",
  ],
  "proof.tipUnreviewed": [
    "Reviewer (AI): not reviewed yet. Hover or select for details.",
    "獨立審閱（AI）：尚未審閱。停駐或點選以檢視詳情。",
    "独立审阅（AI）：尚未审阅。悬停或点选以查看详情。",
  ],

  "flow.ariaLabel": [
    "Essay progress and independent review flow",
    "論文進度與獨立審閱流程",
    "论文进度与独立审阅流程",
  ],
  "flow.node.you": ["You", "你", "你"],
  "flow.node.writer": ["Writer", "撰寫", "撰写"],
  "flow.node.fact_check": ["Fact check", "資料查核", "资料核查"],
  "flow.node.reviewer": ["Reviewer", "審閱", "审阅"],
  "flow.node.final": ["Final Word", "匯出 Word 檔", "导出 Word 文件"],
  "flow.desc.you": ["Your notes & approvals", "你的筆記與確認", "你的笔记与批准"],
  "flow.desc.writer": ["Researches & drafts your essay", "檢索資料並撰寫論文草稿", "检索资料并撰写论文草稿"],
  "flow.desc.fact_check_no_ai": [
    "Checks quotes, page numbers & references against your PDFs (no AI)",
    "對照 PDF 核對引文、頁碼與參考文獻（非 AI）",
    "对照 PDF 核对引文、页码与参考文献（非 AI）",
  ],
  "flow.desc.fact_check_ai": [
    "PDF checks plus Decision Model",
    "PDF 查核加上決策模型覆核",
    "PDF 核查加上决策模型复核",
  ],
  "flow.desc.reviewer": [
    "Separate checker who reads your draft and sends back feedback, but cannot edit your essay",
    "獨立檢查者會閱讀你的草稿並提出回饋，但不能直接修改論文",
    "独立检查者会阅读你的草稿并提出反馈，但不能直接修改论文",
  ],

  "score.pdfAndCitations": ["PDF & citations", "PDF 與引用", "PDF 与引用"],
  "score.sourceRanking": ["Source ranking", "文獻排序", "文献排序"],
  "score.papersRankedFallback": ["Papers ranked", "已排序文獻", "已排序文献"],

  "detail.openWordFile": ["Open Word file", "開啟 Word 檔", "打开 Word 文件"],
  "detail.reviewRounds": ["Review rounds", "審閱輪次", "审阅轮次"],
  "detail.steps": ["Steps", "步驟", "步骤"],
  "detail.updatedSections": ["Updated sections:", "已更新章節：", "已更新章节："],

  "ws.loading": ["Loading writing sheet…", "正在載入寫作表…", "正在加载写作表…"],
  "ws.waiting": ["Waiting for your writing sheet…", "正在等待寫作表…", "正在等待写作表…"],
  "ws.beforePlan": [
    "Approve your essay plan first to unlock your guided writing sheet.",
    "先確認論文大綱，即可解鎖引導式寫作表。",
    "先批准论文大纲，即可解锁引导式写作表。",
  ],
  "ws.noPoints": [
    "No writing sheet notes are ready yet.",
    "目前尚未有可用的寫作表筆記。",
    "目前尚未有可用的写作表笔记。",
  ],
  "ws.statusSaved": ["Saved", "已儲存", "已保存"],
  "ws.statusSavedJustNow": ["Saved just now", "剛剛已儲存", "刚刚已保存"],
  "ws.statusSaving": ["Saving…", "正在儲存…", "正在保存…"],
  "ws.statusSkipped": ["Skipped", "已略過", "已跳过"],
  "ws.statusCouldntSave": ["Couldn’t save", "無法儲存", "无法保存"],
  "ws.retry": ["Retry", "重試", "重试"],
  "ws.statusReadOnly": ["Read-only", "唯讀", "只读"],
  "ws.sourcesPrefix": ["Sources:", "文獻：", "文献："],
  "ws.introHint": [
    "Each section below includes a short guide paragraph following your approved plan. Rewrite it in your own words — no need to read all the papers first, or skip to draft directly.",
    "以下每個部分均附有一段按已確認大綱擬定的參考段落。請用自己的話改寫——無需先讀完所有論文，亦可略過並直接開始撰寫。",
    "以下每个部分均附有一段按已批准大纲拟定的参考段落。请用自己的话改写——无需先读完所有论文，也可跳过并直接开始撰写。",
  ],
  "ws.guideLabel": [
    "Guide paragraph (following your plan)",
    "參考段落（按大綱擬定）",
    "参考段落（按大纲拟定）",
  ],
  "ws.guideFallbackLabel": [
    "Plan guide (from your approved plan)",
    "大綱參考（根據已確認大綱）",
    "大纲参考（根据已批准大纲）",
  ],
  "ws.notePrompt": [
    "Rewrite in your own words (rough wording is fine — citations are formatted for you)",
    "用自己的話改寫（表達自然即可，引用格式會自動整理）",
    "用自己的话改写（表达自然即可，引用格式会自动整理）",
  ],
  "ws.similarityHint": [
    "Very close to the guide paragraph — try rephrasing in your own words so it sounds naturally like you.",
    "與參考段落非常相似——試著換成自己的表達方式，讓文章更貼近你的自然語氣。",
    "与参考段落非常相似——试着换成自己的表达方式，让文章更贴近你的自然语气。",
  ],
  "ws.wordMenu": ["Word", "Word", "Word"],
  "ws.openInWord": ["Open in Word", "在 Word 中開啟", "在 Word 中打开"],
  "ws.importFromWord": ["Import from Word…", "從 Word 匯入…", "从 Word 导入…"],
  "ws.placeholder": [
    "Rewrite the guide paragraph above in your own words…",
    "用自己的話重新表達上方參考段落…",
    "用自己的话重新表达上方参考段落…",
  ],
  "ws.skip": ["Skip", "略過", "跳过"],
  "ws.skipConfirmTitle": ["Skip writing sheet?", "略過寫作表？", "跳过写作表？"],
  "ws.skipConfirmBody": [
    "Your saved notes won’t be included when drafting starts from your approved plan.",
    "開始根據已確認的大綱撰寫時，將不會使用已儲存的寫作表筆記。",
    "开始根据已批准的大纲撰写时，将不会使用已保存的写作表笔记。",
  ],
  "ws.skipConfirmAction": ["Confirm skip", "確認略過", "确认跳过"],
  "ws.saveNotes": ["Save notes", "儲存筆記", "保存笔记"],
  "ws.saveAndDraft": ["Save & start drafting", "儲存並開始撰寫", "保存并开始撰写"],
  "ws.saveEmptyError": [
    "Write at least one short note before saving, or choose Skip to start drafting from your plan.",
    "請先寫下至少一則簡短筆記再儲存，或選擇略過並直接根據大綱撰寫。",
    "请先写下至少一条简短笔记再保存，或选择跳过并直接根据大纲撰写。",
  ],
  "ws.saveError": [
    "Could not save your writing sheet right now. Try again.",
    "目前無法儲存寫作表，請再試一次。",
    "目前无法保存写作表，请重试。",
  ],
  "ws.skipError": [
    "Could not skip the writing sheet right now. Try again.",
    "目前無法略過寫作表，請再試一次。",
    "目前无法跳过写作表，请重试。",
  ],
  "ws.loadError": [
    "Could not load your writing sheet right now. Try refreshing.",
    "目前無法載入寫作表，請重新整理再試。",
    "目前无法加载写作表，请刷新后重试。",
  ],
  "ws.savedHandoffReady": [
    "Notes saved. You can start drafting in chat whenever you are ready.",
    "筆記已儲存，隨時可以在對話中開始撰寫。",
    "笔记已保存，随时可以在对话中开始撰写。",
  ],
  "ws.skippedHandoffReady": [
    "Writing sheet skipped. You can start drafting in chat whenever you are ready.",
    "已略過寫作表，隨時可以在對話中開始撰寫。",
    "已跳过写作表，随时可以在对话中开始撰写。",
  ],
  "ws.stagedConfirmNotice": [
    "Please confirm in chat to finish updating your writing sheet.",
    "請在對話中確認，以完成更新寫作表。",
    "请在对话中确认，以完成更新写作表。",
  ],
  "ws.handoffSavedMsg": [
    "I saved my Writing Sheet notes for {id}. Please start drafting my essay using these notes.",
    "我已儲存 {id} 的寫作表筆記，請根據這些筆記開始撰寫論文草稿。",
    "我已保存 {id} 的写作表笔记，请根据这些笔记开始撰写论文草稿。",
  ],
  "ws.handoffSkippedMsg": [
    "I skipped the Writing Sheet for {id}. Please start drafting my essay from the approved plan.",
    "我已略過 {id} 的寫作表，請根據已確認的大綱開始撰寫論文草稿。",
    "我已跳过 {id} 的写作表，请根据已批准的大纲开始撰写论文草稿。",
  ],
  "ws.noteAria": ["Notes for {heading}", "{heading} 的筆記", "{heading} 的笔记"],

  "draft.loading": ["Loading draft…", "正在載入草稿…", "正在加载草稿…"],
  "draft.waiting": ["Open an essay project to view its draft.", "請先開啟論文項目以檢視草稿。", "请先打开论文项目以查看草稿。"],
  "draft.empty": ["No drafted sections exist yet.", "尚未有已撰寫的章節。", "尚未有已撰写的章节。"],
  "draft.sectionEmpty": ["No sentences in this section yet.", "此章節暫無句子。", "此章节暂无句子。"],
  "draft.noMatches": ["No matching sentences found.", "找不到符合條件的句子。", "找不到符合条件的句子。"],
  "draft.truncated": ["Showing the first 120 matching sentences.", "只顯示首 120 個符合條件的句子。", "只显示前 120 个符合条件的句子。"],
  "draft.sectionLabel": ["Draft section", "草稿章節", "草稿章节"],
  "draft.prev": ["Previous section", "上一節", "上一节"],
  "draft.next": ["Next section", "下一節", "下一节"],
  "draft.searchPlaceholder": ["Find in draft", "在草稿中搜尋", "在草稿中搜索"],
  "draft.moreActions": ["More draft actions", "更多草稿操作", "更多草稿操作"],
  "draft.fontSerif": ["Aa Serif prose", "Aa 襯線體正文", "Aa 衬线体正文"],
  "draft.fontSans": ["Aa Sans prose", "Aa 無襯線正文", "Aa 无衬线正文"],
  "draft.runReview": ["Run AI review", "運行 AI 審閱", "运行 AI 审阅"],
  "draft.approveExport": ["Approve & export Word", "確認並匯出 Word", "确认并导出 Word"],
  "draft.reviewerNote": ["Reviewer", "審閱", "审阅"],
  "draft.decisionModelNote": ["Fact check", "資料查核", "资料核查"],
  "draft.notesAgree": ["Reviewer and Fact check agree", "審閱與資料查核一致", "审阅与资料核查一致"],
  "draft.closeDrawer": ["Close sentence panel", "關閉句子面板", "关闭句子面板"],
  "draft.edit": ["Edit", "編輯", "编辑"],
  "draft.editSection": ["Edit this section", "編輯本章節", "编辑本章节"],
  "draft.askInChat": ["Ask in chat", "在對話中詢問", "在对话中询问"],
  "draft.scopeLabel": ["Ask scope", "詢問範圍", "询问范围"],
  "draft.scopeSentence": ["Sentence", "句子", "句子"],
  "draft.scopeParagraph": ["Paragraph", "段落", "段落"],
  "draft.scopeSection": ["Section", "章節", "章节"],
  "draft.askPlaceholder": ["Ask or request an edit…", "詢問或提出修改要求…", "询问或提出修改要求…"],
  "draft.send": ["Send", "傳送", "发送"],
  "draft.saveSection": ["Save section", "儲存章節", "保存章节"],
  "draft.saving": ["Saving…", "儲存中…", "保存中…"],
  "draft.unsavedChanges": ["Unsaved changes", "尚有未儲存修改", "尚有未保存修改"],
  "draft.discardPrompt": ["Discard unsaved changes?", "要捨棄未儲存的修改嗎？", "要放弃未保存的修改吗？"],
  "draft.keepEditing": ["Keep editing", "繼續編輯", "继续编辑"],
  "draft.discard": ["Discard", "捨棄", "放弃"],
  "draft.citeGuardRefusal": [
    "A verified citation was removed or changed. Restore it to save.",
    "已核實的引用遭到移除或更改，請還原後再儲存。",
    "已核实的引用被移除或更改，请还原后再保存。",
  ],
  "draft.restoreCitations": ["Restore citations", "還原引用", "还原引用"],
  "draft.annotationsOutdated": [
    "May be outdated: re-run review",
    "備註可能已過時：請重新審閱",
    "备注可能已过期：请重新审阅",
  ],
  "draft.editorAria": ["Edit section prose", "編輯章節正文", "编辑章节正文"],
  "draft.loadError": ["Could not load draft right now.", "暫時無法載入草稿。", "暂时无法加载草稿。"],
  "draft.saveError": ["Could not save this section.", "無法儲存此章節。", "无法保存此章节。"],
  "draft.sendError": ["Could not send your message to chat.", "無法將訊息傳送至對話。", "无法将消息发送至对话。"],
  "draft.staleRefreshed": ["The draft changed elsewhere. Showing the latest version.", "草稿已在別處更新，已重新載入最新版本。", "草稿已在别处更新，已重新加载最新版本。"],

  "trash.button": ["Move to Trash", "移至廢紙簍", "移至废纸篓"],
  "trash.confirmTitle": [
    "Move archived essay to Trash?",
    "確定將已封存論文移至廢紙簍？",
    "确定将已归档论文移至废纸篓？",
  ],
  "trash.confirmBodyModule": [
    "This removes the entire archived module folder and moves it to your Trash or Recycle Bin. You can restore it from there if needed.",
    "此操作會將整個已封存科目資料夾移至廢紙簍或資源回收筒。如有需要，你仍可從中還原。",
    "此操作会将整个已归档科目文件夹移至废纸篓或回收站。如有需要，你仍可从中还原。",
  ],
  "trash.confirmBodyVersion": [
    "Only this archived version will move to your Trash or Recycle Bin. Other saved versions in this module stay untouched.",
    "只會將這個已封存版本移至廢紙簍或資源回收筒，此科目的其他已儲存版本會保留不變。",
    "只会将这个已归档版本移至废纸篓或回收站，此科目的其他已保存版本会保留不变。",
  ],
  "trash.confirmDocsSafe": [
    "Word copies saved in your Documents folder stay safe and untouched.",
    "已儲存於「文件」資料夾的 Word 副本不會受影響。",
    "已保存于「文档」文件夹中的 Word 副本不会受影响。",
  ],
  "trash.confirmAction": ["Confirm move to Trash", "確認移至廢紙簍", "确认移至废纸篓"],
  "trash.cancelAction": ["Cancel", "取消", "取消"],
  "trash.waitingOsPopup": [
    "A system confirmation popup will appear on screen. Finish or cancel it there to continue.",
    "畫面上會顯示系統確認視窗，請在該視窗完成確認或取消。",
    "屏幕上会显示系统确认窗口，请在该窗口完成确认或取消。",
  ],
  "trash.doneBanner": [
    "Moved archived essay to Trash.",
    "已將已封存論文移至廢紙簍。",
    "已将已归档论文移至废纸篓。",
  ],
  "trash.canceledBanner": [
    "Canceled. Your archived essay was kept and not moved to Trash.",
    "已取消。已封存論文會保留不變，未移至廢紙簍。",
    "已取消。已归档论文会保留不变，未移至废纸篓。",
  ],
  "trash.errorFallback": [
    "Could not move this archived essay to Trash. Try refreshing and checking again.",
    "無法將此已封存論文移至廢紙簍，請重新整理後再試。",
    "无法将此已归档论文移至废纸篓，请刷新后重试。",
  ],
};

export function t(lang: UiLang, key: string): string {
  const entry = hasKey(UI_STRINGS, key) ? UI_STRINGS[key] : undefined;
  return entry ? pick(lang, entry) : key;
}

const REFERENCING_STYLE_LABELS: Record<string, LangTuple> = {
  harvard_ctr: [
    "Harvard (Cite Them Right, UK)",
    "哈佛引用格式（Cite Them Right）",
    "哈佛引用格式（Cite Them Right）",
  ],
  harvard_au: [
    "Harvard (Australian / UNSW)",
    "澳洲哈佛引用格式（UNSW）",
    "澳大利亚哈佛引用格式（UNSW）",
  ],
  apa7: ["APA 7th Edition", "APA 第 7 版", "APA 第 7 版"],
};

export function localizeReferencingStyle(
  lang: UiLang,
  style: string,
  fallbackLabel: string,
): string {
  const key = style.trim().toLowerCase();
  if (key && hasKey(REFERENCING_STYLE_LABELS, key)) {
    return pick(lang, REFERENCING_STYLE_LABELS[key]);
  }
  return fallbackLabel;
}

const MOVE_LABELS: Record<string, LangTuple> = {
  argument: ["Argument", "論證", "论证"],
  synthesis: ["Synthesis", "綜合分析", "综合分析"],
  counter_evidence: ["Counter-evidence", "反面證據", "反面证据"],
  method_critique: ["Method critique", "方法評析", "方法评析"],
  case_analysis: ["Case analysis", "個案分析", "个案分析"],
};

export function localizeMove(lang: UiLang, move: string): string {
  const key = move.trim();
  if (!key) {
    return "";
  }
  if (hasKey(MOVE_LABELS, key)) {
    return pick(lang, MOVE_LABELS[key]);
  }
  const spaced = key.replace(/[_-]+/g, " ");
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

const CHECK_STAGE_TITLES: Record<"plan_check" | "claim_check" | "pdf_page_check", LangTuple> = {
  plan_check: ["Plan check", "大綱查核", "大纲核查"],
  claim_check: ["Claim check", "論點查核", "论点核查"],
  pdf_page_check: ["PDF page check", "PDF 頁面查核", "PDF 页面核查"],
};

export function localizeCheckStageTitle(
  lang: UiLang,
  stageId: "plan_check" | "claim_check" | "pdf_page_check",
): string {
  return pick(lang, CHECK_STAGE_TITLES[stageId]);
}

const CHECK_VERDICT_LABELS: Record<string, LangTuple> = {
  Supported: ["Supported", "有依據支持", "有依据支持"],
  "Partial match": ["Partial match", "部分符合", "部分符合"],
  "Not covered": ["Not covered", "文獻未涵蓋", "文献未涵盖"],
  "Contradicts paper": ["Contradicts paper", "與論文相左", "与论文相左"],
  "Goes further than paper": ["Goes further than paper", "超出論文支持範圍", "超出论文支持范围"],
  "Needs a closer look": ["Needs a closer look", "需要進一步確認", "需要进一步确认"],
  "Needs revision": ["Needs revision", "需要修訂", "需要修订"],
  Advisory: ["Advisory", "建議參考", "参考建议"],
};

export function localizeCheckLabel(lang: UiLang, label: string): string {
  return hasKey(CHECK_VERDICT_LABELS, label) ? pick(lang, CHECK_VERDICT_LABELS[label]) : label;
}

const DELIVERABLE_LABELS: Record<string, LangTuple> = {
  docx_path: ["Final essay (.docx)", "最終論文檔案 (.docx)", "最终论文文件 (.docx)"],
  findings_path: ["Review findings (.docx)", "審閱發現檔案 (.docx)", "审阅发现文件 (.docx)"],
  comments_path: ["Comments copy (.docx)", "批註副本 (.docx)", "批注副本 (.docx)"],
  track_changes_path: ["Tracked changes (.docx)", "修訂追蹤副本 (.docx)", "修订追踪副本 (.docx)"],
};

export function localizeDeliverableLabel(lang: UiLang, key: string, fallback: string): string {
  if (hasKey(DELIVERABLE_LABELS, key)) {
    return pick(lang, DELIVERABLE_LABELS[key]);
  }
  return localizeKnownText(lang, fallback);
}

const KNOWN_TEXT: Record<string, LangTuple> = {
  // Project option statuses
  Current: ["Current", "目前使用", "当前使用"],
  "Completed (archived)": ["Completed (archived)", "已完成（已封存）", "已完成（已归档）"],

  // Role descriptions & badges
  "Final say — approves plan & draft": [
    "Final say — approves plan & draft",
    "最終決定 — 確認大綱與草稿",
    "最终决定 — 批准大纲与草稿",
  ],
  "Drafts essay — cannot self-approve": [
    "Drafts essay — cannot self-approve",
    "撰寫論文 — 不可自行確認",
    "撰写论文 — 不可自行批准",
  ],
  "Automatic checks — no AI": ["Automatic checks — no AI", "自動查核 — 非 AI", "自动核查 — 非 AI"],
  "Separate checker — cannot edit": [
    "Separate checker — cannot edit",
    "獨立檢查 — 不可編輯",
    "独立检查 — 不可编辑",
  ],

  // Role & edge status pills
  "Brief saved": ["Brief saved", "已儲存題目", "已保存题目"],
  "Plan drafted": ["Plan drafted", "已擬定大綱", "已拟定大纲"],
  "Essay plan drafted": ["Essay plan drafted", "已擬定論文大綱", "已拟定论文大纲"],
  "Your assignment brief and requirements were saved.": [
    "Your assignment brief and requirements were saved.",
    "你的論文題目與要求已儲存。",
    "你的论文题目与要求已保存。",
  ],
  "A structured essay plan was prepared for your review.": [
    "A structured essay plan was prepared for your review.",
    "已整理論文大綱供你審閱。",
    "已整理论文大纲供你审阅。",
  ],
  "Ready to approve": ["Ready to approve", "待你確認", "待你批准"],
  "Plan approved": ["Plan approved", "大綱已確認", "大纲已批准"],
  "Draft approved": ["Draft approved", "草稿已確認", "草稿已批准"],
  "Notes added": ["Notes added", "已加入筆記", "已加入笔记"],
  "Notes shared": ["Notes shared", "已分享筆記", "已分享笔记"],
  "Feedback added": ["Feedback added", "已加入回饋", "已加入反馈"],
  "File added": ["File added", "已加入檔案", "已加入文件"],
  "New version": ["New version", "新版本", "新版本"],
  Skipped: ["Skipped", "已略過", "已跳过"],
  "Waiting for plan": ["Waiting for plan", "等待大綱", "等待大纲"],
  "Waiting for draft": ["Waiting for draft", "等待草稿", "等待草稿"],
  "Waiting for checks": ["Waiting for checks", "等待查核", "等待核查"],
  "Waiting for review": ["Waiting for review", "等待審閱", "等待审阅"],
  "Not drafted yet": ["Not drafted yet", "尚未撰寫草稿", "尚未撰写草稿"],
  Pending: ["Pending", "待處理", "待处理"],
  "Facts checked ✓": ["Facts checked ✓", "資料已查核 ✓", "资料已核查 ✓"],
  "Fixes needed": ["Fixes needed", "需要修正", "需要修正"],
  "Issues found": ["Issues found", "發現問題", "发现问题"],
  "No revisions yet": ["No revisions yet", "暫無修改要求", "暂无修改要求"],
  "Changes needed": ["Changes needed", "需要修改", "需要修改"],
  "Needs changes": ["Needs changes", "需要修改", "需要修改"],
  "Sent feedback": ["Sent feedback", "已送出回饋", "已发送反馈"],
  "Earlier review": ["Earlier review", "較早的審閱", "较早的审阅"],
  "Review outdated": ["Review outdated", "審閱已過時", "审阅已过期"],
  "Approved ✓": ["Approved ✓", "已通過 ✓", "已通过 ✓"],
  "Approved (earlier draft)": ["Approved (earlier draft)", "已通過（較早草稿）", "已通过（较早草稿）"],
  "Final Word ready ✓": ["Final Word ready ✓", "Word 檔已就緒 ✓", "Word 文件已就绪 ✓"],
  "Ready ✓": ["Ready ✓", "已就緒 ✓", "已就绪 ✓"],
  "Ready to export": ["Ready to export", "準備匯出", "准备导出"],
  "Needs approval": ["Needs approval", "需要確認", "需要批准"],
  "In review": ["In review", "審閱中", "审阅中"],
  Drafting: ["Drafting", "撰寫中", "撰写中"],
  "Not started": ["Not started", "尚未開始", "尚未开始"],
  "Checked against your latest draft ✓": [
    "Checked against your latest draft ✓",
    "已對照最新草稿查核 ✓",
    "已对照最新草稿核查 ✓",
  ],
  "Updated since this check": [
    "Updated since this check",
    "此查核後草稿已更新",
    "此核查后草稿已更新",
  ],

  // Readiness headlines & details
  "Your final Word file is ready": [
    "Your final Word file is ready",
    "你的最終 Word 檔已準備就緒",
    "你的最终 Word 文件已准备就绪",
  ],
  "Your finished Word document has been saved in your essay folder.": [
    "Your finished Word document has been saved in your essay folder.",
    "完成的 Word 檔已儲存至你的論文資料夾。",
    "完成的 Word 文件已保存至你的论文文件夹。",
  ],
  "Ready to build your final Word file": [
    "Ready to build your final Word file",
    "已準備好匯出最終 Word 檔",
    "已准备好导出最终 Word 文件",
  ],
  "You approved the final draft. Export it to Word whenever you are ready.": [
    "You approved the final draft. Export it to Word whenever you are ready.",
    "你已確認最終草稿，隨時可以匯出為 Word 檔。",
    "你已批准最终草稿，随时可以导出为 Word 文件。",
  ],
  "Waiting for your final approval": [
    "Waiting for your final approval",
    "等待你的最終確認",
    "等待你的最终批准",
  ],
  "The Independent Reviewer approved your latest draft. Look it over and approve when ready.": [
    "The Independent Reviewer approved your latest draft. Look it over and approve when ready.",
    "獨立審閱已通過你的最新草稿，檢查無誤後即可確認。",
    "独立审阅已通过你的最新草稿，检查无误后即可批准。",
  ],
  "Revisions in progress": ["Revisions in progress", "正在修訂草稿", "正在修订草稿"],
  "The Independent Reviewer asked for changes before building the final Word file.": [
    "The Independent Reviewer asked for changes before building the final Word file.",
    "匯出最終 Word 檔前，獨立審閱要求先完成修改。",
    "导出最终 Word 文件前，独立审阅要求先完成修改。",
  ],
  "Earlier review recorded": ["Earlier review recorded", "已記錄較早審閱", "已记录较早审阅"],
  "A review round is saved; finish checking your latest draft before exporting.": [
    "A review round is saved; finish checking your latest draft before exporting.",
    "已儲存一輪審閱紀錄；匯出前請先完成最新草稿查核。",
    "已保存一轮审阅记录；导出前请先完成最新草稿核查。",
  ],
  "Draft in progress": ["Draft in progress", "草稿進行中", "草稿进行中"],
  "Finish automatic checks and independent review before your Word file is ready.": [
    "Finish automatic checks and independent review before your Word file is ready.",
    "完成自動查核與獨立審閱後，Word 檔才會準備就緒。",
    "完成自动核查与独立审阅后，Word 文件才会准备就绪。",
  ],
  "Not ready yet": ["Not ready yet", "尚未就緒", "尚未就绪"],
  "Your final Word file will appear here once your plan is approved, drafted, reviewed, and exported.": [
    "Your final Word file will appear here once your plan is approved, drafted, reviewed, and exported.",
    "完成大綱確認、撰寫、審閱並匯出後，最終 Word 檔會顯示在這裡。",
    "完成大纲批准、撰写、审阅并导出后，最终 Word 文件会显示在这里。",
  ],

  // Common timeline event titles & summaries
  "You approved the essay plan": ["You approved the essay plan", "你已確認論文大綱", "你已批准论文大纲"],
  "You gave the go-ahead for the Writer to start drafting.": [
    "You gave the go-ahead for the Writer to start drafting.",
    "你已確認可以開始撰寫草稿。",
    "你已确认可以开始撰写草稿。",
  ],
  "You shared your writing notes": ["You shared your writing notes", "你已分享寫作筆記", "你已分享写作笔记"],
  "Your own notes and points were saved for drafting.": [
    "Your own notes and points were saved for drafting.",
    "你的筆記與觀點已儲存以供撰寫使用。",
    "你的笔记与观点已保存以供撰写使用。",
  ],
  "You chose to skip the writing sheet": [
    "You chose to skip the writing sheet",
    "你選擇略過寫作表",
    "你选择跳过写作表",
  ],
  "Moved straight to drafting with your approved essay plan.": [
    "Moved straight to drafting with your approved essay plan.",
    "已根據已確認的論文大綱直接進入撰寫階段。",
    "已根据已批准的论文大纲直接进入撰写阶段。",
  ],
  "You shared tutor feedback": ["You shared tutor feedback", "你已分享導師回饋", "你已分享导师反馈"],
  "Tutor comments were saved for the next revision.": [
    "Tutor comments were saved for the next revision.",
    "導師意見已儲存以供下一輪修訂使用。",
    "导师意见已保存以供下一轮修订使用。",
  ],
  "You added a file": ["You added a file", "你已新增檔案", "你已新增文件"],
  "A new file was added to your essay folder.": [
    "A new file was added to your essay folder.",
    "新檔案已加入你的論文資料夾。",
    "新文件已加入你的论文文件夹。",
  ],
  "Started a new version from your previous draft": [
    "Started a new version from your previous draft",
    "已從先前草稿建立新版本",
    "已从先前草稿创建新版本",
  ],
  "Created a fresh working version of your essay.": [
    "Created a fresh working version of your essay.",
    "已建立新的論文工作版本。",
    "已创建新的论文工作版本。",
  ],
  "Fact Check passed": ["Fact Check passed", "資料查核通過", "资料核查通过"],
  "Automatic checks passed before Independent Review.": [
    "Automatic checks passed before Independent Review.",
    "已於獨立審閱前通過自動查核。",
    "已在独立审阅前通过自动核查。",
  ],
  "Quotes, page numbers, and references matched your saved PDFs.": [
    "Quotes, page numbers, and references matched your saved PDFs.",
    "引文、頁碼及參考文獻均與已儲存的 PDF 相符。",
    "引文、页码及参考文献均与已保存的 PDF 相符。",
  ],
  "Fact Check found issues to fix": [
    "Fact Check found issues to fix",
    "資料查核發現需要修正的項目",
    "资料核查发现需要修正的项目",
  ],
  "The Independent Reviewer approved this draft with no blocking changes.": [
    "The Independent Reviewer approved this draft with no blocking changes.",
    "獨立審閱已通過此草稿，無必須修改的項目。",
    "独立审阅已通过此草稿，无必须修改的项目。",
  ],
  "The Independent Reviewer sent feedback for the Writer to address.": [
    "The Independent Reviewer sent feedback for the Writer to address.",
    "獨立審閱已送出回饋供撰寫修改。",
    "独立审阅已发送反馈供撰写修改。",
  ],
  "You approved the final draft": ["You approved the final draft", "你已確認最終草稿", "你已批准最终草稿"],
  "You confirmed this draft is ready to export to Word.": [
    "You confirmed this draft is ready to export to Word.",
    "你已確認此草稿可匯出為 Word 檔。",
    "你已确认此草稿可导出为 Word 文件。",
  ],
  "Final Word file ready": ["Final Word file ready", "最終 Word 檔已就緒", "最终 Word 文件已就绪"],
  "Your final Word file is ready in your essay folder.": [
    "Your final Word file is ready in your essay folder.",
    "最終 Word 檔已於你的論文資料夾準備就緒。",
    "最终 Word 文件已在你的论文文件夹中准备就绪。",
  ],
  "Saved a new version of your essay ready for automatic checks.": [
    "Saved a new version of your essay ready for automatic checks.",
    "已儲存新版本草稿，準備進行自動查核。",
    "已保存新版本草稿，准备进行自动核查。",
  ],
  "Please update this part of the draft.": [
    "Please update this part of the draft.",
    "請更新草稿的這一部分。",
    "请更新草稿的这一部分。",
  ],
  "Please revise this section before final approval.": [
    "Please revise this section before final approval.",
    "最終確認前請修訂此章節。",
    "最终批准前请修订此章节。",
  ],
  "Conflicts with source": ["Conflicts with source", "與文獻內容矛盾", "与文献内容矛盾"],
  "Not covered in source": ["Not covered in source", "文獻未涵蓋", "文献未涵盖"],
  "Goes beyond source": ["Goes beyond source", "超出文獻範圍", "超出文献范围"],
  "Needs a closer look": ["Needs a closer look", "需要進一步確認", "需要进一步确认"],
  "Claim support note": ["Claim support note", "論點支持備註", "论点支持备注"],
  "Revision needed": ["Revision needed", "需要修改", "需要修改"],

  // Empty reasons
  "Approve your essay plan first to unlock your guided writing sheet.": [
    "Approve your essay plan first to unlock your guided writing sheet.",
    "先確認論文大綱，即可解鎖引導式寫作表。",
    "先批准论文大纲，即可解锁引导式写作表。",
  ],
  "No activity saved yet. Approve your essay plan to see drafting, automatic checks, and independent review appear here.": [
    "No activity saved yet. Approve your essay plan to see drafting, automatic checks, and independent review appear here.",
    "尚未儲存進度紀錄。確認論文大綱後，撰寫、自動查核與獨立審閱流程會顯示在這裡。",
    "尚未保存进度记录。批准论文大纲后，撰写、自动核查与独立审阅流程会显示在这里。",
  ],
  "No essay projects found yet.": ["No essay projects found yet.", "尚未找到論文項目。", "尚未找到论文项目。"],
  "Select an essay project to view its sources.": [
    "Select an essay project to view its sources.",
    "請選擇論文項目以檢視文獻。",
    "请选择论文项目以查看文献。",
  ],
  "No verified sources have been saved for this essay yet.": [
    "No verified sources have been saved for this essay yet.",
    "此論文尚未儲存已核對的文獻。",
    "此论文尚未保存已核对的文献。",
  ],
  "This project uses a previous version format and is read-only.": [
    "This project uses a previous version format and is read-only.",
    "此項目使用舊版本格式，目前為唯讀狀態。",
    "此项目使用旧版本格式，目前为只读状态。",
  ],

  // Fact-check humanized blocker labels
  "Some quotes, page numbers, or brief requirements need checking.": [
    "Some quotes, page numbers, or brief requirements need checking.",
    "部分引文、頁碼或題目要求需要檢查。",
    "部分引文、页码或题目要求需要检查。",
  ],
  "A quote does not match the exact wording in the source PDF.": [
    "A quote does not match the exact wording in the source PDF.",
    "有一處引文與來源 PDF 的原文不完全相符。",
    "有一处引文与来源 PDF 的原文不完全相符。",
  ],
  "Exact wording copied from a PDF needs quotation marks.": [
    "Exact wording copied from a PDF needs quotation marks.",
    "直接引自 PDF 的原句需要加上引號。",
    "直接引自 PDF 的原句需要加上引号。",
  ],
  "A page number could not be matched to the source PDF.": [
    "A page number could not be matched to the source PDF.",
    "有一處頁碼無法在來源 PDF 中核對。",
    "有一处页码无法在来源 PDF 中核对。",
  ],
  "A cited page number does not match the printed pages in the PDF.": [
    "A cited page number does not match the printed pages in the PDF.",
    "引用頁碼與 PDF 印刷頁碼不相符。",
    "引用页码与 PDF 印刷页码不相符。",
  ],
  "A citation marker is incomplete and needs fixing.": [
    "A citation marker is incomplete and needs fixing.",
    "有一處引用標記不完整，需要修正。",
    "有一处引用标记不完整，需要修正。",
  ],
  "A citation refers to a source that is not saved for this essay.": [
    "A citation refers to a source that is not saved for this essay.",
    "有一處引用指向未儲存於本論文的文獻。",
    "有一处引用指向未保存于本论文的文献。",
  ],
  "A citation refers to a source that was removed.": [
    "A citation refers to a source that was removed.",
    "有一處引用指向已移除的文獻。",
    "有一处引用指向已移除的文献。",
  ],
  "A cited study has been retracted and needs replacing.": [
    "A cited study has been retracted and needs replacing.",
    "有一份引用研究已被撤稿，需要更換。",
    "有一份引用研究已被撤稿，需要更换。",
  ],
  "A number in the draft does not match the source PDF.": [
    "A number in the draft does not match the source PDF.",
    "草稿中的某個數值與來源 PDF 不相符。",
    "草稿中的某个数值与来源 PDF 不相符。",
  ],
  "A cited sentence needs stronger support from its source.": [
    "A cited sentence needs stronger support from its source.",
    "有一句引用陳述需要更充分的來源支持。",
    "有一句引用陈述需要更充分的来源支持。",
  ],
  "A cited source does not clearly match the sentence it backs.": [
    "A cited source does not clearly match the sentence it backs.",
    "有一份引用文獻與其支持的句子關聯不明確。",
    "有一份引用文献与其支持的句子关联不明确。",
  ],
  "A secondary citation needs checking against its source.": [
    "A secondary citation needs checking against its source.",
    "有一處轉引需要對照原文核實。",
    "有一处转引需要对照原文核实。",
  ],
  "Too many secondary citations were used; cite original papers.": [
    "Too many secondary citations were used; cite original papers.",
    "轉引比例偏高，請盡量直接引用原始文獻。",
    "转引比例偏高，请尽量直接引用原始文献。",
  ],
  "Check where the References heading is placed.": [
    "Check where the References heading is placed.",
    "請檢查參考文獻（References）標題的位置。",
    "请检查参考文献（References）标题的位置。",
  ],
  "A citation looks loosely attached rather than backing the claim.": [
    "A citation looks loosely attached rather than backing the claim.",
    "有一處引用與論點扣連較弱，請加強論證連結。",
    "有一处引用与论点扣连较弱，请加强论证连接。",
  ],
  "The draft is currently below the target word count.": [
    "The draft is currently below the target word count.",
    "草稿目前字數低於目標字數範圍。",
    "草稿目前字数低于目标字数范围。",
  ],
  "The draft is currently above the target word count.": [
    "The draft is currently above the target word count.",
    "草稿目前字數高於目標字數範圍。",
    "草稿目前字数高于目标字数范围。",
  ],
  "A required section heading is missing.": [
    "A required section heading is missing.",
    "缺少題目要求的章節標題。",
    "缺少题目要求的章节标题。",
  ],
  "A required section heading is currently empty.": [
    "A required section heading is currently empty.",
    "有一個必要章節標題目前沒有內容。",
    "有一个必要章节标题目前没有内容。",
  ],
  "More verified sources are needed to meet your brief.": [
    "More verified sources are needed to meet your brief.",
    "仍需要更多已核對的文獻以符合題目要求。",
    "仍需要更多已核对的文献以符合题目要求。",
  ],
  "A required cover page detail is missing.": [
    "A required cover page detail is missing.",
    "缺少封面頁要求的必要資料。",
    "缺少封面页要求的必要信息。",
  ],
  "Personal identifying details need removing for anonymous marking.": [
    "Personal identifying details need removing for anonymous marking.",
    "需移除個人識別資料以符合匿名評分要求。",
    "需移除个人识别信息以符合匿名评分要求。",
  ],
  "The section structure needs adjusting to match your brief.": [
    "The section structure needs adjusting to match your brief.",
    "章節架構需要調整以符合題目要求。",
    "章节结构需要调整以符合题目要求。",
  ],
  "The essay title is missing.": ["The essay title is missing.", "尚未填寫論文標題。", "尚未填写论文标题。"],
  "No essay sections have been drafted yet.": [
    "No essay sections have been drafted yet.",
    "尚未撰寫任何論文章節。",
    "尚未撰写任何论文章节。",
  ],
  "A drafted section has no body text yet.": [
    "A drafted section has no body text yet.",
    "有一個已建立的章節尚未有內文。",
    "有一个已创建的章节尚未有正文。",
  ],
  "A table needs consistent columns and rows.": [
    "A table needs consistent columns and rows.",
    "表格的欄與列數量需要保持一致。",
    "表格的列与行数量需要保持一致。",
  ],
  "A chart has data values that need checking.": [
    "A chart has data values that need checking.",
    "圖表中有數值需要檢查。",
    "图表中有数值需要检查。",
  ],
  "A figure title does not match its label or caption.": [
    "A figure title does not match its label or caption.",
    "圖表標題與其標籤或說明不一致。",
    "图表标题与其标签或说明不一致。",
  ],
  "A table or figure is not mentioned in the essay text.": [
    "A table or figure is not mentioned in the essay text.",
    "有一個表格或圖表未在內文中提及。",
    "有一个表格或图表未在正文中提及。",
  ],
  "A citation or quote check needs attention.": [
    "A citation or quote check needs attention.",
    "有一項引用或引文查核需要處理。",
    "有一项引用或引文核查需要处理。",
  ],
  "An assignment brief requirement needs attention.": [
    "An assignment brief requirement needs attention.",
    "有一項題目要求需要處理。",
    "有一项题目要求需要处理。",
  ],
  "A table or figure needs formatting or citation fixes.": [
    "A table or figure needs formatting or citation fixes.",
    "有一個表格或圖表需要修正格式或引用。",
    "有一个表格或图表需要修正格式或引用。",
  ],
  "Check that your own sentences and notes were preserved.": [
    "Check that your own sentences and notes were preserved.",
    "請檢查你的原句與筆記是否已妥善保留。",
    "请检查你的原句与笔记是否已妥善保留。",
  ],
  "Writing clarity or style needs a quick look against your voice baseline.": [
    "Writing clarity or style needs a quick look against your voice baseline.",
    "寫作清晰度或風格需要對照你的語氣基準稍作檢查。",
    "写作清晰度或风格需要对照你的语气基准稍作检查。",
  ],
  "Check that every argument point links to a verified source.": [
    "Check that every argument point links to a verified source.",
    "請檢查每個論點是否均已連結至已核對的文獻。",
    "请检查每个论点是否均已链接至已核对的文献。",
  ],
  "An automatic check flagged an item to fix.": [
    "An automatic check flagged an item to fix.",
    "自動查核標記了一項需要修正的內容。",
    "自动核查标记了一项需要修正的内容。",
  ],
};

export function localizeKnownText(lang: UiLang, text: string): string {
  if (!text || lang === "en") {
    return text;
  }
  if (hasKey(KNOWN_TEXT, text)) {
    return pick(lang, KNOWN_TEXT[text]);
  }
  let m = /^Draft (\d+)$/.exec(text);
  if (m) {
    return `草稿 ${m[1]}`;
  }
  m = /^Draft (\d+) saved$/.exec(text);
  if (m) {
    return lang === "zh-HK" ? `已儲存草稿 ${m[1]}` : `已保存草稿 ${m[1]}`;
  }
  m = /^Draft (\d+) saved — updated (.+)$/.exec(text);
  if (m) {
    return lang === "zh-HK"
      ? `已儲存草稿 ${m[1]} — 已更新 ${m[2]}`
      : `已保存草稿 ${m[1]} — 已更新 ${m[2]}`;
  }
  m = /^Updated (.+) based on the latest review and notes\.$/.exec(text);
  if (m) {
    return lang === "zh-HK"
      ? `已根據最新審閱意見與筆記更新 ${m[1]}。`
      : `已根据最新审阅意见与笔记更新 ${m[1]}。`;
  }
  m = /^Automatic checks passed for Draft (\d+) before Independent Review\.$/.exec(text);
  if (m) {
    return lang === "zh-HK"
      ? `草稿 ${m[1]} 已於獨立審閱前通過自動查核。`
      : `草稿 ${m[1]} 已在独立审阅前通过自动核查。`;
  }
  m = /^Round (\d+)$/.exec(text);
  if (m) {
    return lang === "zh-HK" ? `第 ${m[1]} 輪` : `第 ${m[1]} 轮`;
  }
  m = /^Round (\d+) — Independent Reviewer approved your draft$/.exec(text);
  if (m) {
    return lang === "zh-HK"
      ? `第 ${m[1]} 輪 — 獨立審閱已通過你的草稿`
      : `第 ${m[1]} 轮 — 独立审阅已通过你的草稿`;
  }
  m = /^Round (\d+) — Approved \(earlier draft\)$/.exec(text);
  if (m) {
    return lang === "zh-HK"
      ? `第 ${m[1]} 輪 — 已通過（較早草稿）`
      : `第 ${m[1]} 轮 — 已通过（较早草稿）`;
  }
  m = /^Round (\d+) — Independent Reviewer requested revisions$/.exec(text);
  if (m) {
    return lang === "zh-HK"
      ? `第 ${m[1]} 輪 — 獨立審閱要求修改`
      : `第 ${m[1]} 轮 — 独立审阅要求修改`;
  }
  m = /^Round (\d+) — (\d+) changes? requested$/.exec(text);
  if (m) {
    return lang === "zh-HK"
      ? `第 ${m[1]} 輪 — 要求 ${m[2]} 項修改`
      : `第 ${m[1]} 轮 — 要求 ${m[2]} 项修改`;
  }
  m = /^(\d+) changes? requested$/.exec(text);
  if (m) {
    return lang === "zh-HK" ? `要求 ${m[1]} 項修改` : `要求 ${m[1]} 项修改`;
  }
  m = /^(\d+) areas? flagged before Independent Review\.$/.exec(text);
  if (m) {
    return lang === "zh-HK"
      ? `獨立審閱前有 ${m[1]} 項內容需要處理。`
      : `独立审阅前有 ${m[1]} 项内容需要处理。`;
  }
  m = /^(.+) is ready in your essay folder\.$/.exec(text);
  if (m) {
    return lang === "zh-HK"
      ? `${m[1]} 已於你的論文資料夾準備就緒。`
      : `${m[1]} 已在你的论文文件夹中准备就绪。`;
  }
  m = /^(.+) is ready to open from your essay folder\.$/.exec(text);
  if (m) {
    return lang === "zh-HK"
      ? `${m[1]} 已可從你的論文資料夾開啟。`
      : `${m[1]} 已可从你的论文文件夹中打开。`;
  }
  m = /^No readable essay project found for (.+)\.$/.exec(text);
  if (m) {
    return lang === "zh-HK"
      ? `找不到可讀取的論文項目：${m[1]}。`
      : `找不到可读取的论文项目：${m[1]}。`;
  }
  m = /^Could not read saved data for (.+)\.$/.exec(text);
  if (m) {
    return lang === "zh-HK"
      ? `無法讀取 ${m[1]} 的已儲存資料。`
      : `无法读取 ${m[1]} 的已保存数据。`;
  }
  return text;
}

export function fmtWordingIssues(lang: UiLang, n: number): string {
  if (lang === "zh-HK") {
    return `獨立審閱（AI）：下方有 ${n} 項用字問題需要檢查`;
  }
  if (lang === "zh-CN") {
    return `独立审阅（AI）：下方有 ${n} 项措辞问题需要检查`;
  }
  return `Reviewer (AI): ${n} wording issue${n === 1 ? "" : "s"} to check below`;
}

export function fmtSecondCheckConflict(lang: UiLang, n: number): string {
  if (lang === "zh-HK") {
    return `決策模型：${n} 項論點與論文內容相左`;
  }
  if (lang === "zh-CN") {
    return `决策模型：${n} 项论点与论文内容相左`;
  }
  return `Decision Model: ${n === 1 ? "1 claim conflicts" : `${n} claims conflict`} with the paper`;
}

export function fmtSecondCheckOverclaim(lang: UiLang, n: number): string {
  if (lang === "zh-HK") {
    return `決策模型：${n} 項論點超出論文支持範圍`;
  }
  if (lang === "zh-CN") {
    return `决策模型：${n} 项论点超出论文支持范围`;
  }
  return `Decision Model: ${n === 1 ? "1 claim goes further than the paper supports" : `${n} claims go further than the paper supports`}`;
}

export function fmtSecondCheckNotCovered(lang: UiLang, n: number): string {
  if (lang === "zh-HK") {
    return `決策模型：${n} 項論點未被論文涵蓋`;
  }
  if (lang === "zh-CN") {
    return `决策模型：${n} 项论点未被论文涵盖`;
  }
  return `Decision Model: ${n === 1 ? "1 claim is not covered by the paper" : `${n} claims are not covered by the paper`}`;
}

export function fmtSecondCheckUncertain(lang: UiLang, n: number): string {
  if (lang === "zh-HK") {
    return `決策模型：${n} 項論點未能確定 — 請核對論文原文`;
  }
  if (lang === "zh-CN") {
    return `决策模型：${n} 项论点无法确定 — 请核对论文原文`;
  }
  return `Decision Model: uncertain on ${n} claim${n === 1 ? "" : "s"} — check the paper`;
}

export function fmtSecondCheckSupported(lang: UiLang, s: number, total: number): string {
  if (lang === "zh-HK") {
    return `決策模型：${total} 項論點中有 ${s} 項獲支持`;
  }
  if (lang === "zh-CN") {
    return `决策模型：${total} 项论点中有 ${s} 项获支持`;
  }
  return `Decision Model: ${s} of ${total} claim${total === 1 ? "" : "s"} supported`;
}

export function fmtVerifyTooltip(
  lang: UiLang,
  status: string,
  sourceId: string,
  hasSecondCheck: boolean,
): string {
  const tail = hasSecondCheck ? t(lang, "proof.tailSecondCheck") : "";
  if (status === "reviewed_supported") {
    if (lang === "zh-HK") {
      return `獨立審閱（AI）在最新草稿中認為此來源支持論點${tail}。停駐或點選以檢視詳情。`;
    }
    if (lang === "zh-CN") {
      return `独立审阅（AI）在最新草稿中认为此来源支持论点${tail}。悬停或点选以查看详情。`;
    }
    return `Reviewer (AI) supported this on your latest draft${tail}. Hover or select for details.`;
  }
  if (status === "review_no_flags") {
    if (lang === "zh-HK") {
      return `獨立審閱（AI）未發現 @${sourceId} 有問題${tail}。停駐或點選以檢視詳情。`;
    }
    if (lang === "zh-CN") {
      return `独立审阅（AI）未发现 @${sourceId} 有问题${tail}。悬停或点选以查看详情。`;
    }
    return `Reviewer (AI) found no issues for @${sourceId}${tail}. Hover or select for details.`;
  }
  if (status === "review_flagged") {
    if (lang === "zh-HK") {
      return `獨立審閱（AI）標記 @${sourceId} 有用字需要檢查。停駐或點選以檢視詳情。`;
    }
    if (lang === "zh-CN") {
      return `独立审阅（AI）标记 @${sourceId} 有措辞需要检查。悬停或点选以查看详情。`;
    }
    return `Reviewer (AI) flagged wording to check for @${sourceId}. Hover or select for details.`;
  }
  if (status === "review_outdated") {
    return t(lang, "proof.tipOutdated");
  }
  return t(lang, "proof.tipUnreviewed");
}

export function fmtCheckSummaryAria(lang: UiLang, sourceId: string): string {
  if (lang === "zh-HK") {
    return `@${sourceId} 查核摘要`;
  }
  if (lang === "zh-CN") {
    return `@${sourceId} 核查摘要`;
  }
  return `Check summary for @${sourceId}`;
}

export function fmtDraftCitationKicker(
  lang: UiLang,
  sectionLabel: string,
  page: string | null,
  isVisual: boolean,
): string {
  const lead =
    lang === "en"
      ? `In your essay, ${sectionLabel}`
      : lang === "zh-HK"
        ? `你的論文，${sectionLabel}`
        : `你的论文，${sectionLabel}`;
  const parts = [lead];
  if (page) {
    parts.push(lang === "en" ? `p. ${page}` : lang === "zh-HK" ? `第 ${page} 頁` : `第 ${page} 页`);
  }
  if (isVisual) {
    parts.push(t(lang, "badge.visual"));
  }
  return parts.join(lang === "en" ? ", " : "，");
}

export function fmtFromPaperLabel(lang: UiLang, page: string | null): string {
  if (lang === "zh-HK") {
    return page ? `原文節錄（第 ${page} 頁）：` : "原文節錄：";
  }
  if (lang === "zh-CN") {
    return page ? `原文摘录（第 ${page} 页）：` : "原文摘录：";
  }
  return page ? `From paper (p. ${page}): ` : "From paper: ";
}

export function fmtMoreDraftCitations(lang: UiLang, count: number): string {
  if (lang === "zh-HK") {
    return `顯示另外 ${count} 處草稿引用`;
  }
  if (lang === "zh-CN") {
    return `显示另外 ${count} 处草稿引用`;
  }
  return `Show ${count} more draft citation${count === 1 ? "" : "s"}`;
}

export function fmtSectionCitationCount(lang: UiLang, count: number): string {
  if (lang === "zh-HK") {
    return ` — ${count} 處引用`;
  }
  if (lang === "zh-CN") {
    return ` — ${count} 处引用`;
  }
  return ` — ${count} citation${count === 1 ? "" : "s"}`;
}

export function fmtShowCheckedItems(
  lang: UiLang,
  stageId: "plan_check" | "claim_check" | "pdf_page_check",
  n: number,
): string {
  if (stageId === "plan_check") {
    if (lang === "zh-HK") {
      return `顯示 ${n} 項已查核的大綱論點`;
    }
    if (lang === "zh-CN") {
      return `显示 ${n} 项已核查的大纲论点`;
    }
    return `Show ${n} checked plan claim${n === 1 ? "" : "s"}`;
  }
  if (stageId === "claim_check") {
    if (lang === "zh-HK") {
      return `顯示 ${n} 項已查核的草稿論點`;
    }
    if (lang === "zh-CN") {
      return `显示 ${n} 项已核查的草稿论点`;
    }
    return `Show ${n} checked draft claim${n === 1 ? "" : "s"}`;
  }
  if (lang === "zh-HK") {
    return `顯示 ${n} 項已查核的 PDF 頁面論點`;
  }
  if (lang === "zh-CN") {
    return `显示 ${n} 项已核查的 PDF 页面论点`;
  }
  return `Show ${n} checked PDF page claim${n === 1 ? "" : "s"}`;
}

export function fmtHideCheckedItems(
  lang: UiLang,
  stageId: "plan_check" | "claim_check" | "pdf_page_check",
  n: number,
): string {
  if (stageId === "plan_check") {
    if (lang === "zh-HK") {
      return `隱藏 ${n} 項已查核的大綱論點`;
    }
    if (lang === "zh-CN") {
      return `隐藏 ${n} 项已核查的大纲论点`;
    }
    return `Hide ${n} checked plan claim${n === 1 ? "" : "s"}`;
  }
  if (stageId === "claim_check") {
    if (lang === "zh-HK") {
      return `隱藏 ${n} 項已查核的草稿論點`;
    }
    if (lang === "zh-CN") {
      return `隐藏 ${n} 项已核查的草稿论点`;
    }
    return `Hide ${n} checked draft claim${n === 1 ? "" : "s"}`;
  }
  if (lang === "zh-HK") {
    return `隱藏 ${n} 項已查核的 PDF 頁面論點`;
  }
  if (lang === "zh-CN") {
    return `隐藏 ${n} 项已核查的 PDF 页面论点`;
  }
  return `Hide ${n} checked PDF page claim${n === 1 ? "" : "s"}`;
}

export function fmtScoreStat(
  lang: UiLang,
  kind: "pdfs" | "cited" | "quotes" | "missingPdf" | "retracted" | "papersRanked",
  count: number,
): string {
  if (kind === "pdfs") {
    return lang === "en"
      ? `${count} PDFs checked`
      : lang === "zh-HK"
        ? `已查核 ${count} 份 PDF`
        : `已核查 ${count} 份 PDF`;
  }
  if (kind === "cited") {
    return lang === "en" ? `${count} cited` : `已引用 ${count} 份`;
  }
  if (kind === "quotes") {
    return lang === "en"
      ? `${count} quotes matched`
      : lang === "zh-HK"
        ? `已核對 ${count} 處引文`
        : `已核对 ${count} 处引文`;
  }
  if (kind === "missingPdf") {
    return lang === "en"
      ? `${count} PDF missing`
      : lang === "zh-HK"
        ? `缺少 ${count} 份 PDF`
        : `缺少 ${count} 份 PDF`;
  }
  if (kind === "retracted") {
    return lang === "en" ? `${count} retracted` : `已撤稿 ${count} 份`;
  }
  return lang === "en"
    ? `${count} paper${count === 1 ? "" : "s"} ranked`
    : lang === "zh-HK"
      ? `已排序 ${count} 篇文獻`
      : `已排序 ${count} 篇文献`;
}

export function fmtRoundPillLabel(
  lang: UiLang,
  roundLabel: string,
  statusLabel: string,
  tone: string,
  changeCount: number,
): string {
  const localRound = localizeKnownText(lang, roundLabel);
  if (statusLabel === "Approved (earlier draft)") {
    return lang === "zh-HK"
      ? `${localRound}（已通過較早草稿）`
      : lang === "zh-CN"
        ? `${localRound}（已通过较早草稿）`
        : `${roundLabel} (Approved earlier draft)`;
  }
  if (tone === "ok") {
    return lang === "zh-HK"
      ? `${localRound}（已通過 ✓）`
      : lang === "zh-CN"
        ? `${localRound}（已通过 ✓）`
        : `${roundLabel} (Approved ✓)`;
  }
  if (changeCount > 0) {
    return lang === "zh-HK"
      ? `${localRound}（${changeCount} 項修改）`
      : lang === "zh-CN"
        ? `${localRound}（${changeCount} 项修改）`
        : `${roundLabel} (${changeCount} change${changeCount === 1 ? "" : "s"})`;
  }
  return lang === "zh-HK"
    ? `${localRound}（需要修改）`
    : lang === "zh-CN"
      ? `${localRound}（需要修改）`
      : `${roundLabel} (Changes needed)`;
}

export function fmtOpenWordAria(lang: UiLang, filename: string): string {
  if (lang === "zh-HK") {
    return `開啟 Word 檔 ${filename}`;
  }
  if (lang === "zh-CN") {
    return `打开 Word 文件 ${filename}`;
  }
  return `Open Word file ${filename}`;
}

export function fmtWsMetaSummary(
  lang: UiLang,
  pointCount: number,
  targetWords: number | null,
): string {
  const formattedWords = targetWords ? targetWords.toLocaleString("en-US") : "";
  if (lang === "zh-HK") {
    return targetWords ? `${pointCount} 個要點，約 ${formattedWords} 字詞` : `${pointCount} 個要點`;
  }
  if (lang === "zh-CN") {
    return targetWords ? `${pointCount} 个要点，约 ${formattedWords} 字词` : `${pointCount} 个要点`;
  }
  const ptLabel = `${pointCount} point${pointCount === 1 ? "" : "s"}`;
  return targetWords ? `${ptLabel}, ~${formattedWords}-word essay` : ptLabel;
}

export function fmtWsTargetWords(lang: UiLang, words: number): string {
  const formatted = words.toLocaleString("en-US");
  if (lang === "zh-HK") {
    return `約 ${formatted} 字詞`;
  }
  if (lang === "zh-CN") {
    return `约 ${formatted} 字词`;
  }
  return `~${formatted} words`;
}

export function fmtWsWordCount(lang: UiLang, words: number): string {
  if (lang === "zh-HK") {
    return `${words} 字詞`;
  }
  if (lang === "zh-CN") {
    return `${words} 字词`;
  }
  return `${words} word${words === 1 ? "" : "s"}`;
}

export function fmtWsNoteAria(lang: UiLang, heading: string): string {
  return t(lang, "ws.noteAria").replace("{heading}", heading);
}

export function fmtWsHandoffMessage(lang: UiLang, kind: "saved" | "skipped", essayId: string): string {
  const key = kind === "saved" ? "ws.handoffSavedMsg" : "ws.handoffSkippedMsg";
  return t(lang, key).replace("{id}", essayId);
}

export function fmtDraftWordRatio(lang: UiLang, sectionWords: number, totalWords: number): string {
  const sFmt = sectionWords.toLocaleString("en-US");
  const tFmt = totalWords.toLocaleString("en-US");
  if (lang === "zh-HK") {
    return `${sFmt} / ${tFmt} 字詞`;
  }
  if (lang === "zh-CN") {
    return `${sFmt} / ${tFmt} 字词`;
  }
  return `${sFmt} / ${tFmt} words`;
}

export function fmtDraftLocation(
  lang: UiLang,
  sectionIndex: number,
  paragraphIndex: number,
  sentenceIndex: number,
): string {
  if (lang === "zh-HK") {
    return `第 ${sectionIndex} 節，第 ${paragraphIndex} 段，第 ${sentenceIndex} 句`;
  }
  if (lang === "zh-CN") {
    return `第 ${sectionIndex} 节，第 ${paragraphIndex} 段，第 ${sentenceIndex} 句`;
  }
  return `Section ${sectionIndex}, P${paragraphIndex}, Sentence ${sentenceIndex}`;
}

export function fmtDraftParagraphLocation(
  lang: UiLang,
  sectionIndex: number,
  paragraphIndex: number,
): string {
  if (lang === "zh-HK") {
    return `第 ${sectionIndex} 節，第 ${paragraphIndex} 段`;
  }
  if (lang === "zh-CN") {
    return `第 ${sectionIndex} 节，第 ${paragraphIndex} 段`;
  }
  return `Section ${sectionIndex}, Paragraph ${paragraphIndex}`;
}

export function fmtDraftMatchesStatus(lang: UiLang, count: number): string {
  if (lang === "zh-HK") {
    return `找到 ${count} 個符合條件的句子`;
  }
  if (lang === "zh-CN") {
    return `找到 ${count} 个符合条件的句子`;
  }
  return `${count} matching sentence${count === 1 ? "" : "s"}`;
}

export function fmtDraftEditingHeading(lang: UiLang, heading: string): string {
  if (lang === "zh-HK") {
    return `正在編輯：${heading}`;
  }
  if (lang === "zh-CN") {
    return `正在编辑：${heading}`;
  }
  return `Editing ${heading}`;
}

export function fmtDraftCiteGuardAsk(lang: UiLang, essayId: string): string {
  if (lang === "zh-HK") {
    return `我在編輯論文 ${essayId} 的以下章節時更改了已核實的引用，請幫我調整內文並保留正確引用。`;
  }
  if (lang === "zh-CN") {
    return `我在编辑论文 ${essayId} 的以下章节时更改了已核实的引用，请帮我调整正文并保留正确引用。`;
  }
  return `While editing the following section in essay ${essayId}, a verified citation was changed. Please help me update this section while keeping verified citations intact.`;
}

export function fmtSourceCitedUses(lang: UiLang, count: number): string {
  if (count <= 0) {
    return t(lang, "filter.cited");
  }
  if (lang === "zh-HK") {
    return `已引用（${count} 處）`;
  }
  if (lang === "zh-CN") {
    return `已引用（${count} 处）`;
  }
  return `Cited (${count} use${count === 1 ? "" : "s"})`;
}

export function fmtProofVerifiedOnPage(lang: UiLang, page: string): string {
  if (lang === "zh-HK") {
    return `已核實（第 ${page} 頁）`;
  }
  if (lang === "zh-CN") {
    return `已核实（第 ${page} 页）`;
  }
  return `Verified on p. ${page}`;
}

export function fmtOpenPdfAtPage(lang: UiLang, page: string): string {
  if (lang === "zh-HK") {
    return `開啟 PDF 第 ${page} 頁`;
  }
  if (lang === "zh-CN") {
    return `打开 PDF 第 ${page} 页`;
  }
  return `Open PDF at p. ${page}`;
}

export function fmtWsSavedAgo(lang: UiLang, minutes: number): string {
  if (minutes < 1) {
    return t(lang, "ws.statusSavedJustNow");
  }
  if (lang === "zh-HK") {
    return `${minutes} 分鐘前已儲存`;
  }
  if (lang === "zh-CN") {
    return `${minutes} 分钟前已保存`;
  }
  return `Saved ${minutes} min ago`;
}

export function fmtWsWordHandoff(
  lang: UiLang,
  action: "open" | "import",
  essayId: string,
): string {
  if (action === "open") {
    if (lang === "zh-HK") {
      return `請為論文 ${essayId} 匯出寫作表 Word 檔並開啟。`;
    }
    if (lang === "zh-CN") {
      return `请为论文 ${essayId} 导出写作表 Word 文件并打开。`;
    }
    return `Export my writing sheet for ${essayId} to Word and open it.`;
  }
  if (lang === "zh-HK") {
    return `請為論文 ${essayId} 從我編輯好的 Word 檔匯入寫作表筆記。`;
  }
  if (lang === "zh-CN") {
    return `请为论文 ${essayId} 从我编辑好的 Word 文件导入写作表笔记。`;
  }
  return `Import my edited Word writing sheet for ${essayId}.`;
}

export function fmtDraftAskPrompt(
  lang: UiLang,
  essayId: string,
  sectionIndex: number,
  _sectionHeading: string,
  paragraphIndex: number,
  sentenceIndex: number,
  scope: "sentence" | "paragraph" | "section",
  instruction: string,
): string {
  const clean = instruction.replace(/[\r\n\t]+/g, " ").trim();
  if (lang === "zh-HK") {
    const target =
      scope === "sentence"
        ? `第 ${sectionIndex} 節第 ${paragraphIndex} 段第 ${sentenceIndex} 句`
        : scope === "paragraph"
          ? `第 ${sectionIndex} 節第 ${paragraphIndex} 段`
          : `第 ${sectionIndex} 節整節`;
    return `請更新論文 ${essayId} 的${target}：${clean}（請保留原有引用）。`;
  }
  if (lang === "zh-CN") {
    const target =
      scope === "sentence"
        ? `第 ${sectionIndex} 节第 ${paragraphIndex} 段第 ${sentenceIndex} 句`
        : scope === "paragraph"
          ? `第 ${sectionIndex} 节第 ${paragraphIndex} 段`
          : `第 ${sectionIndex} 节整节`;
    return `请更新论文 ${essayId} 的${target}：${clean}（请保留原有引用）。`;
  }
  const target =
    scope === "sentence"
      ? `Section ${sectionIndex}, Paragraph ${paragraphIndex}, Sentence ${sentenceIndex}`
      : scope === "paragraph"
        ? `Section ${sectionIndex}, Paragraph ${paragraphIndex}`
        : `Section ${sectionIndex}`;
  const punctuated = /[.!?]$/.test(clean) ? clean : `${clean}.`;
  return `In essay ${essayId}, please update ${target}: ${punctuated} Keep the existing citations intact.`;
}

export function fmtDraftReviewRequest(lang: UiLang, essayId: string): string {
  if (lang === "zh-HK") {
    return `請為論文 ${essayId} 運行獨立 AI 審閱。`;
  }
  if (lang === "zh-CN") {
    return `请为论文 ${essayId} 运行独立 AI 审阅。`;
  }
  return `Please run the independent AI review on essay ${essayId}.`;
}

export function fmtDraftExportRequest(lang: UiLang, essayId: string): string {
  if (lang === "zh-HK") {
    return `審閱已完成，請準備論文 ${essayId} 的確認並匯出 Word 檔。`;
  }
  if (lang === "zh-CN") {
    return `审阅已完成，请准备论文 ${essayId} 的确认并导出 Word 文件。`;
  }
  return `The AI review is clear. Please open the final approval prompt for essay ${essayId} and export the Word deliverables.`;
}

export function fmtContinueFromLabel(lang: UiLang, versionLabel: string): string {
  return t(lang, "version.continueFrom").replace("{v}", versionLabel);
}

export function fmtViewingReadOnlyStrip(
  lang: UiLang,
  versionLabel: string,
  statusLabel: string,
): string {
  if (lang === "zh-HK") {
    return `正在檢視 ${versionLabel} — ${statusLabel}（唯讀）`;
  }
  if (lang === "zh-CN") {
    return `正在查看 ${versionLabel} — ${statusLabel}（只读）`;
  }
  return `Viewing ${versionLabel} — ${statusLabel}, read-only`;
}

export function fmtContinueVersionChat(
  lang: UiLang,
  moduleName: string,
  versionLabel: string,
): string {
  if (lang === "zh-HK") {
    return `請從 ${versionLabel} 為 ${moduleName} 建立新版本。`;
  }
  if (lang === "zh-CN") {
    return `请从 ${versionLabel} 为 ${moduleName} 新建版本。`;
  }
  return `Start a new version of ${moduleName} from ${versionLabel}.`;
}

export function fmtStartNewVersionChat(
  lang: UiLang,
  moduleName: string,
  currentLabel: string,
): string {
  if (lang === "zh-HK") {
    return `請從 ${currentLabel} 為 ${moduleName} 建立新版本，並詢問我要繼續修訂、上傳已編輯的 Word 檔，還是重新開始。`;
  }
  if (lang === "zh-CN") {
    return `请从 ${currentLabel} 为 ${moduleName} 新建版本，并询问我要继续修订、上传已编辑的 Word 文件，还是重新开始。`;
  }
  return `Start a new version of ${moduleName} from ${currentLabel}. Ask me whether to continue, upload an edited Word file, or start fresh.`;
}

export function fmtCompareVersionsChat(
  lang: UiLang,
  moduleName: string,
  vA: string,
  vB: string,
): string {
  if (lang === "zh-HK") {
    return `請為 ${moduleName} 建立 ${vA} 與 ${vB} 的 Word 修訂追蹤比較檔。`;
  }
  if (lang === "zh-CN") {
    return `请为 ${moduleName} 生成 ${vA} 与 ${vB} 的 Word 修订追踪比较文件。`;
  }
  return `Create a Word Track Changes comparison of ${moduleName} ${vA} vs ${vB}.`;
}

export function fmtReviewerMetaLine(lang: UiLang, draftNumber: number | null): string {
  if (draftNumber !== null) {
    if (lang === "zh-HK") {
      return `唯讀，已查核草稿 ${draftNumber}`;
    }
    if (lang === "zh-CN") {
      return `只读，已核查草稿 ${draftNumber}`;
    }
    return `Read-only, checked Draft ${draftNumber}`;
  }
  return t(lang, "badge.readOnly");
}

export function fmtClaimCheckDisclosure(
  lang: UiLang,
  totalCount: number,
  needsRevisionCount: number,
): string {
  if (lang === "zh-HK") {
    const base = `逐項論點查核（${totalCount} 項論點）`;
    return needsRevisionCount > 0 ? `${base}，需修訂 ${needsRevisionCount} 項` : base;
  }
  if (lang === "zh-CN") {
    const base = `逐项论点核查（${totalCount} 项论点）`;
    return needsRevisionCount > 0 ? `${base}，需修订 ${needsRevisionCount} 项` : base;
  }
  const base = `Claim-by-claim check (${totalCount} claim${totalCount === 1 ? "" : "s"})`;
  return needsRevisionCount > 0 ? `${base}, ${needsRevisionCount} needs revision` : base;
}

export function fmtFinalWordNotReady(lang: UiLang, changeCount: number): string {
  if (changeCount > 0) {
    if (lang === "zh-HK") {
      return `尚未就緒：請先處理 ${changeCount} 項修改`;
    }
    if (lang === "zh-CN") {
      return `尚未就绪：请先处理 ${changeCount} 项修改`;
    }
    return `Not ready: resolve ${changeCount} change${changeCount === 1 ? "" : "s"} first`;
  }
  return t(lang, "stepper.notReadyGeneric");
}

const CITATION_FIELD_LABELS: Record<string, LangTuple> = {
  authors: ["authors", "作者", "作者"],
  editors: ["editors", "編者", "编者"],
  translators: ["translators", "譯者", "译者"],
  descriptors: ["descriptors", "說明", "说明"],
  year: ["year", "年份", "年份"],
  title: ["title", "標題", "标题"],
  translated_title: ["translated title", "譯題", "译题"],
  container_title: ["journal or source title", "期刊或來源名稱", "期刊或来源名称"],
  collection_title: ["collection title", "叢書或合集名稱", "丛书或合集名称"],
  volume: ["volume", "卷號", "卷号"],
  issue: ["issue", "期號", "期号"],
  pages: ["pages", "頁碼", "页码"],
  article_number: ["article number", "文章編號", "文章编号"],
  edition: ["edition", "版次", "版次"],
  publisher: ["publisher", "出版社", "出版社"],
  publisher_place: ["place of publication", "出版地", "出版地"],
  institution: ["institution", "機構", "机构"],
  genre: ["type", "類型", "类型"],
  report_number: ["report number", "報告編號", "报告编号"],
  conference_name: ["conference name", "會議名稱", "会议名称"],
  conference_location: ["conference location", "會議地點", "会议地点"],
  conference_date: ["conference date", "會議日期", "会议日期"],
  version: ["version", "版本", "版本"],
  archive: ["archive", "典藏機構", "典藏机构"],
  archive_id: ["archive ID", "典藏編號", "典藏编号"],
  handle: ["handle", "識別碼", "识别码"],
  jurisdiction: ["jurisdiction", "司法管轄區", "司法管辖区"],
  court: ["court", "法院", "法院"],
  legal_citation: ["legal citation", "法律引註", "法律引注"],
  ctr_section: ["source type rule", "來源類型規則", "来源类型规则"],
  original_language: ["original language", "原文語言", "原文语言"],
  reprint_note: ["reprint note", "重印說明", "重印说明"],
  medium: ["medium", "載體", "载体"],
  recipient: ["recipient", "收件人", "收件人"],
  description: ["description", "說明", "说明"],
  doi: ["DOI", "DOI", "DOI"],
  url: ["URL", "網址", "网址"],
  accessed_date: ["access date", "檢索日期", "访问日期"],
};

export function localizeCiteOrigin(lang: UiLang, origin: string): string {
  const key = origin.trim().toLowerCase();
  if (key === "crossref") {
    return t(lang, "cite.origin.crossref");
  }
  if (key === "openalex") {
    return t(lang, "cite.origin.openalex");
  }
  if (key === "pdf") {
    return t(lang, "cite.origin.pdf");
  }
  if (key === "user_entered") {
    return t(lang, "cite.origin.userEntered");
  }
  if (key === "unverified") {
    return t(lang, "cite.origin.unverified");
  }
  return "";
}

export function localizeCitationField(lang: UiLang, field: string): string {
  const key = field.trim().toLowerCase();
  if (!key) {
    return "";
  }
  if (hasKey(CITATION_FIELD_LABELS, key)) {
    return pick(lang, CITATION_FIELD_LABELS[key]);
  }
  return key.replace(/[_-]+/g, " ");
}

type ListFormatCtor = new (
  locales?: string | string[],
  options?: { type?: "conjunction" | "disjunction" | "unit" },
) => { format: (list: Iterable<string>) => string };

export function fmtCiteMissingFields(lang: UiLang, fields: string[]): string {
  const labels = fields.map((f) => localizeCitationField(lang, f)).filter(Boolean);
  if (labels.length === 0) {
    return "";
  }
  const listFmtCtor = (
    typeof Intl !== "undefined" ? (Intl as { ListFormat?: ListFormatCtor }).ListFormat : undefined
  );
  const formatted =
    typeof listFmtCtor === "function"
      ? new listFmtCtor(lang, { type: "conjunction" }).format(labels)
      : labels.join(", ");
  return t(lang, "cite.needsInput.missing").replace("{fields}", formatted);
}

export function fmtCiteUnsupportedTitle(lang: UiLang, styleLabel: string): string {
  return t(lang, "cite.refused.unsupportedTitle").replace("{style}", styleLabel);
}

export function fmtCiteMoreIssues(lang: UiLang, count: number): string {
  return t(lang, "cite.moreIssues").replace("{count}", String(count));
}

export function fmtManualCount(lang: UiLang, count: number, max: number): string {
  const loc = lang === "en" ? "en-US" : lang;
  return t(lang, "manual.count")
    .replace("{n}", count.toLocaleString(loc))
    .replace("{max}", max.toLocaleString(loc));
}

export function fmtManualTooLong(lang: UiLang, max: number): string {
  const loc = lang === "en" ? "en-US" : lang;
  return t(lang, "manual.tooLong").replace("{max}", max.toLocaleString(loc));
}

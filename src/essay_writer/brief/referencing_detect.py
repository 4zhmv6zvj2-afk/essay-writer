"""Referencing-style detection, reading-list filtering, and style notices for briefs."""

from __future__ import annotations

import re
from typing import Any

from essay_writer.citations.camp_cite_adapter import style_display_name
from essay_writer.citations.writer_markers import is_reference_line

_LB = r"(?<![A-Za-z0-9_])"
_RB = r"(?![A-Za-z0-9_])"
_FW_DIGIT_TRANS = str.maketrans("０１２３４５６７８９", "0123456789")
_FW_ALNUM_TRANS = str.maketrans(
    "ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ"
    "ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ"
    "０１２３４５６７８９",
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789",
)
_CN_ED_INNER = r"第?\s*+(?:[1-9１-９][0-9０-９]?|[一二三四五六七八九十]{1,3})\s*+版"
_EN_ED_INNER = r"(?:[1-9]|1\d)(?:st|nd|rd|th)?(?:\s*+ed(?:ition)?\.?)?"
_CN_ED_RE = re.compile(r"([1-9１-９][0-9０-９]?|[一二三四五六七八九十]{1,3})\s*+版")
_CN_STYLE_SUFFIX = (
    r"(?:引用標準|引用标准|引文標準|引文标准|參考標準|参考标准|標準引用|标准引用|"
    r"格式|體例|体例|風格|风格|引用|引文|參考文獻|参考文献|參考|参考)"
)
_CN_ED_TAIL = rf"(?:{_CN_ED_INNER}|[(（]\s*+{_CN_ED_INNER}\s*+[)）])"
_PARENS_ED_TAIL = rf"[(（]\s*+{_EN_ED_INNER}\s*+[)）]"
_CN_NUMERALS: dict[str, int] = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

_REF_SENTENCE_BREAK = re.compile(
    r"(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bed\.)(?<!\beds\.)(?<!\bvol\.)(?<!\bno\.)(?<!\bvs\.)(?<!\betc\.)"
    r"(?:(?<=[.!?])\s+|(?<=[。！？])\s*+(?![。！？]|$))"
)
_IGNORED_REF_SECTION_HEADING = re.compile(
    r"(?i)^[ \t]*(?:#{1,6}[ \t]++|[-*+•][ \t]++)?(?:\*\*|__)?(?:\d+(?:\.\d+)*[.)]?[ \t]++)?"
    r"(?:references|reference\s++list|list\s++of\s++references|bibliography|works\s++cited|"
    r"(?:recommended|further|essential|core|suggested|indicative|key|additional|set|prescribed|course|required)\s++"
    r"(?:readings?|texts?|sources?|bibliography)|"
    r"reading\s++list|sample\s++references?|"
    r"參考文獻|参考文献|參考書目|参考书目|閱讀書目|阅读书目|指定閱讀|指定阅读)"
    r"(?:\*\*|__)?[ \t]*+[:：]?[ \t]*+$"
)
_RESUME_BRIEF_SECTION_HEADING = re.compile(
    r"(?i)^[ \t]*(?:"
    r"#{1,6}[ \t]++\S"
    r"|\*\*[A-Z][^*\n]{1,80}\*\*[ \t]*+:?[ \t]*+$"
    r"|__[A-Z][^_\n]{1,80}__[ \t]*+:?[ \t]*+$"
    r"|(?:\d+(?:\.\d+)*[.)][ \t]++)?(?:marking\s++(?:criteria|rubric|scheme|guide)|"
    r"assessment\s++(?:criteria|brief|task|details?|requirements?)|"
    r"referencing(?:\s++(?:style|requirements?|guidelines?|guide))?|"
    r"submission(?:\s++(?:details?|requirements?|guidelines?))?|"
    r"word\s++(?:count|limit)|grading\s++(?:criteria|rubric)|rubric|appendix|"
    r"general\s++instructions?|formatting(?:\s++requirements?)?|"
    r"評分準則|评分准则|評分標準|评分标准|評核準則|评核准则|評核標準|评核标准|"
    r"評核要求|评核要求|功課要求|功课要求|作業要求|作业要求|提交要求|格式要求|"
    r"字數要求|字数要求|注意事項|注意事项|論文要求|论文要求|報告要求|报告要求|"
    r"寫作指引|写作指引|評分細則|评分细则|題目|题目)[ \t]*+[:：]?[ \t]*+$"
    r")"
)
_RESUME_DIRECTIVE_LINE = re.compile(
    r"(?i)^[ \t]*+(?:[-*•·]\s*+|\d+[.)、]\s*+)?(?:please\s++(?:use|follow|adopt)|"
    r"all\s++(?:essays|citations|references)\s++must|"
    r"(?:請|请)(?:使用|採用|采用|遵循|依照|按照)|(?:本課程|本课程|本功課|本功课|必須|必须)(?:須|须)?(?:使用|採用|采用|遵循))"
)
_HARVARD_NON_REF_MOD = (
    r"(?!(?:referencing|style|system|format|citations?|method|guide|"
    rf"at|in|for|on|to|with|by|from|and|or|is|are|must|should|will|was|were|the|this|that|your){_RB})"
    r"[a-z]++"
)
_HARVARD_NON_REF = re.compile(
    rf"(?i)(?:{_LB}harvard\s++(?:"
    rf"(?:{_HARVARD_NON_REF_MOD}\s++){{0,3}}"
    r"(?:review|journal|press|school|university|institute|center|centre|college|library|publishing|case\s++stud(?:y|ies))"
    rf"|business|law|medical|kennedy|divinity|graduate"
    rf"){_RB}"
    r"|哈佛\s*+(?:的\s*+)?(?:大學|大学|商學院|商学院|法學院|法学院|醫學院|医学院|商業評論|商业评论|"
    r"出版社|圖書館|图书馆|肯尼迪學院|肯尼迪学院|案例|個案|个案|模式|框架|為例|为例|"
    r"教授|學生|学生|校友|研究|課程|课程|歷史|历史|校園|校园|"
    r"資料|资料|數據|数据|觀點|观点|理論|理论|書|书|著作|論文|论文|學者|学者|報告|报告|文章))"
)
_HARVARD_PHRASE = re.compile(
    rf"(?i)(?:{_LB}(?:"
    r"(?P<explicit_ctr>"
    rf"(?:plymouth\s++)?cite\s++them\s++right(?:[\s-]++harvard{_RB}|\s*+\(\s*+harvard\s*+\)|{_RB})"
    r"|harvard(?:\s++(?:referencing|style|system))?\s*+\(\s*+cite\s++them\s++right(?:\s*+,\s*+uk)?\s*+\)"
    r"|harvard[\s-]++cite\s++them\s++right"
    r"|(?:ctr|uk|british)[\s-]++harvard"
    r"|harvard[\s-]++(?:ctr|uk)"
    r"|harvard(?:\s++(?:referencing|style|system))?\s*+\(\s*+(?:ctr|uk)\s*+\)"
    r")"
    r"|(?P<explicit_au>"
    r"(?:australian|au|agps|unsw|uts)(?:\s*+\(\s*+(?:australian|au|agps|unsw|uts)\s*+\))?[\s-]++harvard"
    r"|harvard(?:\s++(?:referencing|style|system))?\s*+\(\s*+(?:australian(?:\s*+/\s*+unsw)?|au|agps|unsw|uts)\s*+\)"
    r"|harvard[\s-]++(?:australian|agps|unsw|uts)"
    rf"|agps[\s-]++(?:6th(?:\s++ed(?:ition)?{_RB}\.?)?|style\s++manual)"
    r"|australian\s++government\s++style\s++manual"
    r")"
    r"|(?P<bare>harvard)"
    rf"){_RB}"
    r"|(?P<explicit_ctr_cn>哈佛\s*+[(（]\s*+(?:英國|英国|ctr|uk|cite\s++them\s++right)\s*+[)）])"
    r"|(?P<explicit_au_cn>(?:澳洲|澳大利亞|澳大利亚|新南威爾士|新南威尔士|新南威爾斯|新南威尔斯)(?:\s*+(?:大學|大学))?\s*+哈佛"
    r"|哈佛\s*+[(（]\s*+(?:澳洲|澳大利亞|澳大利亚|新南威爾士|新南威尔士|unsw|au|australian)\s*+[)）])"
    r"|(?P<bare_cn>哈佛))"
)
_AU_UNI_NAME_BODY = (
    rf"{_LB}(?:"
    r"university\s++of\s++new\s++south\s++wales"
    r"|unsw(?:\s++sydney)?"
    r"|university\s++of\s++sydney"
    r"|university\s++of\s++queensland"
    r"|rmit\s++university"
    r"|swinburne\s++university(?:\s++of\s++technology)?"
    r"|university\s++of\s++south\s++australia"
    r"|university\s++of\s++adelaide"
    r"|university\s++of\s++western\s++australia"
    r"|flinders\s++university"
    r"|monash\s++university"
    r"|australian\s++national\s++university"
    rf"){_RB}(?!\s++(?:press|publishing|epress|books){_RB})"
)
_AU_UNI_NAME_CUE = re.compile(rf"(?i){_AU_UNI_NAME_BODY}")
_AU_UNI_STYLE_ADJACENT = re.compile(
    rf"(?i){_AU_UNI_NAME_BODY}\s++(?:harvard|referencing|citation|style){_RB}"
)
_AU_EDU_DOMAIN_CUE = re.compile(rf"(?i)(?<![a-z0-9.-])(?:[a-z0-9-]++\.){{1,16}}edu\.au{_RB}")
_EXCLUDED_AU_EDU_DOMAINS = (
    "deakin.edu.au",
    "unimelb.edu.au",
    "melbourne.edu.au",
    "curtin.edu.au",
    "uts.edu.au",
)
_UK_HK_DOMAIN_CUE = re.compile(
    rf"(?i)(?<![a-z0-9.-])(?:[a-z0-9-]++\.){{1,16}}(?:ac\.uk|edu\.hk){_RB}"
)
_UK_HK_UNI_CUE = re.compile(
    rf"(?i)(?:{_LB}(?:"
    r"hku|cuhk|hkust|polyu|cityu|hkbu|eduhk"
    r"|university\s++of\s++hong\s++kong"
    r"|chinese\s++university\s++of\s++hong\s++kong"
    r"|hong\s++kong\s++university\s++of\s++science\s++and\s++technology"
    r"|hong\s++kong\s++polytechnic\s++university"
    r"|city\s++university\s++of\s++hong\s++kong"
    r"|hong\s++kong\s++baptist\s++university"
    r"|lingnan\s++university"
    r"|ucl|lse|kcl|soas"
    r"|imperial\s++college(?:\s++london)?"
    r"|king['’]s\s++college\s++london"
    r"|london\s++school\s++of\s++economics"
    r"|university\s++college\s++london"
    r"|university\s++of\s++(?:manchester|oxford|cambridge|edinburgh|bristol|warwick|"
    r"birmingham|leeds|sheffield|nottingham|liverpool|glasgow|southampton|exeter|"
    r"york|durham|bath|leicester|sussex|surrey|reading|plymouth|cardiff|st\s++andrews|"
    r"aberdeen|strathclyde|east\s++anglia|kent|essex|lancaster|loughborough)"
    r"|(?:manchester|oxford|cambridge|edinburgh|bristol|warwick|birmingham|leeds|"
    r"sheffield|nottingham|liverpool|glasgow|cardiff|plymouth|newcastle|durham|bath|"
    r"exeter|york|coventry|kingston|middlesex|westminster|greenwich|salford|"
    r"de\s++montfort|bournemouth|portsmouth|swansea|ulster)\s++university"
    r"|university\s++of\s++the\s++west\s++of\s++england"
    r"|open\s++university"
    rf"){_RB}(?!\s++(?:press|publishing|books){_RB})"
    r"|(?:香港大學|香港大学|香港中文大學|香港中文大学|香港科技大學|香港科技大学|"
    r"香港理工大學|香港理工大学|香港城市大學|香港城市大学|香港浸會大學|香港浸会大学|"
    r"嶺南大學|岭南大学|香港教育大學|香港教育大学|香港都會大學|香港都会大学)(?!出版社))"
)
_PROSE_TOPIC_GUARD = re.compile(
    r"(?i)(?:^[ \t]*(?:question|prompt|topic|case\s++study|scenario|background|task)\s*+:|"
    r"\b(?:published\s++by|study\s++at|studies\s++at|"
    r"research(?:ers)?\s++(?:at|by|from|conducted\s++at)|conducted\s++at|case\s++study|"
    r"critically\s++(?:evaluate|analys(?:e|es|ed|ing)|analyz(?:e|es|ed|ing)|examine|assess|discuss|review)|"
    r"evaluate\s++research|examined|investigated|found\s++that|reported\s++by|according\s++to|"
    r"compare|discuss|analys(?:e|es|ed|ing)|analyz(?:e|es|ed|ing)|evaluate|examine|explain|"
    r"describe|explore|investigate|assess|outline|using\s++data\s++from|data\s++from|"
    r"in\s++your\s++(?:answer|essay|report|response|discussion|analysis)|"
    r"to\s++answer\s++the\s++question|role\s++of)\b)"
)
_AU_REF_RUBRIC_CONTEXT = re.compile(
    rf"(?i)(?:{_LB}(?:referenc(?:e|es|ing)|cit(?:e|ed|ing|ation|ations)|bibliograph(?:y|ies)|"
    r"harvard|rubric|marking\s++(?:criteria|guide|rubric|scheme)|style\s++guide|"
    rf"library(?:\s++guide)?|libguides?){_RB}"
    r"|參考文獻|参考文献|引用|引文|參考資料|参考资料|引用格式|引文格式|參考文獻格式|参考文献格式|"
    r"書目格式|书目格式|體例|体例|評分準則|评分准则|評核準則|评核准则|引用指引|參考指引|参考指引|評分指引|评分指引)"
)
_INSTITUTION_META_LABEL = re.compile(
    r"(?i)^[ \t]*+(?:\|[ \t]*+)?(?:institution|university|faculty|school|department|college|"
    r"course|unit|module|subject|campus|programme|program|guide|library|website|url)[ \t]*+(?::|\|)"
)
_COVER_HEADER_CUE = re.compile(
    r"(?i)\b(?:faculty|school\s++of|(?:business|law|medical|graduate)\s++school|"
    r"department\s++of|cricos(?:\s++provider)?|assessment\s++(?:brief|rubric|criteria|task)|"
    r"assignment\s++brief|module\s++brief|course\s++(?:guide|assessment|outline|brief)|"
    r"unit\s++(?:guide|outline)|subject\s++(?:guide|outline)|marking\s++criteria|handbook|syllabus)\b"
)
_REF_LINE_LABEL = re.compile(
    r"(?i)^[ \t]*+(?:\|[ \t]*+)?(?:"
    r"(?:referencing|reference|citation|citations|bibliography|style[ \t]++guide)"
    r"(?:[ \t]++(?:style|system|format|guide))?"
    r"|(?:引用|引文|參考文獻|参考文献|參考資料|参考资料)(?:格式|體例|体例|標準|标准|風格|风格|方式)?"
    r")[ \t]*+(?:[:：][ \t]*+(?:\|[ \t]*+)?|\|[ \t]*+)"
)
_HARVARD_CN_STYLE_CTX = re.compile(
    r"(?:引用格式|引文格式|參考文獻格式|参考文献格式|參考格式|参考格式|書目格式|书目格式|"
    r"哈佛\s*+(?:式\s*+)?(?:格式|體例|体例|風格|风格|引用|引文|參考文獻|参考文献))"
)
_HARVARD_CN_SUFFIX_ADJACENT = re.compile(
    r"(?<=\S)\s*+(?:式\s*+)?(?:格式|體例|体例|風格|风格|引用|引文|參考文獻|参考文献|標準|标准)"
)
_HARVARD_CN_LABEL_BEFORE = re.compile(
    r"(?:引用|引文|參考文獻|参考文献|參考|参考|書目|书目)(?:格式|體例|体例|風格|风格|標準|标准)?\s*+(?:為|为|是|[:：]|須用|须用|使用|採用|采用|用)\s*+$"
)
_SENTENCE_HAS_REF_STYLE_CTX = re.compile(
    rf"(?i)(?:{_LB}(?:apa|mla|ieee|chicago|vancouver|oscola|mhra|turabian|referencing|citations?){_RB}"
    r"|格式|體例|体例|引用|引文|參考文獻|参考文献)"
)
_HARVARD_CN_SHORT_VERB = re.compile(r"(?:改用|轉用|转用|用)\s*+$")
_HARVARD_BARE_CN_ANY_CUE = re.compile(
    rf"(?i)(?:{_LB}(?:use|using|follow(?:ing)?|adopt(?:ing)?|per|in|with){_RB}"
    r"|格式|體例|体例|風格|风格|引用|引文|參考|参考|書目|书目|標準|标准"
    r"|使用|採用|采用|遵循|依照|按照|跟從|跟从|用)"
)
_REF_CONTEXT_CUE = re.compile(
    rf"(?i)(?:{_LB}(?:referenc(?:e|es|ing)|cit(?:e|ed|ing|ation|ations)|bibliograph(?:y|ies)|"
    rf"in-text|reference\s+list|style\s+guide|footnotes?){_RB}"
    r"|引用|引文|參考文獻|参考文献|參考資料|参考资料|引用格式|引文格式|參考文獻格式|参考文献格式|書目格式|书目格式|體例|体例)"
)
_URL_RE = re.compile(r"(?i)https?://\S+")
_QUOTED_TITLE_RE = re.compile(
    r"(?:'[^'\n]{4,140}'|\"[^\"\n]{4,140}\"|‘[^’\n]{4,140}’|“[^”\n]{4,140}”)"
)
_QUOTED_READ_BEFORE = re.compile(
    r"(?i)\b(?:read|see|consult|review|refer\s+to|check|chapter|book|article|manual|textbook|paper)\s*$"
)
_QUOTED_CITE_AFTER = re.compile(r"^\s*\([^()\n]{2,60}\d{4}[^()\n]{0,20}\)")
_PURE_STYLE_QUOTE = re.compile(
    r"(?i)^(?:"
    r"(?:plymouth\s+)?cite\s+them\s+right(?:\s*\([^)]+\))?"
    r"|(?:cite\s+them\s+right|australian|au|agps|unsw|uts|uk|british|ctr)?\s*harvard(?:\s*\([^)]+\))?"
    rf"|apa(?:\s*+(?:\d+(?:st|nd|rd|th)?(?:\s*+ed(?:ition)?\.?)?|{_CN_ED_TAIL}|{_PARENS_ED_TAIL}))?"
    r"|chicago|mla(?:\s*\d+(?:th)?)?|ieee|vancouver|oscola|mhra|turabian|ama|bluebook|acs|asa|cse|aglc\d*|rsc|nlm"
    r")(?:\s+(?:referencing|style|system|format|citations?)){0,2}$"
)
_STYLE_NEGATION_EN_BODY = (
    rf"{_LB}(?:"
    r"not|no|never|unlike|without(?:\s++(?:using|following))?|"
    r"avoid(?:\s++(?:using|following|adopting))?|"
    r"(?:rather\s++than|instead\s++of)(?:\s++(?:using|following|applying|adopting))?|"
    r"(?:do|must|should|shall|may|will)\s++not(?:\s++(?:use|follow|adopt|apply|cite\s++in|format\s++in))?|"
    r"(?:don['’]t|mustn['’]t|shouldn['’]t|won['’]t|cannot|can['’]t)"
    r"(?:\s++(?:use|follow|adopt|apply|cite\s++in|format\s++in))?|"
    r"never\s++(?:use|follow|adopt|apply)"
    r")\s++(?:(?:e\.g\.|i\.e\.|for\s++example|such\s++as)\s*+)*+(?:the\s++)?"
)
_STYLE_NEGATION_EN = re.compile(rf"(?i){_STYLE_NEGATION_EN_BODY}$")
_STYLE_NEGATION = re.compile(
    rf"(?i)(?:{_STYLE_NEGATION_EN_BODY}"
    r"|(?:(?:請勿|请勿|切勿|不可|不要|不得|禁止|避免|而非|而不是|勿用|不用|唔好|唔准|唔準|"
    r"不接受|不允許|不允许|不能|不應|不应|毋須|毋须|無需|无需|無須|无须|並非|并非|"
    r"唔接受|唔可以|唔能|唔須|唔须|唔使|唔允許|唔允许|不容許|不容许|不被|不獲|不获)"
    r"(?:\s*+(?:使用|採用|采用|遵循|依照|按照|跟從|跟从|跟|用|接受|允許|允许|容許|容许))?"
    r"|(?:勿|咪)\s*+(?:使用|採用|采用|遵循|依照|按照|跟從|跟从|跟|用))"
    r"\s*+(?:(?:例如|如|the)\s*+)*+)$"
)
_COMPOUND_NEG_OPENER_EN_BODY = (
    rf"{_LB}(?:"
    r"(?:do|must|should|shall|may|will)\s++not\s++(?:use|follow|adopt|apply)|"
    r"(?:don['’]t|mustn['’]t|shouldn['’]t|won['’]t|cannot|can['’]t)\s++(?:use|follow|adopt|apply)|"
    r"never\s++(?:use|follow|adopt|apply)|"
    r"avoid(?:\s++(?:using|following|adopting))?|"
    r"not|neither|without(?:\s++(?:using|following))?|"
    r"(?:rather\s++than|instead\s++of)(?:\s++(?:using|following|applying|adopting))?|unlike"
    r")\s++"
)
_COMPOUND_NEG_OPENER_EN = re.compile(rf"(?i){_COMPOUND_NEG_OPENER_EN_BODY}")
_COMPOUND_NEG_OPENER = re.compile(
    rf"(?i)(?:{_COMPOUND_NEG_OPENER_EN_BODY}"
    r"|(?:(?:請勿|请勿|切勿|不可|不要|不得|禁止|避免|而非|而不是|勿用|不用|唔好|唔准|唔準|"
    r"不接受|不允許|不允许|不能|不應|不应|毋須|毋须|無需|无需|無須|无须|並非|并非|"
    r"唔接受|唔可以|唔能|唔須|唔须|唔使|唔允許|唔允许|不容許|不容许|不被|不獲|不获)"
    r"(?:\s*+(?:使用|採用|采用|遵循|依照|按照|跟從|跟从|跟|用|接受|允許|允许|容許|容许))?"
    r"|(?:勿|咪)\s*+(?:使用|採用|采用|遵循|依照|按照|跟從|跟从|跟|用))\s*+)"
)
_COMPOUND_NEG_LIST_TAIL = re.compile(
    rf"(?i)^(?:"
    rf"{_LB}(?:e\.g\.|i\.e\.|the|an|a|or|nor|and|referencing|style|system|format|citations?|"
    r"edition|ed\.?|\d++(?:st|nd|rd|th)?|cite|them|right|australian|au|agps|unsw|uts|uk|british|ctr|"
    rf"harvard|apa|chicago|mla|ieee|vancouver|oscola|mhra|turabian|ama|bluebook|acs|asa|cse|aglc\d*+|rsc|nlm){_RB}"
    r"|[0-9０-９一二三四五六七八九十]{1,3}|格式|體例|体例|風格|风格|標準|标准|方式|參考|参考|引用|引文|版|第|及|或|和|與|与|、|，"
    r"|[,/\s()（）\-]++"
    r")++$"
)
_STYLE_TRAILING_NEGATION = re.compile(
    r"(?i)(?<=\S)(?:\s*+\([^()\n]{1,40}\))?"
    r"(?:\s++(?:[1-9]|1\d)(?:st|nd|rd|th)(?:\s++ed(?:ition)?\.?)?)?"
    r"(?:\s++(?:referencing|style|system|format|citations?)){0,2}"
    r"\s++(?:"
    r"(?:is|are|will\s++be)\s++(?:prohibited|forbidden|disallowed|unacceptable|rejected|banned)|"
    r"(?:(?:is|are)\s++(?:not|never)|(?:must|should|will|shall)\s++not\s++be)\s++"
    r"(?:accepted|acceptable|allowed|permitted|used|required|appropriate|valid)"
    rf"){_RB}"
)
_STYLE_TRAILING_NEGATION_CN = re.compile(
    r"(?<=\S)(?:\s*+[(（][^()（）\n]{1,40}[)）])?"
    rf"(?:\s*+(?:(?:[1-9]|1\d)(?:st|nd|rd|th)(?:\s++ed(?:ition)?\.?)?|{_CN_ED_INNER}))?"
    r"(?:\s*+(?:格式|體例|体例|風格|风格|標準|标准|引用|引文|參考文獻|参考文献|方式)){0,2}"
    r"(?:\s*+(?:並|并|亦|也|均|都|一概|一律))?"
    r"\s*+(?:"
    r"(?:毋須|毋须|無需|无需|無須|无须|並非|并非|唔須|唔须|唔使)"
    r"(?:\s*+(?:使用|採用|采用|遵循|依照|按照|跟從|跟从|跟|用))?|"
    r"不可以使用|不可使用|不可以用|不可用|不得使用|不得用|不應使用|不应使用|不應用|不应用|"
    r"不能使用|不能用|不可採用|不可采用|不得採用|不得采用|不應採用|不应采用|不能採用|不能采用|"
    r"唔可以使用|唔可以用|唔可以|唔用得|唔準用|唔准用|唔好|唔接受|唔獲接受|唔获接受|唔被接受|"
    r"唔允許|唔允许|唔容許|唔容许|唔得|"
    r"不被接受|不獲接受|不获接受|不接受|不被允許|不被允许|不獲允許|不获允许|不允許|不允许|"
    r"不被容許|不被容许|不獲容許|不获容许|不容許|不容许|不適用|不适用|不合用|無效|无效|禁止|"
    r"不可以(?=[。，,.;；!！?？\s]|$)|"
    r"不可(?=[。，,.;；!！?？\s]|$)|不得(?=[。，,.;；!！?？\s]|$)|"
    r"不應(?=[。，,.;；!！?？\s]|$)|不应(?=[。，,.;；!！?？\s]|$)|不能(?=[。，,.;；!！?？\s]|$)"
    r")"
)
_CN_NAMED_STYLE = re.compile(
    rf"(?P<cn_style>(?:美國心理學會|美国心理学会)"
    rf"(?:\s*+(?:{_CN_ED_TAIL}|{_PARENS_ED_TAIL}|(?:[1-9]|1\d)(?:st|nd|rd|th)(?:\s++ed(?:ition)?\.?)?))?"
    rf"|芝加哥"
    rf"(?:\s*+(?:{_CN_ED_TAIL}|{_PARENS_ED_TAIL}|(?:[1-9]|1\d)(?:st|nd|rd|th)(?:\s++ed(?:ition)?\.?)?))?)"
    rf"(?=\s*+{_CN_STYLE_SUFFIX})"
)
_STYLE_PREFIX_WINDOW = 96
_APA_EDITION_NUM_RE = re.compile(r"(?i)^apa\s*(\d+)(?:st|nd|rd|th)?$")
_OPT_TRAILING_PARENS_ED = rf"(?:\s*+[(（]\s*+(?:{_CN_ED_INNER}|{_EN_ED_INNER})\s*+[)）])?"
_UNAMBIGUOUS_STYLE = re.compile(
    rf"(?i){_LB}(?:"
    rf"(?P<apa_ed>APA\s*+(?:(?:[1-9]|1\d)(?:st|nd|rd|th)?(?:\s*+ed(?:ition)?\.?)?|{_CN_ED_TAIL}|{_PARENS_ED_TAIL}))"
    rf"|(?P<mla_ed>MLA\s*+(?:[7-9](?:th)?(?:\s*+ed(?:ition)?\.?)?|{_CN_ED_TAIL}|[(（]\s*+[7-9](?:th)?(?:\s*+ed(?:ition)?\.?)?\s*+[)）]))"
    rf"|(?P<oscola>(?:OSCOLA|MHRA|Turabian)(?:\s*+(?:\d++(?:st|nd|rd|th)(?:\s*+ed(?:ition)?\.?)?|{_CN_ED_TAIL}|{_PARENS_ED_TAIL}))?)"
    r"|(?P<named>(?:APA|MLA|IEEE|OSCOLA|MHRA|Turabian|AMA|Bluebook|ACS|ASA|CSE|AGLC\d*+|RSC|NLM)"
    rf"(?:\s*+(?:\d++(?:st|nd|rd|th)(?:\s*+ed(?:ition)?\.?)?|{_CN_ED_TAIL}|{_PARENS_ED_TAIL}))?)"
    rf"(?:(?:\s++|-)(?:style(?:\s++guide)?|footnote\s++style|endnote\s++style|numeric(?:al)?\s++(?:style|system)|"
    r"referencing(?:\s++(?:style|guidelines?))?|references?|citations?(?:\s++style)?|"
    rf"author-date|notes\s++and\s++bibliography)|\s*+{_CN_STYLE_SUFFIX})"
    rf"(?P<named_tail_ed>{_OPT_TRAILING_PARENS_ED})"
    r"|(?P<city_named>(?:Chicago|Vancouver)"
    rf"(?:\s*+(?:\d++(?:st|nd|rd|th)(?:\s*+ed(?:ition)?\.?)?|{_CN_ED_TAIL}|{_PARENS_ED_TAIL}))?)"
    rf"(?:(?:\s++|-)(?:style\s++guide|footnote\s++style|endnote\s++style|numeric(?:al)?\s++(?:style|system)|"
    r"referencing(?:\s++(?:style|guidelines?))?|references?|citations?(?:\s++style)?|"
    rf"author-date|notes\s++and\s++bibliography)|\s*+{_CN_STYLE_SUFFIX})"
    rf"(?P<city_tail_ed>{_OPT_TRAILING_PARENS_ED})"
    rf"){_RB}"
)
_CONTEXT_STYLE = re.compile(
    rf"(?i){_LB}(?P<style>APA(?:\s*+(?:[1-9]|1\d)(?:st|nd|rd|th)?)?|Chicago|MLA(?:\s*+[7-9](?:th)?)?|IEEE(?!\s*+\d{{3,4}}{_RB})|"
    r"Vancouver|OSCOLA(?:\s*+\d++(?:st|nd|rd|th))?|MHRA(?:\s*+\d++(?:st|nd|rd|th))?|"
    rf"Turabian(?:\s*+\d++(?:st|nd|rd|th))?|AMA|Bluebook|ACS|ASA|CSE|AGLC\d*+|RSC|NLM){_RB}"
)
_COORD_CN_STYLE_ITEM = (
    rf"(?:APA(?:\s*+(?:(?:[1-9]|1\d)(?:st|nd|rd|th)?(?:\s*+ed(?:ition)?\.?)?|{_CN_ED_TAIL}|{_PARENS_ED_TAIL}))?|"
    rf"MLA(?:\s*+(?:[7-9](?:th)?(?:\s*+ed(?:ition)?\.?)?|{_CN_ED_TAIL}|{_PARENS_ED_TAIL}))?|"
    rf"美國心理學會(?:\s*+(?:{_CN_ED_TAIL}|{_PARENS_ED_TAIL}))?|"
    rf"美国心理学会(?:\s*+(?:{_CN_ED_TAIL}|{_PARENS_ED_TAIL}))?|"
    rf"芝加哥(?:\s*+(?:{_CN_ED_TAIL}|{_PARENS_ED_TAIL}))?|"
    r"IEEE|OSCOLA|MHRA|Turabian|Chicago|Vancouver|AMA|Bluebook|ACS|ASA|CSE|AGLC\d*+|RSC|NLM|Harvard|哈佛)"
)
_COORD_CN_STYLE_GROUP_RE = re.compile(
    rf"(?i){_LB}(?P<group>{_COORD_CN_STYLE_ITEM}"
    rf"(?:\s*+[、,，/或和與与及同]\s*+{_COORD_CN_STYLE_ITEM}){{1,6}})\s*+(?={_CN_STYLE_SUFFIX})"
)
_COORD_CN_STYLE_ITEM_RE = re.compile(rf"(?i){_LB}(?P<item>{_COORD_CN_STYLE_ITEM}){_RB}")
_CITY_STYLE_VERB = re.compile(
    rf"(?i)(?:{_LB}(?:use|using|follow(?:ing)?|adopt(?:ing)?|per|"
    r"(?:referenc(?:e|ed|es|ing)|cit(?:e|ed|ing|ations?)|bibliograph(?:y|ies)|"
    r"format(?:ted|ting)?|styled?|written)\s++(?:in|with))\s++(?:the\s++)?"
    r"|(?:使用|採用|采用|遵循|依照|按照|跟從|跟从)\s*+(?:the\s++)?)$"
)
_STYLE_VERB_HINT = re.compile(
    rf"(?i)(?:{_LB}(?:use|using|follow(?:ing)?|adopt(?:ing)?|per|in|with){_RB}"
    r"|使用|採用|采用|遵循|依照|按照|跟從|跟从)"
)
_CITY_STYLES = frozenset({"chicago", "vancouver"})
_CONTEXT_VERB_STYLES = _CITY_STYLES | frozenset(
    {"mla", "ama", "acs", "asa", "cse", "aglc", "rsc", "nlm"}
)
_CANONICAL_STYLE = {
    "apa": "APA",
    "chicago": "Chicago",
    "mla": "MLA",
    "ieee": "IEEE",
    "vancouver": "Vancouver",
    "oscola": "OSCOLA",
    "mhra": "MHRA",
    "turabian": "Turabian",
    "ama": "AMA",
    "bluebook": "Bluebook",
    "acs": "ACS",
    "asa": "ASA",
    "cse": "CSE",
    "aglc": "AGLC",
    "rsc": "RSC",
    "nlm": "NLM",
}
_CHOICE_CUE = re.compile(
    rf"(?i)(?:{_LB}(?:either{_RB}[^.;!?\n]{{0,80}}{_LB}or{_RB}|"
    r"choose\s++(?:between|from)|choice\s++(?:of|between)|"
    r"(?:may|can)\s++(?:use|follow|adopt|choose)|"
    r"either\s++style|both\s++(?:styles?\s++)?(?:are\s++)?(?:accepted|acceptable|permitted|allowed)|"
    rf"(?:are|is)\s++(?:also\s++)?(?:accepted|acceptable|permitted|allowed)){_RB}"
    r"|(?<![不唔勿未])(?:可使用|可以使用|可以用|可選擇|可选择|任選|任选|均可|皆可|二選一|二选一|擇一|择一|(?:均|都|皆)(?:接受|可以|得)))"
)
_CHOICE_LIST_OPENER = re.compile(
    r"(?i)\b(?:choose\s++(?:between|from)|choice\s++(?:of|between)|"
    r"(?:may|can)\s++(?:use|choose|follow)\s++(?:either|any\s++of)|"
    r"either\s++of\s++the\s++following|following\s++(?:referencing\s++)?styles?)\b"
)
_LIST_ITEM_LINE = re.compile(r"^[ \t]*+(?:[-*•+]|\d{1,2}[.)])[ \t]++")
_SLASH_CLASH_RE = re.compile(rf"(?i){_LB}(?:harvard\s*+/\s*+apa|apa\s*+/\s*+harvard){_RB}")


def _parse_cn_int(numeral: str) -> int | None:
    ascii_num = numeral.translate(_FW_DIGIT_TRANS)
    if ascii_num.isdigit():
        return int(ascii_num)
    if ascii_num == "十":
        return 10
    if "十" in ascii_num:
        left, _, right = ascii_num.partition("十")
        if (left and left not in _CN_NUMERALS) or (right and right not in _CN_NUMERALS):
            return None
        tens = _CN_NUMERALS[left] if left else 1
        ones = _CN_NUMERALS[right] if right else 0
        return tens * 10 + ones
    if len(ascii_num) == 1 and ascii_num in _CN_NUMERALS:
        return _CN_NUMERALS[ascii_num]
    return None


def _has_invalid_cn_edition(raw: str) -> bool:
    cn_ed = _CN_ED_RE.search(raw)
    return cn_ed is not None and _parse_cn_int(cn_ed.group(1)) is None


def _ordinal_edition(num_str: str) -> str:
    num = int(num_str)
    if 10 <= (num % 100) <= 20:
        return f"{num}th"
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(num % 10, "th")
    return f"{num}{suffix}"


def _canonical_style_label(raw: str) -> str:
    cleaned = re.sub(r"\s+", " ", raw.translate(_FW_ALNUM_TRANS)).strip()
    if cleaned.startswith(("美國心理學會", "美国心理学会")):
        base_alpha = "apa"
    elif cleaned.startswith("芝加哥"):
        base_alpha = "chicago"
    else:
        alpha_match = re.match(r"^([A-Za-z]+)", cleaned)
        base_alpha = alpha_match.group(1).casefold() if alpha_match else cleaned.casefold()
    canon = _CANONICAL_STYLE.get(base_alpha, cleaned)
    cn_ed = _CN_ED_RE.search(cleaned)
    ed_num: int | None = None
    if cn_ed:
        ed_num = _parse_cn_int(cn_ed.group(1))
    else:
        ed = re.search(
            rf"(?<!\d)((?:[1-9]|1\d)(?:st|nd|rd|th)?){_RB}",
            cleaned,
            re.IGNORECASE,
        )
        if ed:
            digits = re.sub(r"(?:st|nd|rd|th)$", "", ed.group(1).lower())
            ed_num = int(digits)
    if ed_num is not None and base_alpha in {"apa", "mla", "mhra", "turabian", "oscola"}:
        return f"{canon} {_ordinal_edition(str(ed_num))}"
    return canon


def filter_non_reference_brief_lines(text: str) -> list[str]:
    """Strip reference/reading-list sections and individual reference lines before style scan."""
    kept: list[str] = []
    in_ignored_section = False
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if _IGNORED_REF_SECTION_HEADING.match(stripped) is not None:
            in_ignored_section = True
            continue
        if in_ignored_section:
            if (
                _REF_LINE_LABEL.match(stripped) is not None
                or _RESUME_BRIEF_SECTION_HEADING.match(stripped) is not None
                or _RESUME_DIRECTIVE_LINE.match(stripped) is not None
            ) and not is_reference_line(stripped):
                in_ignored_section = False
                kept.append(raw_line)
            continue
        if is_reference_line(stripped):
            continue
        kept.append(raw_line)
    return kept


def _mask_non_instruction_spans(sentence: str) -> str:
    """Mask URLs and quoted book/article titles so cited titles never trigger style detection."""
    masked = _URL_RE.sub(" ", sentence)

    def _replace_quote(match: re.Match[str]) -> str:
        inner = match.group(0)[1:-1].strip()
        before = masked[max(0, match.start() - 32) : match.start()]
        after = masked[match.end() : match.end() + 48]
        if _QUOTED_READ_BEFORE.search(before):
            return " " * len(match.group(0))
        if _PURE_STYLE_QUOTE.fullmatch(inner):
            return match.group(0)
        if _QUOTED_CITE_AFTER.match(after) or len(inner.split()) >= 3:
            return " " * len(match.group(0))
        return match.group(0)

    return _QUOTED_TITLE_RE.sub(_replace_quote, masked)


def _is_style_negated(sentence: str, start: int, end: int) -> bool:
    """True when a style mention at ``[start:end]`` is negated before or after."""
    is_ascii = sentence.isascii()
    scan_floor = max(0, start - 160)
    semi = sentence.rfind(";", scan_floor, start)
    clause_start = semi + 1 if semi != -1 else scan_floor
    prefix = sentence[max(clause_start, start - _STYLE_PREFIX_WINDOW) : start]
    if (_STYLE_NEGATION_EN if is_ascii else _STYLE_NEGATION).search(prefix):
        return True
    if _STYLE_TRAILING_NEGATION.match(sentence, end):
        return True
    if not is_ascii and _STYLE_TRAILING_NEGATION_CN.match(sentence, end):
        return True
    clause_before = sentence[clause_start:start]
    opener_re = _COMPOUND_NEG_OPENER_EN if is_ascii else _COMPOUND_NEG_OPENER
    for opener in opener_re.finditer(clause_before):
        tail = clause_before[opener.end() :]
        if tail and _COMPOUND_NEG_LIST_TAIL.fullmatch(tail):
            return True
    return False


def _has_au_edu_domain(text: str) -> bool:
    if "edu.au" not in text.casefold():
        return False
    for match in _AU_EDU_DOMAIN_CUE.finditer(text):
        host = match.group(0).casefold()
        if not any(host == excl or host.endswith("." + excl) for excl in _EXCLUDED_AU_EDU_DOMAINS):
            return True
    return False


def _has_uk_hk_domain(text: str) -> bool:
    low = text.casefold()
    if "ac.uk" not in low and "edu.hk" not in low:
        return False
    return _UK_HK_DOMAIN_CUE.search(text) is not None


def _sentence_has_au_uni_cue(
    sentence: str,
    *,
    is_ref_label: bool,
    is_inst_meta_label: bool,
    is_cover_header_line: bool,
    has_ref_rubric_ctx: bool = False,
    line_has_prose_guard: bool = False,
) -> bool:
    has_domain = _has_au_edu_domain(sentence)
    has_name = _AU_UNI_NAME_CUE.search(sentence) is not None
    if not has_domain and not has_name:
        return False
    if line_has_prose_guard:
        if is_ref_label or (has_domain and has_ref_rubric_ctx):
            return True
        return _AU_UNI_STYLE_ADJACENT.search(sentence) is not None
    if is_ref_label or is_inst_meta_label or has_ref_rubric_ctx:
        return True
    return is_cover_header_line


def _sentence_has_uk_hk_uni_cue(
    sentence: str,
    *,
    is_ref_label: bool,
    is_inst_meta_label: bool,
    is_cover_header_line: bool,
    has_ref_rubric_ctx: bool = False,
    line_has_prose_guard: bool = False,
) -> bool:
    has_domain = _has_uk_hk_domain(sentence)
    has_name = _UK_HK_UNI_CUE.search(sentence) is not None
    if not has_domain and not has_name:
        return False
    if line_has_prose_guard:
        return is_ref_label or (has_domain and has_ref_rubric_ctx)
    if is_ref_label or is_inst_meta_label or has_ref_rubric_ctx:
        return True
    return is_cover_header_line


def _sentence_offers_choice(sentence: str, events: list[tuple[int, str, str]]) -> bool:
    """True when one sentence explicitly offers a choice between its detected styles."""
    if _SLASH_CLASH_RE.search(sentence):
        return False
    if _CHOICE_CUE.search(sentence):
        return True
    if len(events) >= 2:
        between = sentence[events[0][0] : events[-1][0]]
        if re.search(rf"(?i){_LB}or{_RB}|或", between) and not re.search(
            r"(?i)\bmust\s+follow\b|\bmust\s+use\b|必須(?:使用|採用|采用|遵循)", between
        ):
            return True
    return False


def _scan_sentence_style_events(
    sentence: str,
    *,
    is_ref_label: bool,
) -> tuple[str, list[tuple[int, str, str]], bool, bool, bool]:
    """Scan one sentence for unnegated style mentions and slash clashes."""
    has_non_ascii = not sentence.isascii()
    norm_sentence = sentence.translate(_FW_ALNUM_TRANS) if has_non_ascii else sentence
    scan_sentence = _mask_non_instruction_spans(norm_sentence)
    scan_harvard = _HARVARD_NON_REF.sub(lambda m: " " * len(m.group(0)), scan_sentence)
    has_slash_clash = _SLASH_CLASH_RE.search(scan_harvard) is not None
    has_explicit_ctr = False
    has_explicit_au = False
    has_ref_style_ctx: bool | None = None
    has_bare_cn_cue: bool | None = None
    events: list[tuple[int, str, str]] = []

    for h_match in _HARVARD_PHRASE.finditer(scan_harvard):
        start, end = h_match.start(), h_match.end()
        if h_match.group("bare_cn") is not None:
            if not is_ref_label:
                if has_bare_cn_cue is None:
                    has_bare_cn_cue = _HARVARD_BARE_CN_ANY_CUE.search(scan_harvard) is not None
                if not has_bare_cn_cue:
                    continue
                prefix = scan_harvard[max(0, start - _STYLE_PREFIX_WINDOW) : start]
                has_adjacent_suffix = (
                    _HARVARD_CN_SUFFIX_ADJACENT.match(scan_harvard, end) is not None
                )
                has_label_before = _HARVARD_CN_LABEL_BEFORE.search(prefix) is not None
                has_verb_before = _CITY_STYLE_VERB.search(prefix) is not None
                if not (has_adjacent_suffix or has_label_before or has_verb_before):
                    if has_ref_style_ctx is None:
                        has_ref_style_ctx = (
                            _SENTENCE_HAS_REF_STYLE_CTX.search(scan_harvard) is not None
                        )
                    if not (has_ref_style_ctx and _HARVARD_CN_SHORT_VERB.search(prefix)):
                        continue
            if _is_style_negated(scan_harvard, start, end):
                continue
            events.append((start, "harvard", "bare"))
            continue
        if _is_style_negated(scan_harvard, start, end):
            continue
        if (
            h_match.group("explicit_ctr") is not None
            or h_match.group("explicit_ctr_cn") is not None
        ):
            has_explicit_ctr = True
            events.append((start, "harvard", "explicit_ctr"))
        elif (
            h_match.group("explicit_au") is not None or h_match.group("explicit_au_cn") is not None
        ):
            has_explicit_au = True
            events.append((start, "harvard", "explicit_au"))
        else:
            events.append((start, "harvard", "bare"))

    seen_starts = {pos for pos, _kind, _payload in events}
    for match in _UNAMBIGUOUS_STYLE.finditer(scan_sentence):
        start, end = match.start(), match.end()
        if _is_style_negated(scan_sentence, start, end):
            continue
        tail_ed = match.group("named_tail_ed") or match.group("city_tail_ed") or ""
        raw = (
            match.group("apa_ed")
            or match.group("mla_ed")
            or match.group("oscola")
            or match.group("named")
            or match.group("city_named")
        )
        if raw:
            combined_raw = f"{raw} {tail_ed}".strip() if tail_ed else raw
            if _has_invalid_cn_edition(combined_raw):
                continue
            if start not in seen_starts:
                events.append((start, "other", combined_raw))
                seen_starts.add(start)

    if has_non_ascii:
        for cn_match in _CN_NAMED_STYLE.finditer(scan_sentence):
            start, end = cn_match.start(), cn_match.end()
            if start in seen_starts or _is_style_negated(scan_sentence, start, end):
                continue
            raw = cn_match.group("cn_style")
            if _has_invalid_cn_edition(raw):
                continue
            events.append((start, "other", raw))
            seen_starts.add(start)

        for grp_match in _COORD_CN_STYLE_GROUP_RE.finditer(scan_sentence):
            grp_start, grp_end = grp_match.start("group"), grp_match.end("group")
            if _is_style_negated(scan_sentence, grp_start, grp_end):
                continue
            group_text = grp_match.group("group")
            for item_match in _COORD_CN_STYLE_ITEM_RE.finditer(group_text):
                item_raw = item_match.group("item")
                item_start = grp_start + item_match.start("item")
                item_end = grp_start + item_match.end("item")
                if item_raw.casefold() in {"harvard", "哈佛"} or item_start in seen_starts:
                    continue
                if _is_style_negated(scan_sentence, item_start, item_end):
                    continue
                if _has_invalid_cn_edition(item_raw):
                    continue
                events.append((item_start, "other", item_raw))
                seen_starts.add(item_start)

    if is_ref_label or _REF_CONTEXT_CUE.search(scan_sentence):
        for match in _CONTEXT_STYLE.finditer(scan_sentence):
            start, end = match.start(), match.end()
            if start in seen_starts or _is_style_negated(scan_sentence, start, end):
                continue
            style_raw = match.group("style")
            base = re.sub(r"\d+$", "", style_raw.split(" ", 1)[0].casefold())
            if base in _CONTEXT_VERB_STYLES:
                if scan_sentence.startswith(("'s", "’s"), end):
                    continue
                prefix = scan_sentence[max(0, start - _STYLE_PREFIX_WINDOW) : start]
                if not is_ref_label and not _CITY_STYLE_VERB.search(prefix):
                    continue
            events.append((start, "other", style_raw))
            seen_starts.add(start)

    events.sort(key=lambda item: item[0])
    return scan_sentence, events, has_explicit_ctr, has_explicit_au, has_slash_clash


def _collect_brief_style_scan(
    text: str,
) -> tuple[
    list[tuple[int, str, str]],
    list[tuple[str, list[tuple[int, str, str]], int | None]],
    bool,
    bool,
    bool,
    bool,
    bool,
]:
    ordered_events: list[tuple[int, str, str]] = []
    sentence_records: list[tuple[str, list[tuple[int, str, str]], int | None]] = []
    has_explicit_ctr = False
    has_explicit_au = False
    has_au_uni_cue = False
    has_uk_hk_uni_cue = False
    has_slash_clash = False
    active_choice_group: int | None = None
    next_choice_group = 0

    for line_idx, line in enumerate(filter_non_reference_brief_lines(text)):
        stripped_line = line.strip()
        is_list_item = _LIST_ITEM_LINE.match(stripped_line) is not None
        if not is_list_item:
            if _CHOICE_LIST_OPENER.search(stripped_line) and stripped_line.endswith(":"):
                next_choice_group += 1
                active_choice_group = next_choice_group
            else:
                active_choice_group = None
        line_choice_group = active_choice_group if is_list_item else None
        is_ref_label = _REF_LINE_LABEL.match(stripped_line) is not None or (
            line_choice_group is not None
        )
        line_has_prose_guard = _PROSE_TOPIC_GUARD.search(stripped_line) is not None
        is_inst_meta_label = (
            not line_has_prose_guard and _INSTITUTION_META_LABEL.match(stripped_line) is not None
        )
        is_cover_header_line = (
            not line_has_prose_guard
            and len(stripped_line) <= 95
            and (
                _COVER_HEADER_CUE.search(stripped_line) is not None
                or (
                    line_idx < 10
                    and len(stripped_line.split()) <= 7
                    and not stripped_line.endswith((".", "?", "!"))
                )
            )
        )
        for sentence in _REF_SENTENCE_BREAK.split(line):
            if not sentence.strip():
                continue
            cleaned_harvard = _HARVARD_NON_REF.sub(" ", sentence)
            has_ref_rubric_ctx = (
                is_ref_label or _AU_REF_RUBRIC_CONTEXT.search(cleaned_harvard) is not None
            )
            if not has_au_uni_cue and _sentence_has_au_uni_cue(
                sentence,
                is_ref_label=is_ref_label,
                is_inst_meta_label=is_inst_meta_label,
                is_cover_header_line=is_cover_header_line,
                has_ref_rubric_ctx=has_ref_rubric_ctx,
                line_has_prose_guard=line_has_prose_guard,
            ):
                has_au_uni_cue = True
            if not has_uk_hk_uni_cue and _sentence_has_uk_hk_uni_cue(
                sentence,
                is_ref_label=is_ref_label,
                is_inst_meta_label=is_inst_meta_label,
                is_cover_header_line=is_cover_header_line,
                has_ref_rubric_ctx=has_ref_rubric_ctx,
                line_has_prose_guard=line_has_prose_guard,
            ):
                has_uk_hk_uni_cue = True

            scan_sentence, events, s_ctr, s_au, s_slash = _scan_sentence_style_events(
                sentence, is_ref_label=is_ref_label
            )
            has_explicit_ctr = has_explicit_ctr or s_ctr
            has_explicit_au = has_explicit_au or s_au
            has_slash_clash = has_slash_clash or s_slash
            if events:
                sent_idx = len(sentence_records)
                sentence_records.append((scan_sentence, events, line_choice_group))
                for _pos, kind, payload in events:
                    ordered_events.append((sent_idx, kind, payload))

    return (
        ordered_events,
        sentence_records,
        has_explicit_ctr,
        has_explicit_au,
        has_au_uni_cue,
        has_uk_hk_uni_cue,
        has_slash_clash,
    )


def detect_referencing_styles(text: str) -> dict[str, Any]:
    """Return structured referencing-style detection for a brief or mark scheme.

    Preserves HBR/school/university, reading-list, unified negation, city-name,
    dual-region UK/HK+AU, and IEEE-standard guards while detecting all three
    supported styles (``harvard_ctr``, ``harvard_au``, and ``apa7``), mixed-style
    choices vs conflicting directives, APA edition mismatches (e.g. ``APA 6th``),
    and unsupported styles.
    """
    default_result: dict[str, Any] = {
        "detected_styles": [],
        "supported_styles": [],
        "supported_style_options": [],
        "choice_required": False,
        "style_conflict": False,
        "unsupported_styles": [],
        "edition_mismatch": None,
        "recommended_style": "harvard_ctr",
        "recommended_display_name": style_display_name("harvard_ctr"),
    }
    if not isinstance(text, str) or not text.strip():
        return default_result

    detected: list[str] = []
    supported: list[str] = []
    unsupported: list[str] = []
    seen_detected: set[str] = set()
    seen_unsupported_bases: set[str] = set()
    edition_mismatch: str | None = None

    def _add_detected(label: str) -> None:
        if label not in seen_detected:
            seen_detected.add(label)
            detected.append(label)

    def _add_supported(style_id: str) -> None:
        if style_id not in supported:
            supported.append(style_id)
        _add_detected(style_id)

    def _record_non_harvard(raw_label: str) -> str | None:
        nonlocal edition_mismatch
        label = _canonical_style_label(raw_label)
        base = label.split(" ", 1)[0].casefold()
        if base == "apa":
            ed_match = _APA_EDITION_NUM_RE.fullmatch(label)
            if ed_match is not None and ed_match.group(1) != "7":
                if edition_mismatch is None:
                    edition_mismatch = label
                _add_detected(label)
                if "apa7" not in supported:
                    supported.append("apa7")
                return "apa7"
            _add_supported("apa7")
            return "apa7"
        if base not in seen_unsupported_bases:
            seen_unsupported_bases.add(base)
            unsupported.append(label)
            _add_detected(label)
        return None

    (
        ordered_events,
        sentence_records,
        has_explicit_ctr,
        has_explicit_au,
        has_au_uni_cue,
        has_uk_hk_uni_cue,
        has_slash_clash,
    ) = _collect_brief_style_scan(text)

    if has_explicit_ctr and not has_explicit_au:
        bare_harvard_target = "harvard_ctr"
    elif has_explicit_au and not has_explicit_ctr:
        bare_harvard_target = "harvard_au"
    elif has_au_uni_cue and not has_uk_hk_uni_cue and not has_explicit_ctr:
        bare_harvard_target = "harvard_au"
    else:
        bare_harvard_target = "harvard_ctr"

    sent_supported: dict[int, set[str]] = {}
    for sent_idx, kind, payload in ordered_events:
        if kind == "harvard":
            resolved = (
                "harvard_ctr"
                if payload == "explicit_ctr"
                else ("harvard_au" if payload == "explicit_au" else bare_harvard_target)
            )
            _add_supported(resolved)
            sent_supported.setdefault(sent_idx, set()).add(resolved)
        else:
            recorded = _record_non_harvard(payload)
            if recorded is not None:
                sent_supported.setdefault(sent_idx, set()).add(recorded)

    choice_required = len(supported) >= 2
    style_conflict = False
    if choice_required:
        if has_slash_clash:
            style_conflict = True
        else:
            all_supported = set(supported)
            group_supported: dict[int, set[str]] = {}
            for idx, (_sent, _evs, grp) in enumerate(sentence_records):
                if grp is not None:
                    group_supported.setdefault(grp, set()).update(sent_supported.get(idx, ()))
            has_choice_sentence = any(
                sent_supported.get(idx) == all_supported and _sentence_offers_choice(sent, evs)
                for idx, (sent, evs, _grp) in enumerate(sentence_records)
            )
            has_choice_group = any(styles == all_supported for styles in group_supported.values())
            style_conflict = not (has_choice_sentence or has_choice_group)

    recommended = supported[0] if supported else "harvard_ctr"
    return {
        "detected_styles": detected,
        "supported_styles": supported,
        "supported_style_options": [
            {"style_id": sid, "display_name": style_display_name(sid)} for sid in supported
        ],
        "choice_required": choice_required,
        "style_conflict": style_conflict,
        "unsupported_styles": unsupported,
        "edition_mismatch": edition_mismatch,
        "recommended_style": recommended,
        "recommended_display_name": style_display_name(recommended),
    }


def referencing_style_notice_from_detection(detection: dict[str, Any]) -> str | None:
    edition_mismatch = detection.get("edition_mismatch")
    unsupported = detection.get("unsupported_styles") or []
    supported = detection.get("supported_styles") or []
    harvard_ctr_name = style_display_name("harvard_ctr")
    harvard_au_name = style_display_name("harvard_au")
    apa7_name = style_display_name("apa7")

    if edition_mismatch and not unsupported:
        return (
            f"This brief asks for {edition_mismatch} referencing. "
            f"Essay Writer formats APA references in {apa7_name}; "
            "check whether APA 7th Edition is acceptable for your module."
        )
    if unsupported and not supported:
        styles_label = " / ".join(unsupported)
        return (
            f"This brief asks for {styles_label} referencing. "
            f"Essay Writer formats in-text citations and the reference list in "
            f"{harvard_ctr_name}, {harvard_au_name}, or {apa7_name}; "
            "check whether one of them is acceptable or plan to convert the references after export."
        )
    if edition_mismatch and unsupported:
        styles_label = " / ".join([edition_mismatch, *unsupported])
        return (
            f"This brief asks for {styles_label} referencing. "
            f"Essay Writer formats in-text citations and the reference list in "
            f"{harvard_ctr_name}, {harvard_au_name}, or {apa7_name}; "
            "check whether one of them is acceptable or plan to convert the references after export."
        )
    return None


def referencing_style_notice(text: str) -> str | None:
    """Non-blocking advisory for unsupported referencing styles or APA edition mismatches."""
    return referencing_style_notice_from_detection(detect_referencing_styles(text))

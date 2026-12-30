"""Conservative corporate and institutional author detection for Camp Cite."""

from __future__ import annotations

import re

from camp_cite._name_tokens import (
    ROMAN_SUFFIXES,
    fold_name,
    is_generational_suffix,
    is_initial_token,
    is_initials_only,
    is_personal_given_token,
    split_given_suffix,
)

__all__ = [
    "KNOWN_ORGANISATIONS",
    "is_organisation_name",
]


def _word_set(*rows: str) -> frozenset[str]:
    return frozenset(" ".join(rows).split())


KNOWN_ORGANISATIONS: frozenset[str] = frozenset(
    {
        "african union",
        "american psychological association",
        "amnesty international",
        "australian bureau of statistics",
        "australian institute of health and welfare",
        "australian medical association",
        "bank of canada",
        "bank of england",
        "bank of japan",
        "british library",
        "british medical association",
        "brookings",
        "brookings institution",
        "bureau of labor statistics",
        "centers for disease control and prevention",
        "chatham house",
        "club of rome",
        "commonwealth secretariat",
        "congressional budget office",
        "congressional research service",
        "doctors without borders",
        "elections canada",
        "engineers australia",
        "environment canada",
        "environmental protection agency",
        "european central bank",
        "european commission",
        "european parliament",
        "european union",
        "federal reserve",
        "food and agriculture organization",
        "food and agriculture organization of the united nations",
        "food and drug administration",
        "geoscience australia",
        "government accountability office",
        "greenpeace",
        "greenpeace international",
        "health canada",
        "historic england",
        "human rights watch",
        "infrastructure australia",
        "intergovernmental panel on climate change",
        "international atomic energy agency",
        "international civil aviation organization",
        "international committee of the red cross",
        "international court of justice",
        "international criminal court",
        "international energy agency",
        "international labour organisation",
        "international labour organization",
        "international maritime organization",
        "international monetary fund",
        "international organisation for standardization",
        "international organization for standardization",
        "international telecommunication union",
        "king's fund",
        "library of congress",
        "medecins sans frontieres",
        "médecins sans frontières",
        "met office",
        "national aeronautics and space administration",
        "national institute for health and care excellence",
        "national institutes of health",
        "national science foundation",
        "natural england",
        "natural resources canada",
        "nuffield trust",
        "ordnance survey",
        "organisation for economic co-operation and development",
        "organization for economic cooperation and development",
        "oxfam",
        "oxfam international",
        "pew research center",
        "procter & gamble",
        "productivity commission",
        "public health england",
        "public health scotland",
        "public health wales",
        "red cross",
        "reserve bank of australia",
        "royal society",
        "royal statistical society",
        "save the children",
        "smithsonian",
        "smithsonian institution",
        "sport england",
        "standards australia",
        "standards new zealand",
        "statistics canada",
        "statistics denmark",
        "statistics finland",
        "statistics netherlands",
        "statistics new zealand",
        "statistics norway",
        "statistics south africa",
        "statistics sweden",
        "stats nz",
        "the king's fund",
        "the royal society",
        "the white house",
        "the world bank",
        "transparency international",
        "transport canada",
        "transport for london",
        "transport for nsw",
        "u.s. census bureau",
        "united nations",
        "united nations children's fund",
        "united nations development programme",
        "united nations educational, scientific and cultural organization",
        "united nations environment programme",
        "united nations general assembly",
        "united nations high commissioner for refugees",
        "united nations office on drugs and crime",
        "united nations security council",
        "us census bureau",
        "wellcome trust",
        "white house",
        "world bank",
        "world bank group",
        "world economic forum",
        "world food program",
        "world food programme",
        "world health organisation",
        "world health organization",
        "world intellectual property organization",
        "world meteorological organisation",
        "world meteorological organization",
        "world trade organisation",
        "world trade organization",
        "world wide fund for nature",
        "world wildlife fund",
    }
)

_ORG_WORDS = _word_set(
    "academy academies administration agency alliance assembly association authority bureau cabinet",
    "center centers centre centres chancery coalition collaborative collective commission committee",
    "confederation congress conservancy consortium constabulary consulate co-operative cooperative",
    "corporation customs department directorate embassy exchequer executive federation forum",
    "foundation government hospital inspectorate institute institution judiciary laboratories",
    "laboratory legislature library ministry municipal municipality museum network observatory",
    "office ombudsman organisation organization panel parliament partnership police presidency",
    "program programme registrar registry regulator revenue secretariat senate society syndicate",
    "taskforce treasury tribunal university",
)

_SINGLE_ORG_WORDS = _word_set(
    "eurostat europol government greenpeace interpol oxfam parliament smithsonian",
)

_ORG_ACRONYMS = _word_set(
    "ABS ACCC ACMA ADB AIHW APRA ASIC BBC BIS BLS BMA BSI CBO CDC CFPB CMA CQC CRS CSIRO",
    "DARPA DEFRA DFAT DHSC DWP EBA EBRD ECB ECDC ECOSOC EEA EFSA EIB EPA ESMA EU FAO FATF",
    "FCA FCC FCDO FDA FEMA FTC GLA GMC HHS HMRC HSE IAEA IADB ICAO ICO ICRC IEA IEC IEEE",
    "IETF IFAD ILO IMF IMO IPCC IRENA ISO ITU IUCN MHRA MSF NAO NASA NATO NBER NCES NHS",
    "NICE NIH NIHR NIST NMC NOAA NSF OBR OECD OHCHR ONS OPEC OSCE OSHA PHE RBA SRA TFL TGA",
    "UKHSA UKRI UN UNAIDS UNCTAD UNDP UNEP UNESCO UNFPA UNHCR UNICEF UNIDO UNODC UNRWA UPU",
    "USDA USGS W3C WEF WFP WHO WIPO WMO WTO WWF",
)

_ORG_PREFIX_ACRONYMS = _ORG_ACRONYMS | frozenset(
    {"AU", "HM", "H.M.", "NZ", "N.Z.", "UK", "U.K.", "U.N.", "US", "U.S."}
)

_UK_REGULATOR_RE = re.compile(r"^Of(?:[cgqstw][a-z]{1,6}|rail|S)$")
_ACRO_HYPHEN_RE = re.compile(r"^[A-Z]{2,5}-[A-Z][a-z][A-Za-z-]*$")
_PREFIX_ACRO_RE = re.compile(r"^(?:(?:UK|HM)[A-Z]{2,}|UN[BCDFGHJKLMNPQRSTVWXZ][A-Z]+)$")
_TRAILING_ORG_PAREN_RE = re.compile(r"\s*\([A-Z0-9&.\-\s]{2,15}\)$")
_EDGE_NON_ALNUM_RE = re.compile(r"^[^A-Za-z0-9]+|[^A-Za-z0-9]+$")

_QUALIFIER_TABLES: tuple[tuple[frozenset[str], frozenset[str]], ...] = (
    (
        frozenset({"bank"}),
        _word_set(
            "african asian central commercial development european federal inter-american",
            "international investment national reserve royal savings world",
        ),
    ),
    (
        frozenset({"board", "boards"}),
        _word_set(
            "advisory audit aviation economic editorial education energy environment ethics",
            "executive federal financial governing governors health housing labor labour medical",
            "national nursing parole planning policy regulators regulatory reserve review safety",
            "school stability standards trade transport transportation water",
        ),
    ),
    (
        frozenset({"church"}),
        _word_set(
            "anglican baptist catholic christian episcopal evangelical lutheran methodist",
            "orthodox presbyterian protestant reformed roman united uniting",
        ),
    ),
    (
        frozenset({"college"}),
        _word_set(
            "american australian british canadian city community defence defense electoral",
            "imperial king's kings london medical national queen's queens royal saint st staff",
            "state surgical teachers technical trinity university war",
        ),
    ),
    (
        frozenset({"council"}),
        _word_set(
            "academic advisory american arts australian bar borough british canadian city climate",
            "consumer county design district economic education energy engineering environmental",
            "ethics european federal general global greater health human intergovernmental",
            "international judicial law local medical metropolitan municipal national natural",
            "nordic nursing parish parliamentary planning policy press privy provincial regional",
            "research rights royal rural science scientific security social standards state",
            "technology town trade transport uk un united urban water world",
        ),
    ),
    (
        frozenset({"court"}),
        _word_set(
            "administrative appeals appellate bankruptcy circuit constitutional county criminal",
            "crown district employment european family federal high international magistrates",
            "probate supreme tax uk",
        ),
    ),
    (
        frozenset({"fund"}),
        _word_set(
            "charitable children's childrens climate commonwealth conservation development",
            "emergency environmental european global humanitarian international king's kings",
            "monetary national pension public relief research science sovereign trust united",
            "wildlife world",
        ),
    ),
    (
        frozenset({"health"}),
        _word_set(
            "african american asian australian british canadian child community environmental",
            "european federal global irish maternal mental national nhs nsw occupational ontario",
            "population public quebec regional rural scottish state uk urban us victorian welsh",
            "world",
        ),
    ),
    (
        frozenset({"house"}),
        _word_set("chatham clearing custom government parliament publishing royal state white"),
    ),
    (
        frozenset({"service", "services"}),
        _word_set(
            "ambulance border civil coastguard correctional crown digital diplomatic emergency",
            "employment financial fire foreign forest health immigration information internal",
            "medical meteorological military national park postal prison probation prosecution",
            "public research revenue security social statistical weather wildlife",
        ),
    ),
    (
        frozenset({"survey"}),
        _word_set(
            "australian british canadian european federal geological hydrographic national",
            "ordnance public social statistical us",
        ),
    ),
    (
        frozenset({"trust"}),
        _word_set(
            "charitable civic conservation education foundation health hospital housing national",
            "nhs nuffield wellcome wildlife woodland",
        ),
    ),
    (
        frozenset({"union"}),
        _word_set(
            "african civil credit european federal international maritime national postal public",
            "student students teachers trade workers",
        ),
    ),
)

_OF_HEADWORDS = _word_set(
    "academy agency association authority bank board bureau chamber chambers church city college",
    "commission committee commonwealth company conference convention council county court",
    "department dominion faculty fellows fellowship friends fund government guild health house",
    "houses institute kingdom league library ministry museum office order parliament principality",
    "province republic school secretary service services society standards state states survey",
    "synod trust union university",
)
_ON_HEADWORDS = frozenset({"board", "commission", "committee", "council", "panel"})
_CORP_SUFFIXES = frozenset({"corp", "gmbh", "inc", "llc", "llp", "ltd", "plc", "pty"})
_FIRM_CONJUNCTION_SUFFIXES = frozenset({"associates", "co", "company", "partners", "sons"})


def _is_org_acronym_token(token: str) -> bool:
    bare = token.strip(".,;:()[]{}\"'")
    if not bare or not bare.isascii() or "'" in bare or bare in ROMAN_SUFFIXES:
        return False
    if bare in _ORG_ACRONYMS:
        return True
    if _ACRO_HYPHEN_RE.fullmatch(bare) is not None or _PREFIX_ACRO_RE.fullmatch(bare) is not None:
        return True
    letters = [ch for ch in bare if ch.isalpha()]
    if len(letters) >= 3 and bare.isupper() and not any(ch in "AEIOUY" for ch in letters):
        return True
    return bare.isupper() and len(letters) >= 1 and any(ch.isdigit() or ch == "&" for ch in bare)


def _is_comma_person_name(cleaned: str) -> bool:
    parts = [part.strip() for part in cleaned.split(",") if part.strip()]
    if len(parts) == 3 and is_generational_suffix(parts[2]):
        parts = parts[:2]
    if len(parts) != 2:
        return False
    given_core, _suffix = split_given_suffix(parts[1])
    after_tokens = given_core.split()
    after_words = [_EDGE_NON_ALNUM_RE.sub("", tok).casefold() for tok in after_tokens]
    is_firm_tail = (
        len(after_words) >= 3
        and after_words[-1] in _FIRM_CONJUNCTION_SUFFIXES
        and (after_words[-2] == "and" or after_tokens[-2] == "&")
    )
    if is_firm_tail:
        return False
    if is_initials_only(given_core):
        return True
    return (
        bool(after_tokens)
        and all(is_personal_given_token(tok) for tok in after_tokens)
        and not is_organisation_name(parts[0])
    )


def _is_all_caps_org_phrase(raw_tokens: list[str]) -> bool:
    alpha_tokens = [
        tok.strip(".,;:()[]{}\"'") for tok in raw_tokens if any(ch.isalpha() for ch in tok)
    ]
    if len(alpha_tokens) < 2:
        return False
    if not all(tok.isascii() and tok.isupper() for tok in alpha_tokens):
        return False
    if any(is_initial_token(tok) for tok in raw_tokens):
        return False
    return any(tok in _ORG_PREFIX_ACRONYMS or _is_org_acronym_token(tok) for tok in alpha_tokens)


def _has_qualified_headword(words: list[str]) -> bool:
    for idx, word in enumerate(words):
        if idx == 0:
            continue
        prefix = words[:idx]
        for headwords, qualifiers in _QUALIFIER_TABLES:
            if word in headwords and any(q in qualifiers for q in prefix):
                return True
    return False


def _has_preposition_headword(words: list[str]) -> bool:
    for idx, word in enumerate(words[:-1]):
        nxt = words[idx + 1]
        if nxt == "of" and word in _OF_HEADWORDS:
            return True
        if nxt == "on" and word in _ON_HEADWORDS:
            return True
    return False


def _has_firm_suffix(raw_tokens: list[str], words: list[str]) -> bool:
    if any(word in _CORP_SUFFIXES for word in words[1:]):
        return True
    if len(words) >= 3 and words[-1] in _FIRM_CONJUNCTION_SUFFIXES and words[-2] == "and":
        return True
    return (
        len(raw_tokens) >= 3 and raw_tokens[-2] == "&" and words[-1] in _FIRM_CONJUNCTION_SUFFIXES
    )


def _has_multiword_org_cue(raw_tokens: list[str], words: list[str]) -> bool:
    if len(words) < 2:
        return False
    if words[0] == "the":
        return True
    head_raw = raw_tokens[0].strip(".,;:()[]{}\"'")
    if head_raw in _ORG_PREFIX_ACRONYMS or _is_org_acronym_token(head_raw):
        return True
    if _is_all_caps_org_phrase(raw_tokens):
        return True
    if any(word in _ORG_WORDS for word in words):
        return True
    if _has_firm_suffix(raw_tokens, words):
        return True
    if len(words) >= 3 and "for" in words[1:-1]:
        return True
    return _has_preposition_headword(words) or _has_qualified_headword(words)


def is_organisation_name(value: str) -> bool:
    """True when an author string names a corporate or institutional body."""
    cleaned = re.sub(r"\s+", " ", value).strip()
    if not cleaned or ";" in cleaned:
        return False
    folded = fold_name(cleaned).casefold()
    if folded in KNOWN_ORGANISATIONS:
        return True
    stripped_paren = _TRAILING_ORG_PAREN_RE.sub("", cleaned).strip()
    if stripped_paren != cleaned and fold_name(stripped_paren).casefold() in KNOWN_ORGANISATIONS:
        return True
    if "," in cleaned and _is_comma_person_name(cleaned):
        return False
    raw_tokens = cleaned.split()
    words = [w for tok in raw_tokens if (w := _EDGE_NON_ALNUM_RE.sub("", tok).casefold())]
    if not words:
        return False
    if len(words) == 1:
        bare_raw = raw_tokens[0].strip(".,;:()[]{}\"'")
        return (
            words[0] in _SINGLE_ORG_WORDS
            or _UK_REGULATOR_RE.fullmatch(bare_raw) is not None
            or _is_org_acronym_token(bare_raw)
        )
    return _has_multiword_org_cue(raw_tokens, words)

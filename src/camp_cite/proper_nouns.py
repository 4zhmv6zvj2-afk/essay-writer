"""Common geographic proper nouns and multi-word phrases preserved in sentence case."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Final, Literal

GEOGRAPHIC_PROPER_NOUNS: Final[frozenset[str]] = frozenset(
    " ".join(
        (
            "Afghan Afghanistan Africa African Aland Albania Albanian Algeria Algerian America",
            "American Americas Andes Andorra Andorran Angola Angolan Anguilla Antarctic",
            "Antarctica Antigua Antiguan Arabia Arabian Arctic Argentina Argentine Argentinian",
            "Armenia Armenian Aruba Aruban Asia Asian Atlantic Australasia Australia Australian",
            "Austria Austrian Azerbaijan Azerbaijani Bahamas Bahamian Bahrain Bahraini Balkans",
            "Baltic Bangladesh Bangladeshi Barbadian Barbados Barbuda Belarus Belarusian Belgian",
            "Belgium Belize Belizean Benin Beninese Bermuda Bermudian Bhutan Bhutanese Bissau Bolivia",
            "Bolivian Bonaire Bosnia Bosnian Botswana Botswanan Brazil Brazilian Britain British",
            "Brunei Bruneian Bulgaria Bulgarian Burkinabe Burmese Burundi Burundian Cambodia",
            "Cambodian Cameroon Cameroonian Canada Canadian Caribbean Chad Chadian Chile Chilean",
            "China Chinese Colombia Colombian Comorian Comoros Congo Congolese Croatia Croatian",
            "Cuba Cuban Curacao Curaçao Cypriot Cyprus Czech Czechia Danish Denmark Djibouti",
            "Djiboutian Dominica Dominican Dutch Ecuador Ecuadorian Egypt Egyptian Emirati",
            "England English Eritrea Eritrean Estonia Estonian Eswatini Ethiopia Ethiopian",
            "Eurasia Europe European Fiji Fijian Filipino Finland Finnish France French Gabon",
            "Gabonese Gambia Gambian Georgia Georgian German Germany Ghana Ghanaian Gibraltar",
            "Greece Greek Greenland Grenada Grenadian Grenadines Guadeloupe Guam Guatemala",
            "Guatemalan Guernsey Guinean Guyana Guyanese Haiti Haitian Herzegovina",
            "Himalayas Honduran Honduras Hungarian Hungary Iceland Icelandic India Indian",
            "Indonesia Indonesian Iran Iranian Iraq Iraqi Ireland Irish Israel Israeli Italian",
            "Italy Ivorian Jamaica Jamaican Japan Japanese Jordan Jordanian Kazakh Kazakhstan",
            "Kazakhstani Kenya Kenyan Kiribati Kitts Korea Korean Kosovar Kosovo Kuwait Kuwaiti Kyrgyz",
            "Kyrgyzstan Lao Laos Laotian Latvia Latvian Lebanese Lebanon Lesotho Leste Liberia Liberian",
            "Libya Libyan Liechtenstein Liechtensteiner Lithuania Lithuanian London Luxembourg",
            "Luxembourgish Macao Macau Macedonian Madagascar Malagasy Malawi Malawian Malaysia",
            "Malaysian Maldives Maldivian Mali Malian Malta Maltese Marshallese Martinique",
            "Mauritania Mauritanian Mauritian Mauritius Mayotte Mediterranean Melbourne Mexican",
            "Mexico Micronesia Micronesian Moldova Moldovan Monaco Monegasque Mongolia Mongolian",
            "Montenegrin Montenegro Montserrat Moroccan Morocco Motswana Mozambican Mozambique",
            "Myanmar Namibia Namibian Nauru Nauruan Nepal Nepalese Nepali Netherlands Nevis Nicaragua",
            "Nicaraguan Niger Nigeria Nigerian Nigerien Niue Nordic Norway Norwegian Oceania Oman",
            "Omani Pacific Pakistan Pakistani Palau Palauan Palestine Palestinian Panama",
            "Panamanian Paraguay Paraguayan Paris Peru Peruvian Philippine Philippines Poland",
            "Polish Portugal Portuguese Qatar Qatari Romania Romanian Russia Russian",
            "Rwanda Rwandan Réunion Sahara Saharan Salvadoran Samoa Samoan Saudi Scandinavia",
            "Scandinavian Scotland Scottish Senegal Senegalese Serbia Serbian Seychelles",
            "Seychellois Singapore Singaporean Slovak Slovakia Slovakian Slovenia Slovenian",
            "Somali Somalia Spain Spanish Sudan Sudanese Suriname Surinamese Svalbard Swazi",
            "Sweden Swedish Swiss Switzerland Sydney Syria Syrian Taiwan Taiwanese Tajik",
            "Tajikistan Tanzania Tanzanian Thai Thailand Timor Timorese Tobago Togo Togolese Tokelau",
            "Tokyo Tonga Tongan Toronto Trinidad Trinidadian Tunisia Tunisian Turkey Turkish",
            "Turkmen Turkmenistan Tuvalu Tuvaluan Türkiye Uganda Ugandan Ukraine Ukrainian",
            "Uruguay Uruguayan Uzbek Uzbekistan Vanuatu Vanuatuan Vatican Venezuela Venezuelan",
            "Vietnam Vietnamese Wales Welsh Yemen Yemeni Zambia Zambian Zimbabwe Zimbabwean Åland",
        )
    ).split()
)

GEOGRAPHIC_PROPER_NOUN_PHRASES: Final[frozenset[str]] = frozenset(
    (
        "American Samoa",
        "Antigua and Barbuda",
        "Atlantic Ocean",
        "Bosnia and Herzegovina",
        "British Virgin Islands",
        "Buenos Aires",
        "Burkina Faso",
        "Cabo Verde",
        "Cape Town",
        "Cape Verde",
        "Cayman Islands",
        "Central African Republic",
        "Central America",
        "Central Asia",
        "Central Europe",
        "Cook Islands",
        "Costa Rica",
        "Costa Rican",
        "Cote d'Ivoire",
        "Czech Republic",
        "Côte d'Ivoire",
        "Democratic People's Republic of Korea",
        "Democratic Republic of the Congo",
        "Dominican Republic",
        "East Africa",
        "East Asia",
        "East Timor",
        "Eastern Europe",
        "El Salvador",
        "Equatorial Guinea",
        "European Union",
        "Falkland Islands",
        "Faroe Islands",
        "French Guiana",
        "French Polynesia",
        "Great Britain",
        "Guinea-Bissau",
        "Holy See",
        "Hong Kong",
        "Indian Ocean",
        "Isle of Man",
        "Ivory Coast",
        "Korea Republic",
        "Kuala Lumpur",
        "Latin America",
        "Los Angeles",
        "Marshall Islands",
        "Mediterranean Sea",
        "Middle East",
        "New Caledonia",
        "New Delhi",
        "New South Wales",
        "New York",
        "New Zealand",
        "North Africa",
        "North America",
        "North Korea",
        "North Macedonia",
        "Northern Europe",
        "Northern Ireland",
        "Northern Mariana Islands",
        "Pacific Ocean",
        "Papua New Guinea",
        "Puerto Rico",
        "Republic of Ireland",
        "Republic of Korea",
        "Republic of Moldova",
        "Republic of the Congo",
        "Russian Federation",
        "Saint Kitts and Nevis",
        "Saint Lucia",
        "Saint Vincent and the Grenadines",
        "San Marino",
        "Sao Tome and Principe",
        "Saudi Arabia",
        "Sierra Leone",
        "Sint Maarten",
        "Solomon Islands",
        "South Africa",
        "South African",
        "South America",
        "South Asia",
        "South East Asia",
        "South Korea",
        "South Sudan",
        "Southeast Asia",
        "Southern Africa",
        "Southern Europe",
        "Sri Lanka",
        "Sri Lankan",
        "State of Palestine",
        "São Tomé and Príncipe",
        "Timor Leste",
        "Trinidad and Tobago",
        "Turks and Caicos",
        "Turks and Caicos Islands",
        "U.S. Virgin Islands",
        "United Arab Emirates",
        "United Kingdom",
        "United Republic of Tanzania",
        "United States",
        "Vatican City",
        "Wallis and Futuna",
        "West Africa",
        "Western Australia",
        "Western Europe",
        "Western Sahara",
    )
)

_PartCaseRule = Literal["first", "internal", "connector"]


def _normalize_phrase_token(token: str) -> str:
    return token.replace("\u2019", "'").casefold()


def _part_case_rule(part: str) -> _PartCaseRule:
    if part and part[0].isupper():
        return "first"
    if any(ch.isupper() for ch in part):
        return "internal"
    return "connector"


def _matches_part_case(core: str, rule: _PartCaseRule) -> bool:
    if rule == "connector":
        return True
    if not core:
        return False
    if rule == "first":
        return core[0].isupper()
    return any(ch.isupper() for ch in core)


def index_phrases(
    phrases: Iterable[str],
) -> tuple[dict[tuple[str, ...], tuple[_PartCaseRule, ...]], tuple[int, ...]]:
    """Build normalized lookup table and descending length schedule for multi-word proper-noun phrases."""
    phrases_by_key: dict[tuple[str, ...], tuple[_PartCaseRule, ...]] = {
        tuple(_normalize_phrase_token(part) for part in phrase.split()): tuple(
            _part_case_rule(part) for part in phrase.split()
        )
        for phrase in phrases
    }
    phrase_lengths = tuple(sorted({len(phrase) for phrase in phrases_by_key}, reverse=True))
    return phrases_by_key, phrase_lengths


_SINGLE_CASEFOLD: Final[frozenset[str]] = frozenset(
    name.casefold() for name in GEOGRAPHIC_PROPER_NOUNS
)
_PHRASES_BY_KEY, _PHRASE_LENGTHS = index_phrases(GEOGRAPHIC_PROPER_NOUN_PHRASES)


def _strip_possessive(core: str) -> str:
    if len(core) > 2 and core[-2:] in ("'s", "\u2019s"):
        return core[:-2]
    return core


def is_geographic_proper_noun(core: str) -> bool:
    """Return True when a capitalized token matches a known single-word geographic proper noun."""
    if not core or not core[0].isupper():
        return False
    return _strip_possessive(core).casefold() in _SINGLE_CASEFOLD


def phrase_word_indices(
    chunks: list[str],
    split_affixes: Callable[[str], tuple[str, str, str]],
    *,
    phrases_by_key: Mapping[tuple[str, ...], tuple[_PartCaseRule, ...]],
    phrase_lengths: tuple[int, ...],
) -> set[int]:
    """Return non-connector chunk indices covered by matching multi-word proper-noun phrases."""
    word_pos = [idx for idx, chunk in enumerate(chunks) if chunk and not chunk.isspace()]
    protected: set[int] = set()
    for pos_i in range(len(word_pos)):
        for length in phrase_lengths:
            if pos_i + length > len(word_pos):
                continue
            idxs = word_pos[pos_i : pos_i + length]
            if any(split_affixes(chunks[idx])[2] for idx in idxs[:-1]):
                continue
            cores = [split_affixes(chunks[idx])[1] for idx in idxs]
            key = tuple(
                _normalize_phrase_token(_strip_possessive(core) if k == length - 1 else core)
                for k, core in enumerate(cores)
            )
            rules = phrases_by_key.get(key)
            if rules is None:
                continue
            if not all(
                _matches_part_case(core, rule) for core, rule in zip(cores, rules, strict=True)
            ):
                continue
            protected.update(
                idx for idx, rule in zip(idxs, rules, strict=True) if rule != "connector"
            )
    return protected


def geographic_phrase_word_indices(
    chunks: list[str],
    split_affixes: Callable[[str], tuple[str, str, str]],
) -> set[int]:
    """Return non-connector chunk indices covered by matching geographic proper-noun phrases."""
    return phrase_word_indices(
        chunks,
        split_affixes,
        phrases_by_key=_PHRASES_BY_KEY,
        phrase_lengths=_PHRASE_LENGTHS,
    )

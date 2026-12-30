"""Structured proper-noun, eponym, and scientific designator lexicons for title casing."""

from __future__ import annotations

from typing import Final

WORLD_CITY_AND_REGION_PROPER_NOUNS: Final[frozenset[str]] = frozenset(
    " ".join(
        (
            "Aberdeen Abuja Accra Adelaide Ahmedabad Aleppo Alexandria Algiers Almaty Amman",
            "Amsterdam Anatolia Ankara Antwerp Astana Athens Atlanta Auckland Austin Baghdad",
            "Baku Bali Baltimore Bandung Bangalore Bangkok Barcelona Basel Bavaria Beijing",
            "Beirut Belfast Belgrade Bengaluru Bergen Berlin Bern Bethlehem Bilbao Birmingham",
            "Bogota Bogotá Bohemia Bologna Bombay Bonn Bordeaux Boston Brasilia Brasília",
            "Bratislava Brighton Brisbane Bristol Brno Brooklyn Bruges Brussels Bucharest",
            "Budapest Buenos Busan Cairo Calgary California Cambridge Canberra Cancun Cancún",
            "Canton Caracas Cardiff Casablanca Catalonia Caucasus Cebu Charlotte Chengdu",
            "Chennai Chicago Chisinau Chittagong Chongqing Christchurch Cincinnati Cleveland",
            "Cologne Colombo Colorado Copenhagen Cork Cornwall Coventry Crimea Curitiba",
            "Dakar Dallas Damascus Delhi Denver Detroit Devon Dhaka Doha Dorset Dresden",
            "Dubai Dublin Dunedin Durban Dusseldorf Düsseldorf Edinburgh Edmonton Eindhoven",
            "Essex Exeter Firenze Flanders Florence Florida Fortaleza Frankfurt Fukuoka",
            "Galway Gdansk Gdańsk Geneva Genoa Ghent Glasgow Gothenburg Granada Graz",
            "Guadalajara Guangzhou Haifa Halifax Hamburg Hampshire Hangzhou Hanoi Harare",
            "Harbin Havana Heidelberg Helsinki Hiroshima Hobart Hollywood Houston Hyderabad",
            "Illinois Incheon Indianapolis Innsbruck Isfahan Islamabad Istanbul Izmir Jaipur",
            "Jakarta Jeddah Jerusalem Johannesburg Kabul Kampala Karachi Kathmandu Kaohsiung",
            "Kent Kharkiv Khartoum Kiev Kigali Kolkata Krakow Kraków Kyiv Kyoto Köln",
            "Lagos Lahore Lancashire Lausanne Leeds Leicester Leipzig Levant Lille Lima",
            "Lisbon Liverpool Ljubljana Lombardy Lucknow Lusaka Lviv Lyon Madrid Maghreb",
            "Malmo Malmö Manchester Manhattan Manila Manitoba Marseille Massachusetts",
            "Mecca Medellin Medellín Medina Memphis Mesopotamia Miami Michigan Milan Milano",
            "Milwaukee Minneapolis Minsk Mombasa Monterrey Montevideo Montreal Montréal",
            "Moravia Moscow Mumbai Munich München Muscat Nagoya Nairobi Nanjing Nantes",
            "Naples Napoli Nashville Nazareth Newcastle Norfolk Normandy Nottingham",
            "Nuremberg Oakland Odesa Odessa Ohio Okinawa Ontario Oregon Orlando Osaka",
            "Oslo Ottawa Oxford Palermo Patagonia Peking Penang Pennsylvania Perth Peshawar",
            "Philadelphia Pittsburgh Portland Porto Prague Pretoria Provence Pune Pyongyang",
            "Qingdao Quebec Québec Queensland Quito Rabat Raleigh Rangoon Rawalpindi Recife",
            "Reykjavik Riga Riyadh Roma Rome Rotterdam Sahel Salzburg Santiago Sapporo",
            "Sardinia Saskatchewan Seattle Seoul Seville Shanghai Sheffield Shenzhen Shiraz",
            "Siberia Sicily Silesia Sofia Somerset Soweto Strasbourg Stuttgart Surrey",
            "Sussex Suzhou Swansea Taipei Tallinn Tampa Tashkent Tasmania Tbilisi Tehran",
            "Texas Thessaloniki Tianjin Tijuana Toulouse Transylvania Tripoli Turin Tuscany",
            "Ulaanbaatar Utrecht Valencia Vancouver Venezia Venice Vienna Vientiane Vilnius",
            "Virginia Warsaw Warwick Washington Weimar Wellington Wiltshire Winnipeg",
            "Wroclaw Wuhan Xian Xi'an Yangon Yerevan Yokohama York Yorkshire Zagreb",
            "Zurich Zürich",
        )
    ).split()
)

GEOPOLITICAL_AND_HISTORICAL_PROPER_NOUNS: Final[frozenset[str]] = frozenset(
    " ".join(
        (
            "Abbasid Aboriginal Afrikaans Amharic Anglican Anglicanism Anglo-Saxon Apartheid",
            "Arabic Aramaic Assyrian Athenian Auschwitz Aztec Babylonian Baptist Basque",
            "Bengali Bhopal Bible Bolshevik Bolsheviks Brexit Brexiteer Brexiteers Buddhism",
            "Buddhist Bundestag Byzantine Calvinism Calvinist Cantonese Carolingian",
            "Carthaginian Catalan Catholic Catholicism Celtic Cherokee Chernobyl Christian",
            "Christianity Confucian Confucianism Daoism Daoist Darfur Edwardian Elizabethan",
            "Enlightenment Esperanto Etruscan Euroland Eurosceptic Euroscepticism",
            "Euroskeptic Euroskepticism Eurozone Farsi Fatimid Flemish Fukushima Gaelic",
            "Gaullism Gaullist Gestapo Gettysburg Greco Grexit Gulag Gupta Habsburg",
            "Hapsburg Hausa Hebrew Hellenistic Hindi Hindu Hinduism Holocaust Inca Incan",
            "Inuit Islam Islamic Jacobean Jain Jainism Jewish Judaism Keynesian",
            "Keynesianism Knesset Koran Kremlin Kurdish Lakota Latin Leninism Leninist",
            "Lutheran Maastricht Mamluk Mandarin Maoism Maoist Maori Māori Marxism Marxist",
            "Maurya Maya Mayan Medicaid Medicare Meiji Menshevik Merovingian Methodist",
            "Ming Mughal Muslim Muslims Navajo Nazi Nazism Norman Norse Obamacare Olmec",
            "Ottoman Pashto Pentagon Peronism Peronist Phoenician Politburo Potsdam",
            "Presbyterian Protestant Protestantism Punjabi Qing Quaker Quechua Quran",
            "Qur'an Reaganism Reaganomics Reformation Renaissance Roman Romanov Romans",
            "Safavid Sami Sámi Sanskrit Schengen Shinto Shia Shiite Shoah Sikh Sikhism",
            "Sioux Spartan Srebrenica Stalinism Stalinist Stonewall Stuart Sufi Sufism",
            "Sumerian Sunni Swahili Talmud Tamil Taoism Taoist Telugu Thatcherism",
            "Thatcherite Tiananmen Tokugawa Torah Treblinka Trotskyism Trotskyist Tudor",
            "Umayyad Urdu Versailles Victorian Viking Vikings Watergate Waterloo Wehrmacht",
            "Westminster Westphalia Westphalian Whitehall Xhosa Yalta Yiddish Yoruba",
            "Zionism Zionist Zoroastrian Zulu",
        )
    ).split()
)

EPONYM_PROPER_NOUNS: Final[frozenset[str]] = frozenset(
    " ".join(
        (
            "Addison Alzheimer Archimedes Arendt Aristotelian Aristotle Asperger Avogadro",
            "Banach Bayes Bayesian Behcet Behçet Bernoulli Boltzmann Bourdieu Bourdieusian",
            "Brugada Burkitt Chaucer Chaucerian Chomsky Chomskyan Copernican Copernicus",
            "Coriolis Crohn Cushing Darwin Darwinian Derrida Derridean Descartes",
            "Cartesian Dickens Dickensian Dirac Durkheim Durkheimian Eichmann Einstein",
            "Euclid Euclidean Euler Fermat Feynman Foucault Foucauldian Fourier Freud",
            "Freudian Galilean Galileo Gaussian Godel Gödel Gramsci Gramscian Habermas",
            "Habermasian Hashimoto Hawking Hegel Hegelian Heisenberg Higgs Hilbert",
            "Hippocrates Hippocratic Hodgkin Huntington Kafka Kafkaesque Kant Kantian",
            "Kaposi Kepler Keynes Korsakoff Kuhn Kuhnian Laplace Laplacian Lenin",
            "Machiavelli Machiavellian Malthus Malthusian Mao Marfan Markov Marx",
            "Mendel Mendelian Meniere Ménière Navier Newton Newtonian Nietzsche",
            "Nietzschean Noether Orwell Orwellian Pareto Parkinson Pasteur Pavlov",
            "Pavlovian Piaget Piagetian Planck Plato Platonic Poisson Popper Popperian",
            "Pythagoras Pythagorean Rawls Rawlsian Raynaud Reagan Reye Ricardian Riemann",
            "Riemannian Schrodinger Schrödinger Schumpeter Schumpeterian Shakespeare",
            "Shakespearean Sjogren Sjögren Socrates Socratic Stalin Sydenham Thatcher",
            "Tourette Turing Vygotsky Vygotskian Weber Weberian Wernicke Wittgenstein",
            "Wittgensteinian",
        )
    ).split()
)

POSSESSIVE_ONLY_EPONYM_STEMS: Final[frozenset[str]] = frozenset(
    " ".join(
        (
            "adam arrow bell bentham boyle charles coase down faraday gini graves hobbes",
            "hooke hume koch leibniz locke lorenz maxwell moore nash ohm piketty ricardo",
            "rousseau sen shannon skinner snell spinoza stiglitz stokes taylor",
        )
    ).split()
)

EXTRA_PROPER_NOUN_PHRASES: Final[frozenset[str]] = frozenset(
    (
        "Addis Ababa",
        "American Revolution",
        "Arab Spring",
        "Bank of England",
        "Bell Palsy",
        "Berlin Wall",
        "Bill of Rights",
        "Black Death",
        "Bretton Woods",
        "Capitol Hill",
        "Cold War",
        "Cultural Revolution",
        "District of Columbia",
        "Down Syndrome",
        "Downing Street",
        "Euro Area",
        "European Central Bank",
        "European Commission",
        "European Parliament",
        "Federal Reserve",
        "First World War",
        "French Revolution",
        "Gaza Strip",
        "Geneva Convention",
        "Geneva Conventions",
        "Global North",
        "Global South",
        "Great Depression",
        "Ho Chi Minh City",
        "House of Commons",
        "House of Lords",
        "Industrial Revolution",
        "International Monetary Fund",
        "Iron Curtain",
        "Kansas City",
        "Kyoto Protocol",
        "Las Vegas",
        "Magna Carta",
        "Marshall Plan",
        "Mexico City",
        "Middle Ages",
        "New Hampshire",
        "New Jersey",
        "New Mexico",
        "New Orleans",
        "North Carolina",
        "North Dakota",
        "Nuremberg Trials",
        "Paris Agreement",
        "Peace of Westphalia",
        "Phnom Penh",
        "Quebec City",
        "Rhode Island",
        "Rio de Janeiro",
        "Russian Revolution",
        "Saint Louis",
        "Saint Petersburg",
        "Salt Lake City",
        "San Antonio",
        "San Diego",
        "San Francisco",
        "San Jose",
        "Sao Paulo",
        "Schengen Area",
        "Second World War",
        "Silicon Valley",
        "South Carolina",
        "South Dakota",
        "St Louis",
        "St Petersburg",
        "Sub-Saharan Africa",
        "Supreme Court",
        "São Paulo",
        "Tel Aviv",
        "The Hague",
        "Treaty of Maastricht",
        "Treaty of Versailles",
        "Treaty of Westphalia",
        "United Nations",
        "Wall Street",
        "West Bank",
        "West Virginia",
        "White House",
        "World Bank",
        "World Health Organization",
        "World Trade Organization",
    )
)

SINGLE_LETTER_DESIGNATOR_STEMS: Final[frozenset[str]] = frozenset(
    " ".join(
        (
            "allele alleles annex annexes antigen antigens apolipoprotein appendix",
            "appendices article articles axiom blood category categories chapter chapters",
            "chromosome chromosomes clade clades class classes clause clauses cohort",
            "cohorts enzyme enzymes exhibit exhibits factor factors fig figs figure",
            "figures grade grades group groups haemophilia hemophilia hepatitis",
            "immunoglobulin influenza interleukin isoform isoforms lemma option options",
            "panel panels paragraph paragraphs part parts phase phases protein proteins",
            "receptor receptors scenario scenarios schedule schedules section sections",
            "series serotype serotypes stage stages strain strains subclause subclauses",
            "subparagraph subparagraphs subtype subtypes table tables theorem tier tiers",
            "toxin toxins type types variant variants vitamin vitamins vol volume volumes",
        )
    ).split()
)

VERB_CAPABLE_A_STEMS: Final[frozenset[str]] = frozenset(
    "figure grade group part schedule section stage table type".split()
)

HYPHENATED_LETTER_DESIGNATOR_PAIRS: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("A", "level"),
        ("A", "levels"),
        ("B", "cell"),
        ("B", "cells"),
        ("B", "lymphocyte"),
        ("B", "lymphocytes"),
        ("C", "reactive"),
        ("C", "section"),
        ("C", "sections"),
        ("C", "terminal"),
        ("D", "day"),
        ("D", "dimer"),
        ("F", "test"),
        ("F", "tests"),
        ("G", "force"),
        ("G", "protein"),
        ("G", "proteins"),
        ("H", "bond"),
        ("H", "bonds"),
        ("J", "curve"),
        ("K", "pop"),
        ("L", "shaped"),
        ("M", "phase"),
        ("M", "theory"),
        ("N", "body"),
        ("N", "terminal"),
        ("O", "ring"),
        ("O", "rings"),
        ("Q", "value"),
        ("Q", "values"),
        ("R", "squared"),
        ("S", "phase"),
        ("S", "shaped"),
        ("T", "cell"),
        ("T", "cells"),
        ("T", "helper"),
        ("T", "lymphocyte"),
        ("T", "lymphocytes"),
        ("T", "shaped"),
        ("T", "shirt"),
        ("T", "shirts"),
        ("U", "shaped"),
        ("U", "turn"),
        ("U", "turns"),
        ("V", "shaped"),
        ("X", "linked"),
        ("X", "ray"),
        ("X", "rays"),
        ("Y", "linked"),
        ("Y", "shaped"),
        ("Z", "score"),
        ("Z", "scores"),
    }
)

MIXED_CASE_ACRONYMS: Final[dict[str, str]] = {
    "FMRI": "fMRI",
    "MRNA": "mRNA",
}

BINOMIAL_SPECIES_PAIRS: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("arabidopsis", "thaliana"),
        ("bacillus", "subtilis"),
        ("caenorhabditis", "elegans"),
        ("danio", "rerio"),
        ("drosophila", "melanogaster"),
        ("escherichia", "coli"),
        ("homo", "sapiens"),
        ("mus", "musculus"),
        ("mycobacterium", "tuberculosis"),
        ("oryza", "sativa"),
        ("plasmodium", "falciparum"),
        ("pseudomonas", "aeruginosa"),
        ("saccharomyces", "cerevisiae"),
        ("staphylococcus", "aureus"),
        ("zea", "mays"),
    }
)

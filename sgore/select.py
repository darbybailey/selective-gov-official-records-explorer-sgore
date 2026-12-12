"""Marks the records that this explorer selects for.

A mark is a hint that a person should look at the record. It is made only from the words of the
title, the summary and the type line of the record, so it can be wrong in both directions: a marked record may not matter,
and a record that matters may carry no mark. Edit the lists below to change what is selected.
"""
import re

# Georgia is left out because it is also the name of a country.
US_STATES = [
    "Alabama", "Alaska", "Arizona", "Arkansas", "Colorado", "Connecticut", "Delaware", "Florida", "Hawaii", "Idaho",
    "Illinois", "Indiana", "Iowa", "Kansas", "Kentucky", "Louisiana", "Maine", "Maryland", "Massachusetts",
    "Michigan", "Minnesota", "Mississippi", "Missouri", "Montana", "Nebraska", "Nevada", "New Hampshire",
    "New Jersey", "New Mexico", "New York", "North Carolina", "North Dakota", "Ohio", "Oklahoma", "Oregon",
    "Pennsylvania", "Rhode Island", "South Carolina", "South Dakota", "Tennessee", "Texas", "Utah", "Vermont",
    "Virginia", "Washington", "West Virginia", "Wisconsin", "Wyoming",
    # the same states as written in Spanish and Portuguese
    "Nueva York", "Nuevo México", "Nueva Jersey", "Carolina del Norte", "Carolina del Sur", "Dakota del Norte",
    "Dakota del Sur", "Luisiana", "Pensilvania", "Nova York", "Novo México", "Nova Jersey", "Carolina do Norte",
    "Carolina do Sul", "Flórida", "Califórnia", "Pensilvânia",
]

ANY_CASE = re.IGNORECASE | re.UNICODE


def _any(patterns, flags=ANY_CASE):
    return re.compile("|".join("(?:%s)" % p for p in patterns), flags)


UNITED_STATES = [
    # Mexico's own official name is Estados Unidos Mexicanos, so those words are not counted.
    _any([r"\bunited states\b", r"\bestados unidos\b(?!\s+mexicanos)", r"\b[ée]tats-unis\b(?!\s+(?:du\s+mexique|mexicains))",
          r"\bstany zjednoczone\b(?!\s+meksyku)",
          r"\bstan[óo]w zjednoczonych\b", r"\bstanami zjednoczonymi\b", r"\bvereinigten? staaten\b", r"\bstati uniti\b",
          r"\bverenigde staten\b", r"\bamerika birleşik devletleri\b", "美国", "美利坚",
          r"\bсоедин[её]нны(?:е|х|м|ми) штат", r"\bförenta staterna\b", r"\bamerikas förenta stater\b", r"\bamerikas savienot",
          r"\bsjedinjen\w* američk\w* držav", "アメリカ合衆国", "米国"]),
    _any([r"\bUSA\b", r"\bU\.S\.", r"\bEE\. ?UU\.", r"\bСША\b"], re.UNICODE),  # these are matched in capital letters only
]
# An agreement made at the United Nations is named for New York in every gazette, so New York is not counted
# when the words before it say that something was made, signed or adopted there.
MADE_THERE = ["hecho en ", "hecha en ", "hechos en ", "hechas en ", "firmado en ", "firmada en ", "adoptado en ", "adoptada en ",
              "done at ", "done in ", "signed at ", "signed in ", "adopted at ", "adopted in ", "fait à ", "faite à ",
              "signé à ", "signée à ", "adopté à ", "adoptée à ", "feito em ", "feita em ", "assinado em ", "assinada em "]
NOT_MADE_THERE = "".join("(?<!%s)" % re.escape(words) for words in MADE_THERE + [words.capitalize() for words in MADE_THERE])
NEW_YORK = ["New York", "Nueva York", "Nova York", "Nova Iorque"]
A_US_STATE = [
    # Baja California is a state of Mexico, so California is not counted when it follows Baja.
    _any([r"\b(?:%s)\b" % "|".join(re.escape(s) for s in US_STATES if s not in NEW_YORK), r"(?<!Baja )\bCalifornia\b",
          NOT_MADE_THERE + r"\b(?:%s)\b" % "|".join(re.escape(s) for s in NEW_YORK)], re.UNICODE),
]
TRADE_MEASURE = [
    _any([r"\bdumping\b", r"anti-?dumping", r"\bcountervailing\b", r"\bsafeguard measures?\b", r"\btariffs?\b",
          r"\bcustoms dut(?:y|ies)\b", r"\bexport controls?\b", r"\bdual-use\b", r"\bspecial import measures act\b",
          r"\bimport (?:ban|suspension|restrictions?|quotas?)\b", r"\barancel(?:es|aria|arias|ario|arios)?\b",
          r"\bsalvaguardias?\b", r"\bderechos compensatorios\b", r"\bcuotas compensatorias\b", r"\bdoble uso\b",
          r"\bdireitos? antidumping\b", r"\bmedidas? compensat[óo]rias?\b", r"\bdroits? de douane\b",
          r"\bcontingents? tarifaires?\b", r"\bdouble usage\b", r"\bc[łl]a antydumpingowe\b",
          r"\bkontyngent(?:y|u|ów)? taryfow", r"\bzollkontingent", r"\beinfuhrz[oö]ll", r"\bausfuhrkontroll",
          r"\bdampinge\b", r"\bgümrük vergi", r"\bithalatta korunma\b", "关税", "反倾销", "反补贴", "出口管制", "两用物项",
          # Italian, Russian, Japanese and Swedish
          r"\bdazi(?:o)?\b", r"\bdoppio uso\b", r"\bcontingent[ei] tariffar", r"\bmisure di salvaguardia\b",
          r"антидемпингов", r"таможенн\w+ пошлин", r"компенсационн\w+ пошлин", r"экспортн\w+ контрол", r"двойного назначения",
          r"тарифн\w+ квот", "関税", "不当廉売", "輸出貿易管理", "輸出管理", "輸入割当",
          r"\bantidumpning", r"\bexportkontroll", r"\btullkvot", r"\btulltaxa", r"\bdubbla användningsområden\b"]),
]
MATERIALS_OR_STRUCTURES = [
    _any([r"\bsteel\b", r"\baceros?\b", r"\baços?\b", r"\baciers?\b", r"\bstal(?:i|ą|owe|owych|owy|owego)?\b", r"\bstahl",
          r"\balumini?um\b", r"\baluminio\b", r"\balumínio\b", r"\btitanium\b", r"\btitanio\b", r"\btitânio\b", r"\btitane\b",
          r"\btytan(?:u|owe|owych)?\b", r"\brare earths?\b", r"\btierras raras\b", r"\bterras raras\b", r"\bterres rares\b",
          r"\bziem rzadkich\b", r"\bseltenen? erden\b", r"\bcritical (?:raw )?(?:minerals?|materials?)\b",
          r"\bminerales críticos\b", r"\bminerais críticos\b", r"\bmatières premières critiques\b",
          r"\bkritischen? rohstoffen?\b", r"\blithium\b", r"\blitio\b", r"\blítio\b", r"\bgraphite\b", r"\bgrafito\b",
          r"\bgrafite\b", r"\bgallium\b", r"\bgermanium\b", r"\btungsten\b", r"\bcobalt\b", r"\bnickel\b", r"\bníquel\b",
          r"\bmagnesium\b", r"\bberyllium\b", r"\bsemiconductors?\b", r"\bsemiconductores\b", r"\bsemicondutor(?:es)?\b",
          r"\bsemi-conducteurs?\b", r"\bhalbleiter", r"\bpółprzewodnik", r"\balloys?\b", r"\bsuperalloys?\b",
          r"\baleaci(?:ón|ones)\b", r"\bcarbon fib(?:er|re)s?\b", r"\bfibra de carbono\b", r"\bfibres? de carbone\b",
          r"\bcomposite materials?\b", r"\bmateriales compuestos\b", r"\bmatériaux composites\b",
          r"\badditive manufacturing\b", r"\bfabricación aditiva\b", r"\bfabrication additive\b",
          r"\bceramics?\b", r"\bcerámic[ao]s?\b", r"\bcerâmic[ao]s?\b", r"\bcement\b", r"\bcemento\b", r"\bcimento\b",
          r"\bconcrete\b", r"\bhormigón\b", r"\bpolymers?\b", r"\bpolímeros?\b", r"\bpolymères?\b", r"\bpolimer(?:y|ów)?\b",
          r"\bçeli[kğ]", r"\balüminyum\b", r"\byarı ?iletken", "稀土", "钢铁", "半导体", "集成电路", "新材料", "碳纤维", "关键矿产",
          "有色金属",
          # Italian
          r"\bacciai[oi]?\b", r"\bsiderurgic", r"\balluminio\b", r"\bterre rare\b", r"\bmaterie prime critiche\b",
          r"\bsemiconduttor[ei]\b", r"\bfibr[ae] di carbonio\b", r"\bmateriali compositi\b", r"\bcalcestruzzo\b", r"\bmagnesio\b",
          r"\bnichel\b", r"\bcobalto\b", r"\btungsteno\b", r"\bleghe metalliche\b", r"\bpolimeri\b",
          # Russian (the element germanium is left out, because its word is also the name of Germany)
          r"\bсталь\b", r"\bстальн", r"алюмини", r"\bтитан(?:а|ов|овых|овые|овой)?\b", r"редкоземельн", r"полупроводник",
          r"\bлити[йяю]\b", r"\bграфит", r"композитн", r"\bсплав(?:ы|ов|а)?\b", r"\bцемент", r"углеродн\w+ волок", r"вольфрам",
          r"\bникел[ья]\b", r"\bкобальт", r"\bмагни[йя]\b", r"берилли", r"металлурги", r"цветн\w+ металл", r"черн\w+ металл",
          # Japanese
          "鉄鋼", "アルミニウム", "チタン", "レアアース", "希土類", "半導体", "リチウム", "黒鉛", "炭素繊維", "重要鉱物", "セメント", "合金", "複合材料",
          "マグネシウム", "ニッケル", "コバルト", "タングステン", "ガリウム", "ゲルマニウム",
          # Swedish, Croatian and Latvian
          r"\bstål\b", r"\btitan\b", r"\bsällsynta jordartsmetaller\b", r"\bhalvledar", r"\blitium\b", r"\bgrafit\b",
          r"\bkritiska råmaterial\b", r"\bbetong\b", r"\blegering", r"\bkolfiber", r"\bkompositmaterial",
          r"\bčeli[kč]", r"\baluminij", r"\bpoluvodič", r"\btēraud", r"\balumīnij", r"\bpusvadītāj"]),
]
AEROSPACE = [
    _any([r"\baerospace\b", r"\baeroespacial(?:es)?\b", r"\baérospatial(?:e|es|aux)?\b", r"\baeronautics?\b",
          r"\baeronáutic[ao]s?\b", r"\baéronautiques?\b", r"\bspacecraft\b", r"\bsatellites?\b", r"\bsatélites?\b",
          r"\bsatelliten\b", r"\blaunch vehicles?\b", r"\bluft- und raumfahrt", r"\braumfahrt", r"\blotnicz(?:y|a|e|ego|ych)\b",
          r"\bkosmiczn", r"\bhavacılık\b", r"\buydu(?:lar)?\b", "航空航天", "航天", "卫星",
          # Italian, Russian, Japanese and Swedish
          r"\baerospazial", r"\bsatellit[ei]\b", r"\bspazial[ei]\b", r"космическ", r"авиационн", r"\bспутник",
          "航空宇宙", "宇宙", "人工衛星", "航空機", r"\brymd(?:en|verksamhet|farkost|lag)", r"\bsatellit(?:er)?\b", r"\bluftfart"]),
]

MARKS = (
    ("names_the_united_states", UNITED_STATES, False),
    ("names_a_us_state", A_US_STATE, False),
    ("trade_measure", TRADE_MEASURE, True),
    ("materials_or_structures", MATERIALS_OR_STRUCTURES, True),
    ("aerospace", AEROSPACE, True),
)


def marks(rec):
    """Return the list of marks for one record."""
    text = "%s %s %s" % (rec.get("title", ""), rec.get("summary", ""), rec.get("type", ""))
    from_united_states = rec.get("region") == "United States"
    found = []
    for name, patterns, applies_to_united_states in MARKS:
        if from_united_states and not applies_to_united_states:
            continue
        if any(p.search(text) for p in patterns):
            found.append(name)
    return found

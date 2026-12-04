"""Marks the records that this explorer selects for.

A mark is a hint that a person should look at the record. It is made only from the words of the
title and the summary, so it can be wrong in both directions: a marked record may not matter,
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
    _any([r"\bunited states\b", r"\bestados unidos\b", r"\b[ée]tats-unis\b", r"\bstany zjednoczone\b",
          r"\bstan[óo]w zjednoczonych\b", r"\bstanami zjednoczonymi\b", r"\bvereinigten? staaten\b", r"\bstati uniti\b"]),
    _any([r"\bUSA\b", r"\bEE\. ?UU\."], re.UNICODE),  # these two are matched in capital letters only
]
A_US_STATE = [
    # Baja California is a state of Mexico, so California is not counted when it follows Baja.
    _any([r"\b(?:%s)\b" % "|".join(re.escape(s) for s in US_STATES), r"(?<!Baja )\bCalifornia\b"], re.UNICODE),
]
TRADE_MEASURE = [
    _any([r"anti-?dumping", r"\bcountervailing\b", r"\bsafeguard measures?\b", r"\btariffs?\b", r"\bcustoms dut(?:y|ies)\b",
          r"\bexport controls?\b", r"\bimport (?:ban|suspension|restrictions?|quotas?)\b", r"\barancel(?:es|aria|arias|ario|arios)?\b",
          r"\bsalvaguardias?\b", r"\bderechos compensatorios\b", r"\bcuotas compensatorias\b", r"\bdireitos? antidumping\b",
          r"\bmedidas? compensat[óo]rias?\b", r"\bdroits? de douane\b", r"\bc[łl]a antydumpingowe\b", r"\bkontyngent(?:y|u|ów)? taryfow"]),
]
MATERIALS_OR_STRUCTURES = [
    _any([r"\bsteel\b", r"\baceros?\b", r"\baços?\b", r"\baciers?\b", r"\bstal(?:i|ą|owe|owych|owy|owego)?\b", r"\bstahl",
          r"\balumini?um\b", r"\baluminio\b", r"\balumínio\b", r"\btitanium\b", r"\btitanio\b", r"\btitânio\b",
          r"\btytan(?:u|owe|owych)?\b", r"\brare earths?\b", r"\btierras raras\b", r"\bterras raras\b", r"\bterres rares\b",
          r"\bziem rzadkich\b", r"\bcritical (?:raw )?(?:minerals?|materials?)\b", r"\bminerales críticos\b",
          r"\bminerais críticos\b", r"\blithium\b", r"\blitio\b", r"\blítio\b", r"\bgraphite\b", r"\bgrafito\b",
          r"\bgrafite\b", r"\bgallium\b", r"\bgermanium\b", r"\btungsten\b", r"\bcobalt\b", r"\bnickel\b", r"\bníquel\b",
          r"\bsemiconductors?\b", r"\bsemiconductores\b", r"\bsemicondutor(?:es)?\b", r"\bpółprzewodnik",
          r"\bcarbon fib(?:er|re)s?\b", r"\bfibra de carbono\b", r"\bcomposite materials?\b", r"\bmateriales compuestos\b",
          r"\bceramics?\b", r"\bcerámic[ao]s?\b", r"\bcerâmic[ao]s?\b", r"\bcement\b", r"\bcemento\b", r"\bcimento\b",
          r"\bconcrete\b", r"\bhormigón\b", r"\bpolymers?\b", r"\bpolímeros?\b", r"\bpolimer(?:y|ów)?\b"]),
]
AEROSPACE = [
    _any([r"\baerospace\b", r"\baeroespacial(?:es)?\b", r"\baeronautics?\b", r"\baeronáutic[ao]s?\b", r"\bspacecraft\b",
          r"\bsatellites?\b", r"\bsatélites?\b", r"\blaunch vehicles?\b", r"\blotnicz(?:y|a|e|ego|ych)\b", r"\bkosmiczn"]),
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
    text = "%s %s" % (rec.get("title", ""), rec.get("summary", ""))
    from_united_states = rec.get("region") == "United States"
    found = []
    for name, patterns, applies_to_united_states in MARKS:
        if from_united_states and not applies_to_united_states:
            continue
        if any(p.search(text) for p in patterns):
            found.append(name)
    return found

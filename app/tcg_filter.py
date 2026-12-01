from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Optional


def normalize_text(text: str | None) -> str:
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_like = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", ascii_like).strip().lower()


@dataclass(frozen=True)
class TcgClassification:
    game: str  # "pokemon" or "one_piece"
    language: Optional[str]


# Strong keywords identifying One Piece TCG
_ONE_PIECE_STRONG_PATTERNS = [
    re.compile(r"\bone[\s\-_]?piece\b", re.I),
    re.compile(r"\bop[\-\s]?(?:0[1-9]|1[0-9]|2[0-5])\b", re.I),
    re.compile(r"\beb[\-\s]?0[1-9]\b", re.I),
    re.compile(r"\bprb[\-\s]?0[1-9]\b", re.I),
    re.compile(r"\bst[\-\s]?(?:0[1-9]|1[0-9]|2[0-9]|30)\b", re.I),
]

_ONE_PIECE_CONTEXT_WORDS = (
    "tcg",
    "card",
    "carte",
    "booster",
    "display",
    "deck",
    "starter",
    "bandai",
    "sleeve",
    "pochette",
    "binder",
    "classeur",
    "coffret",
    "tin",
    "box",
    "blister",
    "double pack",
    "illustrator",
    "premium",
    "playmat",
    "tapis",
    "acrylic",
)

# Strong keywords identifying Pokémon TCG
_POKEMON_STRONG_PATTERNS = [
    re.compile(r"\bpokemon\b", re.I),
    re.compile(r"\bpokeball\b|\bpoke\s+ball\b", re.I),
    re.compile(r"\bpikachu\b|\bdracaufeu\b|\bcharizard\b|\bevoli\b|\beevee\b|\bmewtwo\b|\brayquaza\b|\bectoplasma\b|\bgengar\b", re.I),
    re.compile(r"\bscarlet\s*&?\s*violet\b|\becarlate\s*(?:&|et)\s*violet\b", re.I),
    re.compile(r"\b(?:ev|sv)\s*0?[1-9](?:\.5)?\b|\b(?:ev|sv)\s*1[0-5](?:\.5)?\b", re.I),
    re.compile(r"\bterastal\b|\bprismatic\s+evolutions?\b|\bdestined\s+rivals\b|\bblack\s+bolt\b|\bwhite\s+flare\b|\bgem\s+pack\b|\b151\b.*\b(?:booster|display|etb|coffret|tin|box)\b", re.I),
]

# Other TCGs to exclude unless Pokémon or One Piece is explicitly present
_OTHER_TCG_EXCLUDE_PATTERNS = [
    re.compile(r"\b(?:yu[\-\s]?gi[\-\s]?oh|yugioh|ygo|lorcana|magic\s+the\s+gathering|disney\s+lorcana|dragon\s+ball|digimon|flesh\s+and\s+blood|star\s+wars\s+unlimited|weiss\s+schwarz|union\s+arena|gundam\s+card)\b", re.I),
]

# Obvious non-TCG noise items that can appear on general nouveautes/coming-soon pages
_NON_TCG_EXCLUDE_PATTERNS = [
    re.compile(r"\b(?:briquet|cendrier|bong|chicha|charbon|grinder|feuille\s+a\s+rouler|filtre\s+tabac|e-?liquide|puff|vape|cigaret|snus|cbd)\b", re.I),
    re.compile(r"\b(?:boisson|soda|bonbon|chewing|confiserie|chocolat|energy\s+drink|ramen|nouilles|chips|biscuit)\b", re.I),
    re.compile(r"\b(?:chaussette|t-?shirt|sweat|casquette|bonnet|pyjama|slip|pantoufle|serviette|parapluie|mug|tasse|gourde|lampe|veilleuse|porte-?cles?|peluche|figurine\s+pop|funko)\b", re.I),
]

_TCG_OVERRIDE_WORDS = (
    "booster",
    "display",
    "etb",
    "elite trainer",
    "coffret dresseur",
    "coffret",
    "tripack",
    "duopack",
    "blister",
    "tin",
    "mini tin",
    "upc",
    "ultra premium",
    "starter",
    "deck",
    "tcg",
    "jcc",
    "carte",
    "cartes",
    "card",
    "cards",
    "sleeve",
    "sleeves",
    "toploader",
    "binder",
    "classeur",
    "portfolio",
    "playmat",
    "tapis de jeu",
    "acrylic",
    "acrylique",
    "gem pack",
    "bundle",
    "build & battle",
    "avant-premiere",
    "prerelease",
    "double pack",
    "case",
    "box",
)

# Language patterns (ordered from most specific to generic)
_LANGUAGE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("FR", re.compile(r"(?:\b(?:fr|vf|francais|francaise|french)\b|\(fr\)|\[fr\])", re.I)),
    ("EN", re.compile(r"(?:\b(?:en|eng|us|uk|va|anglais|anglaise|english)\b|\(en\)|\[en\]|\(us\))", re.I)),
    ("JP", re.compile(r"(?:\b(?:jp|jpn|jap|japonais|japonaise|japanese)\b|\(jp\)|\[jp\]|\(jpn\))", re.I)),
    ("CN", re.compile(r"(?:\b(?:cn|chn|chs|cht|chinois|chinoise|chinese|s-chinese|t-chinese)\b|\(cn\)|\(chinois\)|\[cn\])", re.I)),
    ("KR", re.compile(r"(?:\b(?:kr|kor|coreen|coreenne|korean)\b|\(kr\)|\[kr\])", re.I)),
    ("DE", re.compile(r"(?:\b(?:de|ger|allemand|allemande|german)\b|\(de\)|\[de\])", re.I)),
    ("ES", re.compile(r"(?:\b(?:es|esp|espagnol|espagnole|spanish)\b|\(es\)|\[es\])", re.I)),
    ("IT", re.compile(r"(?:\b(?:it|ita|italien|italienne|italian)\b|\(it\)|\[it\])", re.I)),
]


def detect_language(title: str | None) -> Optional[str]:
    norm = normalize_text(title)
    if not norm:
        return None
    for code, pattern in _LANGUAGE_PATTERNS:
        if pattern.search(norm):
            return code
    return None


def _has_tcg_signal(text_norm: str, in_tcg_section: bool) -> bool:
    if in_tcg_section:
        return True
    return any(w in text_norm for w in _TCG_OVERRIDE_WORDS)


def _is_non_tcg_noise(text_norm: str, in_tcg_section: bool) -> bool:
    if any(w in text_norm for w in _TCG_OVERRIDE_WORDS):
        return False
    if in_tcg_section:
        # Even inside a TCG section, keep almost everything unless clearly smoker/candy/plush without TCG keywords
        return any(p.search(text_norm) for p in _NON_TCG_EXCLUDE_PATTERNS[:2])
    return any(p.search(text_norm) for p in _NON_TCG_EXCLUDE_PATTERNS)


def classify_tcg_product(
    title: str,
    brand: str | None = None,
    section: str | None = None,
    section_game_hint: str | None = None,
) -> Optional[TcgClassification]:
    """Classify whether a product belongs to One Piece TCG or Pokémon TCG.

    Returns TcgClassification(game, language) or None if the product is not relevant.
    """
    title_norm = normalize_text(title)
    brand_norm = normalize_text(brand)
    section_norm = normalize_text(section)
    combined = f"{title_norm} {brand_norm}".strip()
    if not combined:
        return None

    has_explicit_one_piece = "one piece" in combined or "one-piece" in combined or "onepiece" in combined
    has_explicit_pokemon = "pokemon" in combined

    if not has_explicit_one_piece and not has_explicit_pokemon:
        if any(p.search(combined) for p in _OTHER_TCG_EXCLUDE_PATTERNS):
            return None

    in_tcg_section = (
        section_game_hint in {"pokemon", "one_piece"}
        or any(k in section_norm for k in ("carte", "tcg", "pokemon", "one-piece", "one_piece", "one piece"))
    )

    # 1. One Piece check (explicit first so "One Piece" isn't overridden by anything else)
    one_piece_matched = False
    if "one piece" in combined or "one-piece" in combined or "onepiece" in combined:
        one_piece_matched = True
    elif in_tcg_section and any(p.search(combined) for p in _ONE_PIECE_STRONG_PATTERNS):
        one_piece_matched = True
    elif any(p.search(combined) for p in _ONE_PIECE_STRONG_PATTERNS[1:]) and any(
        w in combined for w in _ONE_PIECE_CONTEXT_WORDS
    ):
        one_piece_matched = True
    elif section_game_hint == "one_piece":
        one_piece_matched = True

    if one_piece_matched:
        if _is_non_tcg_noise(title_norm, in_tcg_section):
            return None
        if not _has_tcg_signal(combined, in_tcg_section) and "bandai" not in combined:
            # On general sections, ensure a "One Piece" item isn't a random non-TCG gadget
            if any(p.search(title_norm) for p in _NON_TCG_EXCLUDE_PATTERNS):
                return None
        return TcgClassification(game="one_piece", language=detect_language(title))

    # 2. Pokémon check
    pokemon_matched = False
    if "pokemon" in combined or "pokemon" in brand_norm:
        pokemon_matched = True
    elif section_game_hint == "pokemon":
        pokemon_matched = True
    elif in_tcg_section and any(p.search(combined) for p in _POKEMON_STRONG_PATTERNS):
        pokemon_matched = True
    elif any(p.search(combined) for p in _POKEMON_STRONG_PATTERNS) and _has_tcg_signal(combined, in_tcg_section):
        pokemon_matched = True

    if pokemon_matched:
        if _is_non_tcg_noise(title_norm, in_tcg_section):
            return None
        return TcgClassification(game="pokemon", language=detect_language(title))

    return None

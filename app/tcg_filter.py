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
    re.compile(r"\bst[\-\s]?(?:0[1-9]|1[0-9]|2[0-9]|3[0-5])\b", re.I),
]

_ONE_PIECE_CONTEXT_WORDS = (
    "tcg",
    "jcc",
    "card game",
    "card",
    "carte",
    "cartes",
    "booster",
    "display",
    "deck",
    "starter",
    "bandai",
    "sleeve",
    "sleeves",
    "pochette",
    "binder",
    "classeur",
    "range-cartes",
    "coffret",
    "tin",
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
    re.compile(r"\bpikachu\b|\bdracaufeu\b|\bcharizard\b|\bevoli\b|\beevee\b|\bmewtwo\b|\brayquaza\b|\bectoplasma\b|\bgengar\b|\bnoctali\b|\bumbreon\b", re.I),
    re.compile(r"\bscarlet\s*(?:&|et)\s*viole\w*\b|\becarlate\s*(?:&|et)\s*viole\w*\b", re.I),
    re.compile(r"\b(?:ev|sv|me)\s*0?[1-9](?:\.5)?\b|\b(?:ev|sv|me)\s*1[0-5](?:\.5)?\b", re.I),
    re.compile(r"\bterastal\b|\bprismatic\s+evolutions?\b|\bdestined\s+rivals\b|\bblack\s+bolt\b|\bwhite\s+flare\b|\bgem\s+pack\b|\binferno\s+x\b|\betb\b|\belite\s+trainer\b|\b151\b.*\b(?:booster|display|etb|coffret|tin|box)\b", re.I),
    re.compile(r"\bpack\s+partage\b|\bpokact[\-\s]?\d+\b", re.I),
]

# Other TCGs to exclude unless Pokémon or One Piece is explicitly present
_OTHER_TCG_EXCLUDE_PATTERNS = [
    re.compile(
        r"\b(?:yu[\-\s]?gi[\-\s]?oh|yugioh|ygo|lorcana|magic\s+the\s+gathering|disney\s+lorcana|"
        r"dragon\s+ball|digimon|flesh\s+and\s+blood|star\s+wars\s+unlimited|weiss\s+schwarz|"
        r"union\s+arena|gundam\s+card)\b",
        re.I,
    ),
]

# Unmistakable TCG card & accessory keywords that ALWAYS protect a real TCG item
_STRICT_TCG_PROTECT_PATTERNS = [
    re.compile(
        r"\b(?:booster|boosters|display|displays|etb|elite\s+trainer|coffret\s+dresseur|kit\s+du\s+dresseur|"
        r"pokebox|poke[\s\-]?box|tripack|tri-?pack|duopack|duo-?pack|checklane|blister|mini[\s\-]?tin|"
        r"poke[\s\-]?ball\s+tin|upc|ultra[\s\-]?premium|starter\s+deck|deck\s+de\s+combat|battle\s+deck|deck\b|"
        r"tcg|jcc|card\s+game|range[\s\-]?cartes?|feuilles?\s+(?:de\s+)?classeur|proteges?[\s\-]?cartes?|"
        r"album\s+\d+\s+cases?|pour\s+\d+\s+cartes|"
        r"sleeves?|toploader|top[\s\-]?loader|binder|portfolio|playmat|tapis\s+de\s+jeu|"
        r"acrylic|acrylique|gem\s+pack|booster\s+bundle|build\s*&\s*battle|avant[\s\-]?premiere|"
        r"prerelease|double\s+pack|pack\s+partage)\b",
        re.I,
    ),
    re.compile(r"\b(?:op|eb|prb|st)[\-\s]?\d{2}\b", re.I),
    re.compile(r"\b(?:ev|sv|me)0?[1-9](?:\.5)?\b|\b(?:ev|sv|me)1[0-5](?:\.5)?\b", re.I),
]

# Format/product keywords identifying an actual TCG product or card accessory
# (prevents children's books like "Pokémon - Évoli" or "L'Épopée des neuf régions" from passing general searches)
_TCG_PRODUCT_FORMAT_PATTERN = re.compile(
    r"\b(?:booster|boosters|display|displays|etb|elite\s+trainer|coffret|coffrets|"
    r"pokebox|poke[\s\-]?box|tripack|tri-?pack|duopack|duo-?pack|checklane|blister|blisters|"
    r"tin|tins|mini[\s\-]?tin|upc|ultra[\s\-]?premium|deck|decks|starter|tcg|jcc|"
    r"card\s+game|trading\s+card|cartes?\s+a\s+jouer|cartes?\s+a\s+collectionner|"
    r"de\s+\d+\s+cartes|pour\s+\d+\s+cartes|range[\s\-]?cartes?|proteges?[\s\-]?cartes?|"
    r"feuilles?\s+(?:de\s+)?classeur|classeur|classeurs|binder|binders|portfolio|portfolios|"
    r"album\s+\d+\s+cases?|sleeves?|toploader|top[\s\-]?loader|playmat|tapis\s+de\s+jeu|"
    r"acrylic|acrylique|boitier|presentoir|bundle|pack\b|packs\b|combo|valisette|"
    r"kit\s+du\s+dresseur|avant[\s\-]?premiere|prerelease|gem\s+pack|build\s*&\s*battle|"
    r"box\b|illustration\b)\b",
    re.I,
)

# Non-TCG products (books, mangas, magazines, plushies, toys, pens, audio/high-tech, bags, store displays)
_NON_TCG_EXCLUDE_PATTERNS = [
    # Smoker / tobacco / vape
    re.compile(
        r"\b(?:briquet|cendrier|bong|chicha|charbon|grinder|feuille\s+a\s+rouler|"
        r"filtre\s+tabac|e-?liquide|puff|vape|cigaret|snus|cbd)\b",
        re.I,
    ),
    # Food / drinks
    re.compile(
        r"\b(?:boisson|soda|bonbon|chewing|confiserie|chocolat|energy\s+drink|ramen|nouilles|chips|biscuit)\b",
        re.I,
    ),
    # Books, mangas, comics, press, coloring, activity books, scratch cards, crafts, stickers, stationery & pens
    re.compile(
        r"\b(?:manga|mangas|tome|tomes|t\.?\s*\d{1,3}\b|livre|livres|maxi[\s\-]?livre|mini[\s\-]?livre|"
        r"roman|romans|bande\s+dessinee|bd\b|magazine|revue|coloriage|coloriages|"
        r"cherche[\s\-]et[\s\-]trou\w*|mes\s+scenes|bienvenue\s+a\s+paldea|"
        r"guide\s+officiel|geantissime\s+guide|encyclopedie|pokedex|dictionnaire|histoires?\b|contes?\b|"
        r"cahier\s+de\s+vacances|cahier\s+d['’]?activites?|jeux\s+et\s+activites|activites?\s+magiques?|"
        r"pinceau\s+magique|cartes?\s+a\s+gratter|masques?\s+a\s+gratter|masques?\s+de\s+fete|masques?\b|"
        r"premieres?\s+notions?|a\s+la\s+decouverte\s+de|epopee\s+des|physique\s+quantique|"
        r"agenda|calendrier|poster|posters|stickers?|autocollants?|album\s+panini|panini\s+manga|"
        r"glenat|kurokawa|hachette|pika\s+edition|kana\b|bibliotheque\s+(?:rose|verte)|"
        r"edition\s+originale|integrale|coffret\s+manga|"
        r"stylo|stylos|frixion|pilot\b|feutre|feutres|crayon|crayons|surligneur|gomme|taille[\s\-]?crayon|"
        r"carnet|bloc[\s\-]?notes?|papier\s+cadeau|enveloppe|papertoy|paper\s*crafts?|origamis?|maquette|a\s+creer)\b",
        re.I,
    ),
    # Toys, plushies, figurines, high-tech/audio, board games, bags/luggage, apparel, homeware, store PLV
    re.compile(
        r"\b(?:peluche|peluches|figurine|figurines|statuette|banpresto|funko|pop!(?!\s+series)|\bpop\b(?!\s+series)|"
        r"puzzle|puzzles|lego|mega\s+construx|mega\s+bloks|playmobil|"
        r"monopoly|uno\b|dobble|labyrinthe|cluedo|qui\s+est[\s\-]?ce|jeu\s+de\s+societe|jeu\s+de\s+plateau|"
        r"jeu\s+de\s+l['’]?oie|memory\b|ravensburger|dominos?|triominos|puissance\s+4|mille\s+bornes|"
        r"toupie|toupies|arene\s+de\s+combat|lanceur\b|"
        r"clip\s*['’]?n['’]?\s*go|battle\s+figure|dresseur\s+electronique|jouet|jouets|"
        r"ecouteur|ecouteurs|tws\b|casque\s+filaire|casque\s+audio|casque\s+bluetooth|kidsafe|"
        r"enceinte|chargeur|induction|powerbank|batterie\s+externe|cable\s+usb|coque\s+telephone|"
        r"manette|souris\b|tapis\s+de\s+souris|clavier\b|"
        r"plan\s+merchandising|tete\s+de\s+gondole|plv\b|kakemono|stop[\s\-]?rayon|affichette|"
        r"chaussette|chaussettes|t-?shirt|sweat|casquette|bonnet|pyjama|slip|pantoufle|"
        r"serviette|parapluie|mug|tasse|gourde|bouteille|verre|bol|assiette|lunch\s+box|boite\s+a\s+gouter|"
        r"lampe|veilleuse|reveil|montre|tirelire|coussin|plaid|couette|drap|"
        r"tote\s*bag|cabas|valise|valises|bagage|sac\s+a\s+dos|sac\s+de\s+voyage|sac\s+de\s+sport|"
        r"sac\s+bandouliere|sac\s+isotherme|sac\s+shopping|sac\s+reutilisable|"
        r"trousse|cartable|porte[\s\-]?cles?|porte[\s\-]?monnaie|portefeuille)\b",
        re.I,
    ),
]

# Language patterns — strict enough to avoid matching French words like "de" or "en"!
_LANGUAGE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("FR", re.compile(r"(?:\((?:fr|vf)\)|\[(?:fr|vf)\]|\b(?:vf|francais|francaise|french)\b|\bfr\s*$)", re.I)),
    ("EN", re.compile(r"(?:\((?:en|eng|us|uk|va)\)|\[(?:en|eng|us|uk)\]|\b(?:eng|anglais|anglaise|english)\b)", re.I)),
    ("JP", re.compile(r"(?:\((?:jp|jpn|jap)\)|\[(?:jp|jpn)\]|\b(?:jp|jpn|jap|japonais|japonaise|japanese)\b)", re.I)),
    ("CN", re.compile(r"(?:\((?:cn|chn|chs|cht|chinois)\)|\[(?:cn|chn)\]|\b(?:cn|chn|chs|cht|chinois|chinoise|chinese|s-chinese|t-chinese)\b)", re.I)),
    ("KR", re.compile(r"(?:\((?:kr|kor|coreen)\)|\[(?:kr|kor)\]|\b(?:kr|kor|coreen|coreenne|korean)\b)", re.I)),
    ("DE", re.compile(r"(?:\((?:de|ger|allemand)\)|\[(?:de|ger)\]|\b(?:ger|allemand|allemande|german|deutsch)\b)", re.I)),
    ("ES", re.compile(r"(?:\((?:es|esp)\)|\[(?:es|esp)\]|\b(?:esp|espagnol|espagnole|spanish)\b)", re.I)),
    ("IT", re.compile(r"(?:\((?:it|ita)\)|\[(?:it|ita)\]|\b(?:ita|italien|italienne|italian)\b)", re.I)),
]


def detect_language(title: str | None) -> Optional[str]:
    norm = normalize_text(title)
    if not norm:
        return None
    for code, pattern in _LANGUAGE_PATTERNS:
        if pattern.search(norm):
            return code
    return None


def _is_protected_tcg(text_norm: str) -> bool:
    return any(p.search(text_norm) for p in _STRICT_TCG_PROTECT_PATTERNS)


def _has_tcg_format(text_norm: str) -> bool:
    return _is_protected_tcg(text_norm) or bool(_TCG_PRODUCT_FORMAT_PATTERN.search(text_norm))


def _is_non_tcg_noise(text_norm: str) -> bool:
    # Real TCG products (boosters, displays, ETB, tins, decks, sleeves, range-cartes, etc.) are NEVER excluded!
    if _is_protected_tcg(text_norm):
        return False
    return any(p.search(text_norm) for p in _NON_TCG_EXCLUDE_PATTERNS)


def classify_tcg_product(
    title: str,
    brand: str | None = None,
    section: str | None = None,
    section_game_hint: str | None = None,
) -> Optional[TcgClassification]:
    """Classify whether a product belongs to One Piece TCG or Pokémon TCG.

    Returns TcgClassification(game, language) or None if the product is not relevant
    (e.g. books, mangas, plushies, toys, or other franchises).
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

    # Always filter obvious books, mangas, plushies, toys, and smoker items unless protected by a strict TCG keyword
    if _is_non_tcg_noise(combined):
        return None

    in_dedicated_tcg_section = any(
        k in section_norm for k in ("famille-pokemon", "cartes-a-jouer", "tcg", "card")
    )
    in_tcg_section = section_game_hint in {"pokemon", "one_piece"} or in_dedicated_tcg_section
    has_tcg_fmt = _has_tcg_format(combined)

    # 1. One Piece check
    one_piece_matched = False
    if has_explicit_one_piece and (in_dedicated_tcg_section or has_tcg_fmt):
        one_piece_matched = True
    elif in_tcg_section and any(p.search(combined) for p in _ONE_PIECE_STRONG_PATTERNS) and (
        in_dedicated_tcg_section or has_tcg_fmt
    ):
        one_piece_matched = True
    elif any(p.search(combined) for p in _ONE_PIECE_STRONG_PATTERNS[1:]) and any(
        w in combined for w in _ONE_PIECE_CONTEXT_WORDS
    ):
        one_piece_matched = True
    elif section_game_hint == "one_piece" and (in_dedicated_tcg_section or has_tcg_fmt):
        one_piece_matched = True

    if one_piece_matched:
        return TcgClassification(game="one_piece", language=detect_language(title))

    # 2. Pokémon check
    pokemon_matched = False
    if has_explicit_pokemon and (in_dedicated_tcg_section or has_tcg_fmt):
        pokemon_matched = True
    elif section_game_hint == "pokemon" and (in_dedicated_tcg_section or has_tcg_fmt):
        pokemon_matched = True
    elif in_tcg_section and any(p.search(combined) for p in _POKEMON_STRONG_PATTERNS) and (
        in_dedicated_tcg_section or has_tcg_fmt
    ):
        pokemon_matched = True
    elif any(p.search(combined) for p in _POKEMON_STRONG_PATTERNS) and _is_protected_tcg(combined):
        pokemon_matched = True

    if pokemon_matched:
        return TcgClassification(game="pokemon", language=detect_language(title))

    return None

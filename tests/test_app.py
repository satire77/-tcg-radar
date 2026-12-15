from __future__ import annotations

import http.cookiejar
import json
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

import uvicorn

from app.config import get_settings, normalize_database_url
from app.database import db_scope, init_db
from app.scanner import is_within_active_hours, sync_scraped_products
from app.scrapers.base import ScrapedProduct
from app.scrapers.distriwiz import (
    DISTRIWIZ_SECTIONS,
    extract_distriwiz_login_payload,
    parse_distriwiz_catalog_html,
)
from app.scrapers.pointplus import (
    discover_pointplus_categories,
    extract_pointplus_login_payload,
    parse_pointplus_catalog_html,
)
from app.security import (
    create_session_token,
    decrypt_secret,
    derive_fernet_key,
    encrypt_secret,
    hash_password,
    verify_password,
    verify_session_token,
)
from app.tcg_filter import classify_tcg_product, detect_language


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TestUnitComponents(unittest.TestCase):
    def test_database_url_normalization(self):
        self.assertEqual(normalize_database_url(""), "sqlite:///./tcg_radar.db")
        self.assertEqual(normalize_database_url(None), "sqlite:///./tcg_radar.db")
        self.assertEqual(
            normalize_database_url("postgres://user:pass@ep-cool.neon.tech/neondb?sslmode=require"),
            "postgresql://user:pass@ep-cool.neon.tech/neondb?sslmode=require",
        )
        self.assertEqual(
            normalize_database_url("postgresql+psycopg://user:pass@host/db"),
            "postgresql://user:pass@host/db",
        )

    def test_security_fernet_passwords_and_30day_cookie(self):
        os.environ["ENCRYPTION_KEY"] = "arbitrary-render-generated-secret-value"
        os.environ["SECRET_KEY"] = "test-session-secret-value"
        get_settings.cache_clear()

        key = derive_fernet_key("arbitrary-render-generated-secret-value")
        self.assertEqual(len(key), 44)

        enc = encrypt_secret("MonMotDePasseGrossiste!2026")
        self.assertIsNotNone(enc)
        self.assertNotIn("MonMotDePasseGrossiste", enc)
        self.assertEqual(decrypt_secret(enc), "MonMotDePasseGrossiste!2026")

        hashed = hash_password("SuperSecret123")
        self.assertTrue(verify_password("SuperSecret123", hashed))
        self.assertFalse(verify_password("WrongPass", hashed))

        token = create_session_token("admin")
        self.assertEqual(verify_session_token(token, max_age_days=30), "admin")
        self.assertIsNone(verify_session_token(token + "tampered", max_age_days=30))

    def test_tcg_filter_and_language_detection(self):
        c1 = classify_tcg_product("ETB Pokémon Écarlate et Violet EV08 (FR)", brand="POKEMON")
        self.assertIsNotNone(c1)
        self.assertEqual(c1.game, "pokemon")
        self.assertEqual(c1.language, "FR")

        c2 = classify_tcg_product(
            "GEM PACK BADGE SET VOL 2 (CHINOIS)",
            section="famille-pokemon",
            section_game_hint="pokemon",
        )
        self.assertIsNotNone(c2)
        self.assertEqual(c2.game, "pokemon")
        self.assertEqual(c2.language, "CN")

        c3 = classify_tcg_product("Booster Box Terastal Festival sv8a JPN", brand="POKEMON")
        self.assertIsNotNone(c3)
        self.assertEqual(c3.game, "pokemon")
        self.assertEqual(c3.language, "JP")

        c4 = classify_tcg_product("Display One Piece Card Game OP-10 Royal Blood (EN)", brand="BANDAI")
        self.assertIsNotNone(c4)
        self.assertEqual(c4.game, "one_piece")
        self.assertEqual(c4.language, "EN")

        c5 = classify_tcg_product("One Piece Starter Deck ST-21 (FR)")
        self.assertIsNotNone(c5)
        self.assertEqual(c5.game, "one_piece")
        self.assertEqual(c5.language, "FR")

        self.assertIsNone(classify_tcg_product("Briquet Jetflame Neon Assortis", section="nouveautes"))
        self.assertIsNone(classify_tcg_product("Cendrier en céramique White", section="coming-soon"))
        self.assertIsNone(classify_tcg_product("Peluche Pikachu 25cm", section="nouveautes"))
        self.assertIsNone(classify_tcg_product("Peluche Pokémon 20 cm", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon XY Double – Tome 4", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon Les Horizons, Tome 19 – Les secrets de ...", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Mon maxi-livre cherche-et-trouve des ...", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Bienvenue à Paldea ! – Mes scènes cherche-et-trouve", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Mon coloriage précieux cherche-et-trouve", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("One Piece T108 - Glénat Manga", section="recherche-one-piece"))
        self.assertIsNone(classify_tcg_product("Coffret Manga One Piece Tomes 1 à 3", section="recherche-one-piece"))
        self.assertIsNone(classify_tcg_product("Puzzle Pokémon 1000 pièces", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Stylo bille G2 One Piece bleu Pilot", section="recherche-one-piece"))
        self.assertIsNone(classify_tcg_product("Stylo FriXion Ball bleu One Piece Pilot", section="recherche-one-piece"))
        self.assertIsNone(classify_tcg_product("Ton papertoy à créer Evoli Pokémon", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Ecouteurs TWS Pokémon Pikachu", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Casque filaire kidsafe Pokémon", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon Chargeur téléphone Pikachu à induction", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon POP Pikachu", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Plan Merchandising Pokémon – Tête de gondole Noël", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Tote bag marine Pokémon", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Toupie de combat avec lanceur PokéBall Pokémon", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Valise 54 cm rouge et blanc Pokémon", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Grand memory Pokémon Ravensburger", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Cabas écru 57cm Pokémon", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Coffret Arène de Combat Pokémon avec 2 Toupies", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("La physique quantique par Antman, les pokémon.....", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Pochette – Mon jeu de l'oie", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Pinceau magique – Les Pokémon Kung-Fu", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Mes premières notions – Les couleurs", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Les Pokémon légendaires de Galar – Me...", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Mes cartes à gratter (région de Galar)", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – À la découverte de Galar – Une aventu...", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – L'Épopée des neuf régions", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Activités magiques", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Masques à gratter – Halloween", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon Paper Crafts – D'incroyables objets à r...", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Cartes à gratter – Les Pokémon de Paldea", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Mon géantissime guide cherche-et-trou...", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Mes adorables masques de fête", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Mes origamis", section="recherche-pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Évoli", section="recherche-pokemon"))

        # Non-TCG items MUST still be rejected even when section_game_hint='pokemon'
        self.assertIsNone(classify_tcg_product("Pokémon – Mes origamis", section="recherche-pokemon", section_game_hint="pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Évoli", section="recherche-pokemon", section_game_hint="pokemon"))
        self.assertIsNone(classify_tcg_product("Pokémon – Cartes à gratter – Les Pokémon de Paldea", section="recherche-pokemon", section_game_hint="pokemon"))

        # Real TCG products (including Point Plus titles truncated before "Pokémon") MUST be kept!
        self.assertIsNotNone(classify_tcg_product("Boîte 30 Boosters de 5 cartes Mega M2 Inferno X...", section="recherche-pokemon", section_game_hint="pokemon"))
        self.assertIsNotNone(classify_tcg_product("Boîte 10 Boosters de 10 cartes Scarlet et Viole...", section="recherche-pokemon", section_game_hint="pokemon"))
        self.assertIsNotNone(classify_tcg_product("Coffret Illustration Premiers partenaires Série...", section="recherche-pokemon", section_game_hint="pokemon"))
        self.assertIsNotNone(classify_tcg_product("Présentoir boosters série Noir et blanc – NOIR ...", section="recherche-pokemon", section_game_hint="pokemon"))
        self.assertIsNotNone(classify_tcg_product("Protection acrylique rigide pour Coffret ETB Po...", section="recherche-pokemon", section_game_hint="pokemon"))
        self.assertIsNotNone(classify_tcg_product("Album 9 cases A4 pour 396 cartes Pokémon Phoenix", section="recherche-pokemon"))
        self.assertIsNotNone(classify_tcg_product("Bundle 6 boosters ME 2.5 Méga-Évolution – Héros", section="recherche-pokemon"))
        self.assertIsNotNone(classify_tcg_product("Kit du dresseur 2026 Pokémon", section="recherche-pokemon"))
        self.assertIsNotNone(classify_tcg_product("Protection acrylique pour Pokébox Pokémon Phoenix", section="recherche-pokemon"))
        self.assertIsNotNone(classify_tcg_product("Protèges Cartes Pokémon Générique", section="recherche-pokemon"))
        self.assertIsNotNone(classify_tcg_product("Pokémon Cahier range-cartes noir A4", section="recherche-pokemon"))
        c_disp = classify_tcg_product("DISPLAY ME02 MEGA INFERNO (COREEN) 30 BOOSTERS", section="nouveautes")
        self.assertIsNotNone(c_disp)
        self.assertEqual(c_disp.game, "pokemon")
        self.assertEqual(c_disp.language, "KR")

        c_gem = classify_tcg_product('GEM PACK VOL.7 "PSYCHO" (CHINOIS)', section="nouveautes")
        self.assertIsNotNone(c_gem)
        self.assertEqual(c_gem.game, "pokemon")
        self.assertEqual(c_gem.language, "CN")

        c_cahier = classify_tcg_product("Pokémon Cahier range-cartes A4", section="recherche-pokemon")
        self.assertIsNotNone(c_cahier)
        self.assertEqual(c_cahier.game, "pokemon")
        self.assertIsNone(c_cahier.language)

        c_feuilles = classify_tcg_product("Pokémon Paquet de 10 feuilles classeur", section="recherche-pokemon")
        self.assertIsNotNone(c_feuilles)
        self.assertEqual(c_feuilles.game, "pokemon")
        self.assertIsNone(c_feuilles.language)  # Must NOT match "de" as German!

        self.assertEqual(detect_language("Display Pokémon (KR) Korean"), "KR")
        self.assertEqual(detect_language("Display Pokémon (DE)"), "DE")
        self.assertIsNone(detect_language("Coffret de 4 boosters en métal"))

    def test_distriwiz_login_and_catalog_parsers(self):
        login_html = """
        <form name="aspnetForm" method="post" action="/fr/login.aspx" id="aspnetForm">
          <input type="hidden" name="__SERVERVIEWSTATEID" value="abc-123" />
          <input type="hidden" name="__VIEWSTATE" value="" />
          <input type="hidden" name="__EVENTVALIDATION" value="val-xyz" />
          <input name="ctl00$ContentPlaceHolder1$TextBoxEmail1" type="email" />
          <input name="ctl00$ContentPlaceHolder1$TextBoxPassword1" type="password" />
          <input type="button" name="ctl00$ContentPlaceHolder1$ButtonLogin" value="Se connecter" />
        </form>
        """
        action, payload = extract_distriwiz_login_payload(login_html, "shop@example.com", "secret!")
        self.assertEqual(action, "https://distriwiz.com/fr/login.aspx")
        self.assertEqual(payload["__SERVERVIEWSTATEID"], "abc-123")
        self.assertEqual(payload["__EVENTVALIDATION"], "val-xyz")
        self.assertEqual(payload["__EVENTTARGET"], "ctl00$ContentPlaceHolder1$ButtonLogin")
        self.assertEqual(payload["ctl00$ContentPlaceHolder1$TextBoxEmail1"], "shop@example.com")
        self.assertEqual(payload["ctl00$ContentPlaceHolder1$TextBoxPassword1"], "secret!")

        catalog_html = """
        <div class="border-product">
          <div class="product-img">
            <a href="/fr/produit-display-op10"><img src="/images/ashx/op10.jpg?s_id=77001" alt="DISPLAY ONE PIECE OP-10 (FR)" /></a>
          </div>
          <table><tr><td>
            <h3><span id="ctl00_ContentPlaceHolder1_ItemsGridRepeater_ctl01_ItemDisplay1_LabelId">77001</span></h3>
            <h3><span id="ctl00_ContentPlaceHolder1_ItemsGridRepeater_ctl01_ItemDisplay1_LabelBrand"><span class="brand">BANDAI</span></span></h3>
            <h3><a id="ctl00_ContentPlaceHolder1_ItemsGridRepeater_ctl01_ItemDisplay1_HyperLinkDesignatio" href="/fr/produit-display-op10">DISPLAY ONE PIECE OP-10 (FR)</a></h3>
            <span id="ctl00_LabelPrice">92,50 €</span>
            <button>Ajouter au panier</button>
          </td></tr></table>
        </div>
        <div class="border-product">
          <div class="product-img"><img src="/images/ashx/briquet.jpg?s_id=99999" /></div>
          <table><tr><td>
            <h3><span id="ctl00_LabelId">99999</span></h3>
            <h3><a id="ctl00_HyperLinkDesignatio" href="/fr/briquet">Briquet Jetflame X20</a></h3>
          </td></tr></table>
        </div>
        <ul class="pagination"><li><a class="next" href="/fr/cataloguegrille-selection=coming-soon&page=2">Next</a></li></ul>
        """
        coming_soon = next(s for s in DISTRIWIZ_SECTIONS if s.name == "coming-soon")
        items, next_url = parse_distriwiz_catalog_html(catalog_html, coming_soon)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].external_id, "77001")
        self.assertEqual(items[0].game, "one_piece")
        self.assertEqual(items[0].language, "FR")
        self.assertEqual(items[0].price_text, "92,50 €")
        self.assertTrue(items[0].is_preorder)
        self.assertEqual(items[0].stock_status, "preorder")
        self.assertEqual(next_url, "https://distriwiz.com/fr/cataloguegrille-selection=coming-soon&page=2")

        # Distriwiz PACK PARTAGE / POKACT-* must be detected even without LabelBrand on nouveautes
        pack_partage_html = """
        <div class="border-product">
          <table><tr><td>
            <h3><span id="ctl00_LabelId">POKACT-046</span></h3>
            <h3><a id="ctl00_HyperLinkDesignatio" href="/fr/produit-pokact-046">PACK PARTAGE-046 "AVANT NOEL"</a></h3>
            <span id="ctl00_LabelPrice">€ 695.00 HTVA/Unitaire</span>
            <button>Ajouter au panier</button>
          </td></tr></table>
        </div>
        """
        nouveautes = next(s for s in DISTRIWIZ_SECTIONS if s.name == "nouveautes")
        pack_items, _ = parse_distriwiz_catalog_html(pack_partage_html, nouveautes)
        self.assertEqual(len(pack_items), 1)
        self.assertEqual(pack_items[0].external_id, "POKACT-046")
        self.assertEqual(pack_items[0].game, "pokemon")
        self.assertEqual(pack_items[0].stock_status, "in_stock")

        from app.scrapers.distriwiz import discover_extra_distriwiz_sections

        menu_html = """
        <nav>
          <a href="/fr/cataloguegrille-selection=actions">Actions & Packs</a>
          <a href="/fr/cataloguegrille-famille=one-piece">One Piece</a>
        </nav>
        """
        extras = discover_extra_distriwiz_sections(menu_html, set())
        self.assertEqual(len(extras), 2)
        self.assertTrue(any(s.name == "actions-promos" for s in extras))
        self.assertTrue(any(s.name == "one-piece" for s in extras))

    def test_pointplus_login_categories_and_catalog_parsers(self):
        login_html = """
        <form action="https://pointplus.nap-retail.com/customer/account/loginPost/" method="post" id="login-form">
          <input name="form_key" type="hidden" value="fk_987654" />
          <input name="login[username]" id="email" />
          <input name="login[password]" id="pass" />
        </form>
        """
        action, payload = extract_pointplus_login_payload(login_html, "me@shop.fr", "pw123")
        self.assertEqual(action, "https://pointplus.nap-retail.com/customer/account/loginPost/")
        self.assertEqual(payload["form_key"], "fk_987654")
        self.assertEqual(payload["login[username]"], "me@shop.fr")
        self.assertEqual(payload["login[password]"], "pw123")

        nav_html = """
        <nav class="nav-primary">
          <a href="/jeux-de-cartes/pokemon.html">Pokémon TCG</a>
          <a href="/jeux-de-cartes/one-piece.html">One Piece Card Game</a>
          <a href="/customer/account/">Mon compte</a>
        </nav>
        """
        cats = discover_pointplus_categories(nav_html)
        self.assertEqual(len(cats), 2)
        self.assertTrue(any(hint == "pokemon" for _, _, hint in cats))
        self.assertTrue(any(hint == "one_piece" for _, _, hint in cats))

        grid_html = """
        <ul class="products-grid">
          <li class="item">
            <a class="product-image" href="/pokemon-etb-fr.html"><img src="/media/etb.jpg" alt="ETB Pokémon" /></a>
            <h2 class="product-name"><a href="/pokemon-etb-fr.html">Coffret ETB Pokémon EV09 (FR)</a></h2>
            <div class="price-box"><span class="price" id="product-price-4412">38,90 €</span></div>
            <button class="button btn-cart">Ajouter au panier</button>
          </li>
          <li class="item">
            <h2 class="product-name"><a href="/op09-booster.html">Display One Piece OP-09 (EN)</a></h2>
            <div class="price-box"><span class="price" id="product-price-4413">89,00 €</span></div>
            <p class="availability out-of-stock"><span>Épuisé</span></p>
          </li>
        </ul>
        <div class="pages"><a class="next i-next" href="/catalogsearch/result/?p=2&q=pokemon">Suivant</a></div>
        """
        items, next_url = parse_pointplus_catalog_html(grid_html, section_name="recherche-pokemon")
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].external_id, "4412")
        self.assertEqual(items[0].game, "pokemon")
        self.assertEqual(items[0].stock_status, "in_stock")
        self.assertEqual(items[0].price_text, "38,90 €")
        self.assertEqual(items[1].external_id, "4413")
        self.assertEqual(items[1].game, "one_piece")
        self.assertEqual(items[1].stock_status, "out_of_stock")
        self.assertEqual(next_url, "https://pointplus.nap-retail.com/catalogsearch/result/?p=2&q=pokemon")

        # Verify /conseils-et-actus/precommandes.html tagging and hub sub-links
        from app.scrapers.pointplus import discover_preorder_sublinks

        preorder_items, _ = parse_pointplus_catalog_html(grid_html, section_name="precommandes")
        self.assertTrue(preorder_items[0].is_preorder)
        self.assertEqual(preorder_items[0].stock_status, "preorder")

        hub_html = """
        <div class="col-main">
          <a href="/precommandes-pokemon-me03.html">Précommandes Pokémon ME03</a>
          <a href="/precommandes-one-piece-op12.html">Précommandes One Piece OP-12</a>
          <a href="/librairie/manga.html">Mangas</a>
        </div>
        """
        subs = discover_preorder_sublinks(hub_html)
        self.assertEqual(len(subs), 2)
        self.assertTrue(all(name.startswith("precommandes:") for name, _, _ in subs))

        from app.scrapers.pointplus import verify_pointplus_product_page_stock

        combo_oos_html = """
        <div class="product-essential">
          <div>Vente ferme 0,00 € HT</div>
          <div>Prix configuré: 0,00 €</div>
          <div>EN RUPTURE DE STOCK</div>
          <div>Recevoir une alerte lorsque ce produit sera à nouveau disponible</div>
        </div>
        """
        self.assertEqual(verify_pointplus_product_page_stock(combo_oos_html), "out_of_stock")

        # An in-stock Pack must NOT be marked out_of_stock because of an OOS related product inside .col-main
        pack_in_stock_with_related_oos = """
        <div class="col-main">
          <div class="product-view">
            <div class="product-essential">
              <h1>Pack 2 Boosters Evoli 30e Anniversaire Pokémon</h1>
              <div class="price-box">8,66 € HT</div>
              <button class="button btn-cart">Ajouter au panier</button>
            </div>
            <div class="box-collateral box-up-sell">
              <h3>Produits similaires</h3>
              <p class="availability out-of-stock">EN RUPTURE DE STOCK</p>
              <a href="#">Recevoir une alerte lorsque ce produit sera à nouveau disponible</a>
            </div>
          </div>
        </div>
        """
        self.assertEqual(verify_pointplus_product_page_stock(pack_in_stock_with_related_oos), "in_stock")

        # High-priority Pokémon/One Piece/TCG nav categories must win over generic Nouveautés / Cartes postales
        crowded_nav_html = """
        <nav class="nav-primary">
          <a href="/tabac/nouveautes.html">Nouveautés Tabac</a>
          <a href="/vape/nouveautes.html">Nouveautés Vape</a>
          <a href="/papeterie/cartes-postales.html">Cartes postales</a>
          <a href="/services/cartes-cadeaux.html">Cartes cadeaux</a>
          <a href="/divers/nouveautes-1.html">Nouveautés 1</a>
          <a href="/divers/nouveautes-2.html">Nouveautés 2</a>
          <a href="/divers/nouveautes-3.html">Nouveautés 3</a>
          <a href="/divers/nouveautes-4.html">Nouveautés 4</a>
          <a href="/divers/nouveautes-5.html">Nouveautés 5</a>
          <a href="/divers/nouveautes-6.html">Nouveautés 6</a>
          <a href="/loisirs/pokemon-tcg.html">Pokémon</a>
          <a href="/loisirs/one-piece-card-game.html">One Piece</a>
        </nav>
        """
        prioritized_cats = discover_pointplus_categories(crowded_nav_html)
        cat_urls = [u for _, u, _ in prioritized_cats]
        self.assertIn("https://pointplus.nap-retail.com/loisirs/pokemon-tcg.html", cat_urls[:2])
        self.assertIn("https://pointplus.nap-retail.com/loisirs/one-piece-card-game.html", cat_urls[:2])
        self.assertNotIn("https://pointplus.nap-retail.com/papeterie/cartes-postales.html", cat_urls)
        self.assertNotIn("https://pointplus.nap-retail.com/tabac/nouveautes.html", cat_urls)

    def test_active_hours_paris(self):
        tz = ZoneInfo("Europe/Paris")
        self.assertTrue(is_within_active_hours(7, 23, "Europe/Paris", datetime(2026, 5, 10, 7, 0, tzinfo=tz))[0])
        self.assertTrue(is_within_active_hours(7, 23, "Europe/Paris", datetime(2026, 5, 10, 22, 59, tzinfo=tz))[0])
        self.assertFalse(is_within_active_hours(7, 23, "Europe/Paris", datetime(2026, 5, 10, 23, 0, tzinfo=tz))[0])
        self.assertFalse(is_within_active_hours(7, 23, "Europe/Paris", datetime(2026, 5, 10, 6, 30, tzinfo=tz))[0])

        # Exact overnight window 06h58 -> 00h23
        self.assertFalse(is_within_active_hours(6, 0, "Europe/Paris", datetime(2026, 12, 14, 6, 57, tzinfo=tz), 58, 23)[0])
        self.assertTrue(is_within_active_hours(6, 0, "Europe/Paris", datetime(2026, 12, 14, 6, 58, tzinfo=tz), 58, 23)[0])
        self.assertTrue(is_within_active_hours(6, 0, "Europe/Paris", datetime(2026, 12, 14, 23, 59, tzinfo=tz), 58, 23)[0])
        self.assertTrue(is_within_active_hours(6, 0, "Europe/Paris", datetime(2026, 12, 14, 0, 22, tzinfo=tz), 58, 23)[0])
        self.assertFalse(is_within_active_hours(6, 0, "Europe/Paris", datetime(2026, 12, 14, 0, 23, tzinfo=tz), 58, 23)[0])

    def test_local_worker_env_loader(self):
        from pathlib import Path
        from app.local_worker import _parse_worker_sites, load_env_file

        self.assertEqual(_parse_worker_sites("all"), ["pointplus", "distriwiz"])
        self.assertEqual(_parse_worker_sites(""), ["pointplus"])
        self.assertEqual(_parse_worker_sites("pointplus"), ["pointplus"])
        self.assertEqual(_parse_worker_sites("pointplus,distriwiz"), ["pointplus", "distriwiz"])

        with tempfile.TemporaryDirectory() as td:
            env_file = Path(td) / ".env.local"
            env_file.write_text(
                "# comment\nTEST_WORKER_FOO=bar_value\nTEST_WORKER_QUOTED='hello world'\n",
                encoding="utf-8",
            )
            os.environ.pop("TEST_WORKER_FOO", None)
            os.environ.pop("TEST_WORKER_QUOTED", None)
            load_env_file(env_file)
            self.assertEqual(os.environ.get("TEST_WORKER_FOO"), "bar_value")
            self.assertEqual(os.environ.get("TEST_WORKER_QUOTED"), "hello world")
            os.environ.pop("TEST_WORKER_FOO", None)
            os.environ.pop("TEST_WORKER_QUOTED", None)


class TestEndToEndApp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        db_path = os.path.join(cls.tmpdir.name, "e2e.db")
        os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
        os.environ["SECRET_KEY"] = "e2e-secret-key-999"
        os.environ["ENCRYPTION_KEY"] = "e2e-render-generated-enc-key"
        os.environ["CRON_TOKEN"] = "e2e-cron-token-xyz"
        os.environ["ENABLE_INTERNAL_SCHEDULER"] = "false"
        os.environ["COOKIE_SECURE"] = "false"
        get_settings.cache_clear()
        init_db()

        from app.main import app

        cls.port = _free_port()
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        config = uvicorn.Config(app, host="127.0.0.1", port=cls.port, log_level="error")
        cls.server = uvicorn.Server(config)
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()

        # Wait until /health responds
        for _ in range(50):
            try:
                with urllib.request.urlopen(f"{cls.base_url}/health", timeout=1) as r:
                    if r.status == 200:
                        break
            except Exception:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(timeout=5)
        cls.tmpdir.cleanup()
        get_settings.cache_clear()

    def _new_opener(self, follow_redirects: bool = True):
        jar = http.cookiejar.CookieJar()
        handlers = [urllib.request.HTTPCookieProcessor(jar)]
        if not follow_redirects:
            handlers.append(NoRedirectHandler())
        return urllib.request.build_opener(*handlers), jar

    def _req(self, opener, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with opener.open(req, timeout=10) as r:
                return r.status, r.read().decode("utf-8", errors="replace"), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", errors="replace"), dict(e.headers)

    def test_diff_engine_baseline_new_restock_preorder(self):
        with db_scope() as db:
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'distriwiz'")
            r1 = sync_scraped_products(
                db,
                site,
                [
                    ScrapedProduct(
                        site_key="distriwiz",
                        external_id="100",
                        title="ETB Pokémon EV08 (FR)",
                        url="https://distriwiz.com/p/100",
                        game="pokemon",
                        language="FR",
                        stock_status="out_of_stock",
                    )
                ],
            )
            self.assertTrue(r1.is_baseline_run)
            self.assertEqual(len(r1.created_alerts), 0)

            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'distriwiz'")
            self.assertTrue(bool(site["baseline_completed"]))

            r2 = sync_scraped_products(
                db,
                site,
                [
                    ScrapedProduct(
                        site_key="distriwiz",
                        external_id="100",
                        title="ETB Pokémon EV08 (FR)",
                        url="https://distriwiz.com/p/100",
                        game="pokemon",
                        language="FR",
                        stock_status="in_stock",
                    ),
                    ScrapedProduct(
                        site_key="distriwiz",
                        external_id="101",
                        title="Display One Piece OP-11 (EN)",
                        url="https://distriwiz.com/p/101",
                        game="one_piece",
                        language="EN",
                        stock_status="in_stock",
                    ),
                    ScrapedProduct(
                        site_key="distriwiz",
                        external_id="102",
                        title="Display Pokémon EV10 (FR)",
                        url="https://distriwiz.com/p/102",
                        game="pokemon",
                        language="FR",
                        stock_status="preorder",
                        is_preorder=True,
                    ),
                ],
            )
            self.assertFalse(r2.is_baseline_run)
            types = {a["title"]: a["event_type"] for a in r2.created_alerts}
            self.assertEqual(types["ETB Pokémon EV08 (FR)"], "RESTOCK")
            self.assertEqual(types["Display One Piece OP-11 (EN)"], "NEW")
            self.assertEqual(types["Display Pokémon EV10 (FR)"], "PREORDER")

            # 3. Third scan: 100 goes out_of_stock -> OUT_OF_STOCK alert created once
            r3 = sync_scraped_products(
                db,
                site,
                [
                    ScrapedProduct(
                        site_key="distriwiz",
                        external_id="100",
                        title="ETB Pokémon EV08 (FR)",
                        url="https://distriwiz.com/p/100",
                        game="pokemon",
                        language="FR",
                        stock_status="out_of_stock",
                    ),
                ],
            )
            self.assertEqual(len(r3.created_alerts), 1)
            self.assertEqual(r3.created_alerts[0]["event_type"], "OUT_OF_STOCK")

            # Staying out_of_stock must NOT duplicate the alert
            r4 = sync_scraped_products(
                db,
                site,
                [
                    ScrapedProduct(
                        site_key="distriwiz",
                        external_id="100",
                        title="ETB Pokémon EV08 (FR)",
                        url="https://distriwiz.com/p/100",
                        game="pokemon",
                        language="FR",
                        stock_status="out_of_stock",
                    ),
                ],
            )
            self.assertEqual(len(r4.created_alerts), 0)

    def test_full_api_auth_encryption_pwa_and_cron(self):
        opener_nr, _ = self._new_opener(follow_redirects=False)
        opener, jar = self._new_opener(follow_redirects=True)

        # Public PWA & health endpoints
        for path in ("/health", "/manifest.webmanifest", "/sw.js", "/static/icons/icon-180.png", "/login"):
            code, _, _ = self._req(opener, "GET", path)
            self.assertEqual(code, 200, f"Expected 200 for {path}")

        # Unauthenticated protections
        code, _, _ = self._req(opener_nr, "GET", "/")
        self.assertEqual(code, 302)
        code, _, _ = self._req(opener, "GET", "/api/overview")
        self.assertEqual(code, 401)

        # Cron auth check
        code, _, _ = self._req(opener, "GET", "/api/cron/scan?token=wrong")
        self.assertEqual(code, 401)
        code, body, _ = self._req(opener, "GET", "/api/cron/scan?token=e2e-cron-token-xyz&force=1&wait=1")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["status"], "completed")
        code, body, _ = self._req(opener, "GET", "/api/cron/scan?token=e2e-cron-token-xyz&force=1")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["status"], "started")
        code, body, _ = self._req(opener, "HEAD", "/api/cron/scan?token=e2e-cron-token-xyz&force=1")
        self.assertEqual(code, 200)
        self.assertEqual(body, "")

        # First-time setup
        code, body, _ = self._req(opener, "POST", "/api/auth/setup", {"username": "boss", "password": "MyPassword123"})
        self.assertEqual(code, 200)
        self.assertTrue(any(c.name == "tcg_radar_session" for c in jar))

        # Second setup blocked
        code, _, _ = self._req(opener, "POST", "/api/auth/setup", {"username": "hacker", "password": "Password999"})
        self.assertEqual(code, 403)

        # Authenticated dashboard & alerts
        code, _, _ = self._req(opener, "GET", "/")
        self.assertEqual(code, 200)
        code, body, _ = self._req(opener, "GET", "/api/overview")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["username"], "boss")

        # Save Fernet-encrypted wholesaler password
        code, _, _ = self._req(
            opener,
            "PUT",
            "/api/sites/distriwiz",
            {"username": "contact@shop.fr", "password": "SecretWholesalerPassword", "enabled": True},
        )
        self.assertEqual(code, 200)

        code, body, _ = self._req(opener, "GET", "/api/sites")
        self.assertEqual(code, 200)
        self.assertNotIn("SecretWholesalerPassword", body)
        with db_scope() as db:
            row = db.fetchone("SELECT password_enc FROM site_accounts WHERE site_key = 'distriwiz'")
            self.assertNotIn("SecretWholesalerPassword", row["password_enc"])
            self.assertEqual(decrypt_secret(row["password_enc"]), "SecretWholesalerPassword")

        # Save Telegram & schedule settings
        code, _, _ = self._req(
            opener,
            "PUT",
            "/api/settings/telegram",
            {"bot_token": "123456:ABCDEF", "chat_id": "99887766", "telegram_enabled": True},
        )
        self.assertEqual(code, 200)
        code, _, _ = self._req(
            opener,
            "PUT",
            "/api/settings/schedule",
            {"scan_start_hour": 7, "scan_end_hour": 23, "scan_interval_minutes": 15},
        )
        self.assertEqual(code, 200)

        code, body, _ = self._req(opener, "GET", "/api/settings")
        self.assertEqual(code, 200)
        settings_data = json.loads(body)
        self.assertTrue(settings_data["has_telegram_token"])
        self.assertEqual(settings_data["telegram_chat_id"], "99887766")
        self.assertIn("e2e-cron-token-xyz", settings_data["cron_url"])

        # Logout & re-login
        code, _, _ = self._req(opener, "POST", "/api/auth/logout")
        self.assertEqual(code, 200)
        code, _, _ = self._req(opener, "GET", "/api/overview")
        self.assertEqual(code, 401)

        code, _, _ = self._req(opener, "POST", "/api/auth/login", {"username": "boss", "password": "wrong"})
        self.assertEqual(code, 401)
        code, _, _ = self._req(opener, "POST", "/api/auth/login", {"username": "boss", "password": "MyPassword123"})
        self.assertEqual(code, 200)
        code, _, _ = self._req(opener, "GET", "/api/overview")
        self.assertEqual(code, 200)

        # Verify catalog stock filtering (in_stock, out_of_stock, preorder)
        with db_scope() as db:
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
            sync_scraped_products(
                db,
                site,
                [
                    ScrapedProduct(
                        site_key="pointplus",
                        external_id="p-in",
                        title="Display Pokémon En Stock",
                        url="https://pointplus.nap-retail.com/p-in",
                        game="pokemon",
                        stock_status="in_stock",
                    ),
                    ScrapedProduct(
                        site_key="pointplus",
                        external_id="p-out",
                        title="Display One Piece Rupture",
                        url="https://pointplus.nap-retail.com/p-out",
                        game="one_piece",
                        stock_status="out_of_stock",
                    ),
                    ScrapedProduct(
                        site_key="pointplus",
                        external_id="p-pre",
                        title="Coffret Pokémon Précommande",
                        url="https://pointplus.nap-retail.com/p-pre",
                        game="pokemon",
                        stock_status="preorder",
                        is_preorder=True,
                    ),
                ],
            )

        code, body, _ = self._req(opener, "GET", "/api/products?site=pointplus&stock=in_stock")
        self.assertEqual(code, 200)
        parsed = json.loads(body)
        self.assertEqual(parsed["total"], 1)
        self.assertEqual([p["external_id"] for p in parsed["products"]], ["p-in"])

        code, body, _ = self._req(opener, "GET", "/api/products?site=pointplus&stock=out_of_stock")
        self.assertEqual(code, 200)
        self.assertEqual([p["external_id"] for p in json.loads(body)["products"]], ["p-out"])

        code, body, _ = self._req(opener, "GET", "/api/products?site=pointplus&stock=preorder")
        self.assertEqual(code, 200)
        self.assertEqual([p["external_id"] for p in json.loads(body)["products"]], ["p-pre"])

        # Verify sorting by created date and restock date
        code, body, _ = self._req(opener, "GET", "/api/products?site=pointplus&sort=restock")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["products"][0]["external_id"], "p-in")

        code, body, _ = self._req(opener, "GET", "/api/products?site=pointplus&sort=created")
        self.assertEqual(code, 200)
        created_data = json.loads(body)
        self.assertEqual(created_data["total"], 3)

        # Hide p-out permanently: disappears from catalog & never re-alerts on future scan
        p_out_id = next(p["id"] for p in created_data["products"] if p["external_id"] == "p-out")
        code, _, _ = self._req(opener, "POST", f"/api/products/{p_out_id}/hide")
        self.assertEqual(code, 200)

        code, body, _ = self._req(opener, "GET", "/api/products?site=pointplus")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["total"], 2)

        with db_scope() as db:
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
            res_after_hide = sync_scraped_products(
                db,
                site,
                [
                    ScrapedProduct(
                        site_key="pointplus",
                        external_id="p-out",
                        title="Display One Piece Rupture",
                        url="https://pointplus.nap-retail.com/p-out",
                        game="one_piece",
                        stock_status="in_stock",
                    )
                ],
            )
            self.assertEqual(len(res_after_hide.created_alerts), 0)

    def test_disappeared_product_restock_and_preorder_to_instock(self):
        from datetime import timedelta, timezone

        with db_scope() as db:
            # Reset pointplus cleanly for an isolated disappearance + restock lifecycle test
            db.execute("DELETE FROM alert_events WHERE site_key = 'pointplus'")
            db.execute("DELETE FROM products WHERE site_key = 'pointplus'")
            db.execute(
                "UPDATE site_accounts SET baseline_completed = ?, last_products_count = 0 WHERE site_key = 'pointplus'",
                (False,),
            )

            evoli = ScrapedProduct(
                site_key="pointplus",
                external_id="119879",
                title="Pack 2 Boosters Evoli 30e Anniversaire Pokémon",
                url="https://pointplus.nap-retail.com/119879",
                game="pokemon",
                stock_status="in_stock",
            )
            portfolio = ScrapedProduct(
                site_key="pointplus",
                external_id="119912",
                title="Coffret Classeur Portfolio 30e Anniversaire Pokémon",
                url="https://pointplus.nap-retail.com/119912",
                game="pokemon",
                stock_status="preorder",
                is_preorder=True,
            )
            stable_a = ScrapedProduct(
                site_key="pointplus",
                external_id="200001",
                title="Booster Pokémon Stable A",
                url="https://pointplus.nap-retail.com/200001",
                game="pokemon",
                stock_status="in_stock",
            )
            stable_b = ScrapedProduct(
                site_key="pointplus",
                external_id="200002",
                title="Booster One Piece OP-16 Stable B",
                url="https://pointplus.nap-retail.com/200002",
                game="one_piece",
                stock_status="in_stock",
            )

            # Baseline scan with all 4 products
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
            r_base = sync_scraped_products(db, site, [evoli, portfolio, stable_a, stable_b])
            self.assertTrue(r_base.is_baseline_run)

            # Partial/degraded scan (only 1 of 4 returned) must NOT mark missing products OOS
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
            sync_scraped_products(db, site, [stable_a])
            row_evoli = db.fetchone("SELECT stock_status, missed_scans FROM products WHERE external_id = '119879'")
            self.assertEqual(row_evoli["stock_status"], "in_stock")
            self.assertEqual(row_evoli["missed_scans"], 0)

            # Healthy scans #1 & #2 without evoli -> missed_scans=1,2, still in_catalog, no alert yet
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
            r_miss1 = sync_scraped_products(db, site, [portfolio, stable_a, stable_b])
            self.assertEqual(len(r_miss1.created_alerts), 0)
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
            r_miss2 = sync_scraped_products(db, site, [portfolio, stable_a, stable_b])
            self.assertEqual(len(r_miss2.created_alerts), 0)
            row_evoli = db.fetchone("SELECT stock_status, in_catalog, missed_scans FROM products WHERE external_id = '119879'")
            self.assertEqual(row_evoli["stock_status"], "in_stock")
            self.assertTrue(bool(row_evoli["in_catalog"]))
            self.assertEqual(row_evoli["missed_scans"], 2)

            # Healthy scan #3 without evoli -> transitions to in_catalog=False, out_of_stock + REMOVED alert
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
            r_miss3 = sync_scraped_products(db, site, [portfolio, stable_a, stable_b])
            self.assertEqual(len(r_miss3.created_alerts), 1)
            self.assertEqual(r_miss3.created_alerts[0]["event_type"], "REMOVED")
            self.assertEqual(r_miss3.created_alerts[0]["title"], evoli.title)
            row_evoli = db.fetchone("SELECT stock_status, in_catalog, missed_scans FROM products WHERE external_id = '119879'")
            self.assertEqual(row_evoli["stock_status"], "out_of_stock")
            self.assertFalse(bool(row_evoli["in_catalog"]))

            # Scan #4: evoli reappears in stock AND portfolio moves from preorder -> in_stock!
            portfolio_in_stock = ScrapedProduct(
                site_key="pointplus",
                external_id="119912",
                title="Coffret Classeur Portfolio 30e Anniversaire Pokémon",
                url="https://pointplus.nap-retail.com/119912",
                game="pokemon",
                stock_status="in_stock",
                is_preorder=False,
            )
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
            r_back = sync_scraped_products(db, site, [evoli, portfolio_in_stock, stable_a, stable_b])
            alert_map = {a["title"]: a["event_type"] for a in r_back.created_alerts}
            self.assertEqual(alert_map.get(evoli.title), "RESTOCK")
            self.assertEqual(alert_map.get(portfolio.title), "RESTOCK")
            row_evoli = db.fetchone("SELECT stock_status, in_catalog, missed_scans FROM products WHERE external_id = '119879'")
            self.assertEqual(row_evoli["stock_status"], "in_stock")
            self.assertTrue(bool(row_evoli["in_catalog"]))
            self.assertEqual(row_evoli["missed_scans"], 0)

            # Stale disappearance (>6h old last_seen_at) transitions silently without spamming REMOVED
            old_ts = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
            db.execute("UPDATE products SET last_seen_at = ? WHERE external_id = '119879'", (old_ts,))
            for _ in range(3):
                site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
                r_stale_miss = sync_scraped_products(db, site, [portfolio_in_stock, stable_a, stable_b])
            self.assertEqual(len(r_stale_miss.created_alerts), 0)
            row_evoli = db.fetchone("SELECT stock_status, in_catalog FROM products WHERE external_id = '119879'")
            self.assertEqual(row_evoli["stock_status"], "out_of_stock")
            self.assertFalse(bool(row_evoli["in_catalog"]))

            # Reappearing OUT OF STOCK after catalog removal MUST fire RELISTED (e.g. Booster ME06 on NAP Presse!)
            from app.telegram_notifier import format_alert_message

            evoli_oos = ScrapedProduct(
                site_key="pointplus",
                external_id="119879",
                title="Pack 2 Boosters Evoli 30e Anniversaire Pokémon",
                url="https://pointplus.nap-retail.com/119879",
                game="pokemon",
                stock_status="out_of_stock",
            )
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
            r_relist = sync_scraped_products(db, site, [evoli_oos, portfolio_in_stock, stable_a, stable_b])
            self.assertEqual(len(r_relist.created_alerts), 1)
            a_rel = r_relist.created_alerts[0]
            self.assertEqual(a_rel["event_type"], "RELISTED")
            tg_rel = format_alert_message(
                event_type=a_rel["event_type"],
                game=a_rel["game"],
                site_key=a_rel["site_key"],
                title=a_rel["title"],
                url=a_rel["url"],
                details=a_rel["details"],
                stock_status=a_rel["stock_status"],
            )
            self.assertIn("RÉAPPARITION CATALOGUE — ❌ HORS STOCK", tg_rel)
            self.assertIn("📊 Stock : <b>❌ HORS STOCK</b>", tg_rel)

            # Removing an already out_of_stock item for 3 healthy scans MUST also fire REMOVED!
            for _ in range(2):
                site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
                sync_scraped_products(db, site, [portfolio_in_stock, stable_a, stable_b])
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
            r_rem_oos = sync_scraped_products(db, site, [portfolio_in_stock, stable_a, stable_b])
            self.assertEqual(len(r_rem_oos.created_alerts), 1)
            self.assertEqual(r_rem_oos.created_alerts[0]["event_type"], "REMOVED")
            tg_rem = format_alert_message(
                event_type=r_rem_oos.created_alerts[0]["event_type"],
                game=r_rem_oos.created_alerts[0]["game"],
                site_key=r_rem_oos.created_alerts[0]["site_key"],
                title=r_rem_oos.created_alerts[0]["title"],
                url=r_rem_oos.created_alerts[0]["url"],
                details=r_rem_oos.created_alerts[0]["details"],
                stock_status=r_rem_oos.created_alerts[0]["stock_status"],
            )
            self.assertIn("SUPPRIMÉ DU CATALOGUE", tg_rem)

            # NEW product listed out_of_stock first must say Hors stock, then fire RESTOCK when stock opens

            pack_oos = ScrapedProduct(
                site_key="pointplus",
                external_id="POKACT-047",
                title='PACK PARTAGE-047 "NOEL"',
                url="https://pointplus.nap-retail.com/pokact-047",
                game="pokemon",
                stock_status="out_of_stock",
            )
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
            r_new_oos = sync_scraped_products(db, site, [portfolio_in_stock, stable_a, stable_b, pack_oos])
            self.assertEqual(len(r_new_oos.created_alerts), 1)
            a_oos = r_new_oos.created_alerts[0]
            self.assertEqual(a_oos["event_type"], "NEW")
            self.assertEqual(a_oos["stock_status"], "out_of_stock")
            self.assertIn("Hors stock", a_oos["details"])
            tg_oos = format_alert_message(
                event_type=a_oos["event_type"],
                game=a_oos["game"],
                site_key=a_oos["site_key"],
                title=a_oos["title"],
                url=a_oos["url"],
                details=a_oos["details"],
                stock_status=a_oos["stock_status"],
            )
            self.assertIn("NOUVEAU PRODUIT — ❌ HORS STOCK", tg_oos)
            self.assertIn("📊 Stock : <b>❌ HORS STOCK</b>", tg_oos)

            tg_in = format_alert_message(
                event_type="NEW",
                game="pokemon",
                site_key="distriwiz",
                title="Pack En Stock",
                url="https://distriwiz.com/p/1",
                details="Nouveau produit — ✅ En stock (commandable maintenant)",
                stock_status="in_stock",
            )
            self.assertIn("NOUVEAU PRODUIT — ✅ EN STOCK", tg_in)
            self.assertIn("📊 Stock : <b>✅ EN STOCK</b>", tg_in)

            pack_live = ScrapedProduct(
                site_key="pointplus",
                external_id="POKACT-047",
                title='PACK PARTAGE-047 "NOEL"',
                url="https://pointplus.nap-retail.com/pokact-047",
                game="pokemon",
                stock_status="in_stock",
            )
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
            r_live = sync_scraped_products(db, site, [portfolio_in_stock, stable_a, stable_b, pack_live])
            self.assertEqual(len(r_live.created_alerts), 1)
            self.assertEqual(r_live.created_alerts[0]["event_type"], "RESTOCK")

            # Out-of-stock coming-soon product (is_preorder=True, stock_status=out_of_stock) must NEVER spam PREORDER
            oos_preorder = ScrapedProduct(
                site_key="pointplus",
                external_id="SV9A-OOS",
                title="DISPLAY SV9A HEAT ARENA (COREEN) 30 BOOSTERS",
                url="https://distriwiz.com/sv9a",
                game="pokemon",
                language="KR",
                stock_status="out_of_stock",
                is_preorder=True,
            )
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
            r_pre1 = sync_scraped_products(db, site, [portfolio_in_stock, stable_a, stable_b, pack_live, oos_preorder])
            self.assertEqual(len(r_pre1.created_alerts), 1)  # First detection only
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
            r_pre2 = sync_scraped_products(db, site, [portfolio_in_stock, stable_a, stable_b, pack_live, oos_preorder])
            self.assertEqual(len(r_pre2.created_alerts), 0)  # Must NOT duplicate!
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
            r_pre3 = sync_scraped_products(db, site, [portfolio_in_stock, stable_a, stable_b, pack_live, oos_preorder])
            self.assertEqual(len(r_pre3.created_alerts), 0)  # Still 0!

            # Once the preorder actually opens (stock_status='preorder'), alert PREORDER once
            open_preorder = ScrapedProduct(
                site_key="pointplus",
                external_id="SV9A-OOS",
                title="DISPLAY SV9A HEAT ARENA (COREEN) 30 BOOSTERS",
                url="https://distriwiz.com/sv9a",
                game="pokemon",
                language="KR",
                stock_status="preorder",
                is_preorder=True,
            )
            site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = 'pointplus'")
            r_pre_open = sync_scraped_products(db, site, [portfolio_in_stock, stable_a, stable_b, pack_live, open_preorder])
            self.assertEqual(len(r_pre_open.created_alerts), 1)
            self.assertEqual(r_pre_open.created_alerts[0]["event_type"], "PREORDER")

            # Clean up so shared TestEndToEndApp DB remains untouched for other tests
            db.execute("DELETE FROM alert_events WHERE site_key = 'pointplus'")
            db.execute("DELETE FROM products WHERE site_key = 'pointplus'")
            db.execute(
                "UPDATE site_accounts SET baseline_completed = ?, last_products_count = 0 WHERE site_key = 'pointplus'",
                (False,),
            )


if __name__ == "__main__":
    unittest.main()

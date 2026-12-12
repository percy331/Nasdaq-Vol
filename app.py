"""Tableau de bord Nasdaq-100 / VXN dans le terminal (rich).

Mêmes données et mêmes indicateurs que la version web (web.py), plus le GEX :
    python app.py                      # rafraîchissement automatique
    python app.py --fenetre 30         # fenêtre de la vol. réalisée
    python app.py --gex                # profil gamma (GEX) détaillé par strike
    python app.py --une-fois           # affiche une fois et quitte
"""
from __future__ import annotations

import argparse
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
from rich import box
from rich.console import Console, Group
from rich.live import Live
from rich.padding import Padding
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

import config
import data
import gamma
import volatility as volat

BARRES = "▁▂▃▄▅▆▇█"
SEANCES_GRAPHE = 30
LARGEUR_DEUX_COLONNES = 110  # en dessous : sections empilées
LARGEUR_DEUX_COLONNES_GEX = 135
LARGEUR_GAUCHE_GEX = 58

COULEURS_NIVEAU = {"Faible": "green", "Normale": "cyan", "Élevée": "yellow", "Tendue": "red"}
PASTILLES = {"ok": ("●", "green"), "perime": ("●", "yellow"), "indisponible": ("○", "bright_black")}
FLECHES = {"En hausse": ("↑", "red"), "En baisse": ("↓", "green"), "Stable": ("→", "cyan")}
COULEURS_REGIME = {1: "green", -1: "red", 0: "white"}
MARQUES = {"put_wall": "P", "zero_gamma": "0", "call_wall": "C", "spot": "●"}
NOMS_NIVEAUX = {"call_wall": "Call wall", "zero_gamma": "Zéro gamma", "spot": "Cours",
                "put_wall": "Put wall"}
# Mêmes horizons que volatility.HORIZONS, avec des libellés courts.
HORIZONS_COURTS = {"Aujourd'hui": 0, "Il y a 1 sem.": 5, "Il y a 1 mois": 21, "Il y a 3 mois": 63}


def fmt(x, spec, suffixe=""):
    return "—" if x is None or pd.isna(x) else format(x, spec) + suffixe


def sparkline(valeurs, mini=None, maxi=None):
    valeurs = list(valeurs)
    if not valeurs:
        return ""
    mini = min(valeurs) if mini is None else mini
    maxi = max(valeurs) if maxi is None else maxi
    ecart = (maxi - mini) or 1
    return "".join(BARRES[min(7, max(0, int((v - mini) / ecart * 7)))] for v in valeurs)


def titre(texte):
    return Text(f"\n{texte}", style="bold underline")


# --- Statut des données ---

def lignes_statut(d):
    symbole, couleur = PASTILLES[d.statut]
    ligne = Text()
    ligne.append(f"{symbole} ", style=couleur)
    ligne.append(d.nom, style="bold")
    if d.serie is None:
        ligne.append(f" : {d.message}", style="red")
        return [ligne]
    heure = d.recuperee_le.astimezone(ZoneInfo(config.FUSEAU_AFFICHAGE))
    ligne.append(
        f" · dernière obs. {d.derniere_obs:%d/%m/%Y} · récupérée à {heure:%H:%M %Z}",
        style="dim",
    )
    if d.seance_en_cours:
        ligne.append(" · séance en cours (valeur provisoire)", style="yellow")
    lignes = [ligne]
    if d.message:
        lignes.append(Padding(Text(f"⚠ {d.message}", style="yellow"), (0, 0, 0, 2)))
    return lignes


def bloc_statut(ndx_d, vxn_d):
    lignes = lignes_statut(ndx_d) + lignes_statut(vxn_d)
    source = f"Source : {config.SOURCE}"
    if not config.TEMPS_REEL:
        source += " · données différées, non garanties en temps réel"
    lignes.append(Text(source + ".", style="dim"))
    return lignes


# --- Sections ---

def section_indicateurs(ind):
    t = Table.grid(padding=(0, 2))
    t.add_column(style="bold")
    t.add_column(justify="right")
    t.add_column(style="dim")

    var_j, var_5 = ind["var_j"], ind["var_5"]
    t.add_row(
        "Nasdaq-100", f"{ind['prix']:,.2f}",
        Text(f"{ind['var_prix']:+.2f} %", style="green" if ind["var_prix"] >= 0 else "red"),
    )
    t.add_row(
        "VXN (implicite, ~30 j)", Text(f"{ind['vxn']:.2f}", style=ind["couleur"]),
        f"{var_j[0]:+.2f} pt ({var_j[1]:+.1f} %)" if var_j else "",
    )
    t.add_row(
        "VXN sur 5 séances", f"{var_5[0]:+.2f} pt" if var_5 else "—",
        f"{var_5[1]:+.1f} %" if var_5 else "",
    )
    t.add_row(f"Vol. réalisée {ind['fenetre']} séances", fmt(ind["vol_f"], ".2f", " %"), "")
    if ind["fenetre"] != 30:
        t.add_row("Vol. réalisée 30 séances", fmt(ind["vol_30"], ".2f", " %"), "")
    atr, prix = ind["atr"], ind["prix"]
    t.add_row(
        "ATR 14 séances", fmt(atr, ",.0f", " pts"),
        f"{atr / prix * 100:.2f} % du cours" if atr else "",
    )
    t.add_row("Percentile du VXN (1 an)", fmt(ind["pct_vxn"], ".0f", "e"), "")
    if ind["seuils"]:
        niveau = Text(f"● {ind['niveau']}", style=f"bold {ind['couleur']}")
    else:
        niveau = Text("○ Indisponible", style="bright_black")
    t.add_row("Niveau de volatilité", niveau, "")

    seuils = ind["seuils"]
    if seuils:
        a, b, c = seuils["seuils"]
        legende = Text(
            f"Niveaux : Faible < {a:.1f} ≤ Normale < {b:.1f} ≤ Élevée < {c:.1f} ≤ Tendue. "
            f"Seuils relatifs : {seuils['origine']}, pas des valeurs universelles.",
            style="dim",
        )
    else:
        legende = Text(
            "Niveau indisponible : historique du VXN insuffisant pour calculer des seuils.",
            style="dim",
        )
    return [t, legende]


def section_direction(ind):
    lignes = [titre("Direction de la volatilité")]
    for nom, serie in (("VXN (implicite)", ind["s_vxn"]),
                       (f"Réalisée {ind['fenetre']} séances", ind["s_vol_f"])):
        ligne = Text()
        ligne.append(f"{nom} : ", style="bold")
        t = volat.tendance(serie)
        if t:
            fleche, couleur = FLECHES[t["etat"]]
            ligne.append(f"{fleche} {t['etat']}", style=couleur)
            ligne.append(
                f" — {t['delta']:+.2f} pt sur {t['n']} séances (stabilité : ±{t['seuil']:.2f} pt)",
                style="dim",
            )
        else:
            ligne.append("historique insuffisant", style="bright_black")
        lignes.append(ligne)
    return lignes


def section_implicite_realisee(ind):
    lignes = [titre("Implicite vs réalisée")]
    if pd.isna(ind["vol_f"]):
        lignes.append(Text("Vol. réalisée indisponible.", style="bright_black"))
        return lignes
    ecart = ind["vxn"] - ind["vol_f"]
    sens = "au-dessus" if ecart > 0 else "en dessous"
    lecture = "plus" if ecart > 0 else "moins"
    ligne = Text("Le VXN est ")
    ligne.append(sens, style="bold")
    ligne.append(
        f" de la réalisée {ind['fenetre']} séances de {abs(ecart):.2f} pt : les options "
        f"anticipent {lecture} de mouvement que celui observé récemment."
    )
    lignes.append(ligne)
    return lignes


def section_evolution(ind):
    evol = volat.tableau_evolution(
        {"VXN": ind["s_vxn"], "Réal. 20": ind["s_vol_20"], "Réal. 30": ind["s_vol_30"]},
        HORIZONS_COURTS,
    )
    evol["VXN − réal. 20"] = evol["VXN"] - evol["Réal. 20"]
    t = Table(box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False, header_style="bold")
    t.add_column("")
    for col in evol.columns:
        t.add_column(col, justify="right")
    for horizon, ligne in evol.iterrows():
        t.add_row(horizon, *(fmt(x, ".2f") for x in ligne))
    return [titre("Évolution sur plusieurs périodes"), t]


def section_graphes(ind):
    fenetre = ind["fenetre"]
    vols = pd.DataFrame({"vxn": ind["s_vxn"], "real": ind["s_vol_f"]}).dropna().tail(SEANCES_GRAPHE)
    ndx = ind["s_ndx"].tail(SEANCES_GRAPHE)
    lignes = [titre(f"{SEANCES_GRAPHE} dernières séances")]
    if not vols.empty:
        # Même échelle pour l'implicite et la réalisée : les courbes sont comparables.
        mini, maxi = vols.min().min(), vols.max().max()
        for etiquette, col, style in (("VXN", "vxn", ind["couleur"]),
                                      (f"Réal. {fenetre}j", "real", "magenta")):
            ligne = Text(f"{etiquette:<11}", style="bold")
            ligne.append(sparkline(vols[col], mini, maxi), style=style)
            ligne.append(f" {vols[col].iloc[-1]:.1f}", style="dim")
            lignes.append(ligne)
    ligne = Text(f"{'Nasdaq-100':<11}", style="bold")
    ligne.append(sparkline(ndx), style="green" if ndx.iloc[-1] >= ndx.iloc[0] else "red")
    ligne.append(f" {ndx.iloc[-1]:,.0f}", style="dim")
    lignes.append(ligne)
    return lignes


# --- Gamma (GEX) ---

def fmt_dollars(x):
    return f"{x / 1e9:+.2f} Md$" if abs(x) >= 1e9 else f"{x / 1e6:+.0f} M$"


def calculer_gamma(ndx):
    """Analyse GEX des options et conversion des niveaux en points NDX."""
    sym = config.SYMBOLE_OPTIONS
    res = {"options": data.charger_options(sym, config.ECHEANCES_JOURS_MAX),
           "sous_jacent": None, "analyse": None, "erreur": ""}
    if res["options"].contrats is None:
        res["erreur"] = res["options"].message
        return res
    if sym != "^NDX":
        res["sous_jacent"] = data.charger(sym, "1mo", sym)
        serie = res["sous_jacent"].serie
    else:
        serie = ndx
    if serie is None:
        res["erreur"] = f"Cours de {sym} indisponible : GEX non calculé."
        return res
    communs = ndx.index.intersection(serie.index)
    if communs.empty:
        res["erreur"] = f"Aucune séance commune entre le NDX et {sym}."
        return res
    spot = float(serie.iloc[-1])
    a = gamma.analyser(res["options"].contrats, spot, data.maintenant_marche())
    if a is None:
        res["erreur"] = "Aucun contrat d'options exploitable."
        return res
    a["spot"] = spot
    a["ratio"] = float(ndx[communs[-1]] / serie[communs[-1]])  # strike -> points NDX
    a["regime"] = 1 if a["total"] >= 0 else -1
    res["analyse"] = a
    return res


def niveaux_gamma(a):
    """Niveaux clés disponibles, du plus haut au plus bas : [(clé, prix sous-jacent)]."""
    cles = ("call_wall", "zero_gamma", "spot", "put_wall")
    return sorted(((k, a[k]) for k in cles if a[k] is not None), key=lambda x: -x[1])


def ligne_regime(a):
    ligne = Text()
    ligne.append("Régime : ", style="bold")
    regime = "gamma positif" if a["regime"] > 0 else "gamma négatif"
    ligne.append(f"● {regime}", style=f"bold {COULEURS_REGIME[a['regime']]}")
    ligne.append(f" · GEX {fmt_dollars(a['total'])} par 1 %", style="dim")
    return ligne


def tableau_niveaux(a):
    sym = config.SYMBOLE_OPTIONS
    t = Table.grid(padding=(0, 2))
    t.add_column(style="bold")
    t.add_column(justify="right")
    t.add_column(justify="right", style="dim")
    t.add_column(justify="right")
    for cle, prix in niveaux_gamma(a):
        ecart = "" if cle == "spot" else f"{(prix / a['spot'] - 1) * 100:+.1f} %"
        style = "bold" if cle == "spot" else ""
        t.add_row(f"{NOMS_NIVEAUX[cle]} ({MARQUES[cle]})", Text(f"{prix * a['ratio']:,.0f}", style=style),
                  f"{sym} {prix:,.2f}", ecart)
    if a["zero_gamma"] is None:
        t.add_row("Zéro gamma", "—", "", Text(f"aucun à ±{config.AMPLITUDE_ZERO_GAMMA:.0%}", style="dim"))
    return t


def regle_gamma(a, place):
    """Axe des prix coloré selon le signe du GEX, avec les niveaux clés."""
    largeur = max(10, min(40, place - 16))
    prix = [v for _, v in niveaux_gamma(a)]
    bas, haut = min(prix) * 0.99, max(prix) * 1.01
    pas = (haut - bas) / largeur
    cases = [("━", COULEURS_REGIME[gamma.signe_gex(a["courbe"], bas + (i + 0.5) * pas)])
             for i in range(largeur)]
    for cle in ("put_wall", "call_wall", "zero_gamma", "spot"):  # le cours reste visible
        if a[cle] is not None:
            i = min(largeur - 1, int((a[cle] - bas) / pas))
            cases[i] = (MARQUES[cle], "bold white")
    ligne = Text(f"{bas * a['ratio']:,.0f} ", style="dim")
    for car, style in cases:
        ligne.append(car, style=style)
    ligne.append(f" {haut * a['ratio']:,.0f}", style="dim")
    return ligne


def lecture_gamma(a):
    if a["regime"] > 0:
        texte = ("Gamma positif : en se couvrant, les teneurs de marché amortissent "
                 "les mouvements (marché plutôt contenu).")
    else:
        texte = ("Gamma négatif : en se couvrant, les teneurs de marché amplifient "
                 "les mouvements (marché plus nerveux).")
    return Text(texte + " Rouge : zone de gamma négatif, vert : positif.", style="dim")


def section_gamma(g, place):
    sym = config.SYMBOLE_OPTIONS
    lignes = [titre(f"Zones de gamma · GEX {sym}, échéances ≤ {config.ECHEANCES_JOURS_MAX} j")]
    a = g["analyse"]
    if a is None:
        lignes.append(Text(g["erreur"], style="bright_black"))
        return lignes
    lignes += [ligne_regime(a), tableau_niveaux(a), regle_gamma(a, place), lecture_gamma(a),
               Text("Profil détaillé par strike : python app.py --gex", style="dim")]
    return lignes


def graphe_profil(a, largeur_barre):
    """GEX par strike : puts à gauche (rouge), calls à droite (vert), net à droite."""
    cles = [v for _, v in niveaux_gamma(a)]
    spot = a["spot"]
    bas = min([spot * (1 - config.PLAGE_PROFIL)] + cles) * 0.995
    haut = max([spot * (1 + config.PLAGE_PROFIL)] + cles) * 1.005
    reg, pas = gamma.regrouper(a["profil"], bas, haut)
    if reg.empty:
        return [Text("Aucun strike dans la plage affichée.", style="bright_black")]
    echelle = max(reg["call"].max(), -reg["put"].min()) or 1
    sym = config.SYMBOLE_OPTIONS

    def barre(valeur):
        n = round(abs(valeur) / echelle * largeur_barre)
        return "█" * n if n else ("·" if valeur else "")

    t = Table(box=None, padding=(0, 1), show_edge=False, pad_edge=False, header_style="bold")
    t.add_column("NDX", justify="right")
    t.add_column(sym, justify="right", style="dim")
    t.add_column("puts", justify="right", style="red", no_wrap=True, width=largeur_barre)
    t.add_column("", width=1, style="dim")
    t.add_column("calls", justify="left", style="green", no_wrap=True, width=largeur_barre)
    t.add_column("net", justify="right")
    t.add_column("")
    for tranche, ligne in reg.iterrows():
        marques = [NOMS_NIVEAUX[k].lower() for k in ("call_wall", "zero_gamma", "spot", "put_wall")
                   if a[k] is not None and abs(a[k] - tranche) <= pas / 2]
        style = "bold" if abs(spot - tranche) <= pas / 2 else ""
        net = ligne["net"]
        t.add_row(
            Text(f"{tranche * a['ratio']:,.0f}", style=style), f"{tranche:g}",
            barre(ligne["put"]), "│", barre(ligne["call"]),
            Text(fmt_dollars(net).replace(" ", ""), style="green" if net >= 0 else "red"),
            Text(("◄ " + ", ".join(marques)) if marques else "", style="bold"),
        )
    return [titre(f"GEX par strike (tranches de {pas:g} {sym}, $ par 1 %)"), t]


def statut_options(g):
    o = g["options"]
    symbole, couleur = PASTILLES[o.statut]
    ligne = Text()
    ligne.append(f"{symbole} ", style=couleur)
    ligne.append(f"Options {o.symbole}", style="bold")
    if o.contrats is None:
        ligne.append(f" : {o.message}", style="red")
        return [ligne]
    heure = o.recuperee_le.astimezone(ZoneInfo(config.FUSEAU_AFFICHAGE))
    a = g["analyse"]
    detail = f" · {len(o.echeances)} échéances"
    if o.echeances:
        detail += f" ({o.echeances[0][8:]}/{o.echeances[0][5:7]} → {o.echeances[-1][8:]}/{o.echeances[-1][5:7]})"
    if a:
        detail += f" · {a['n_contrats']:,} contrats retenus · OI {a['oi_total']:,.0f}"
    ligne.append(detail + f" · récupérées à {heure:%H:%M %Z}", style="dim")
    lignes = [ligne]
    if o.message:
        lignes.append(Padding(Text(f"⚠ {o.message}", style="yellow"), (0, 0, 0, 2)))
    return lignes


def methode_gamma():
    return Text(
        "\nGEX : montant que les teneurs de marché doivent acheter ou vendre pour rester couverts "
        "si le sous-jacent bouge de 1 %. Estimation : open interest de la veille (publié une fois "
        "par jour), volatilités implicites Yahoo, gamma de Black-Scholes ; hypothèse : teneurs de "
        f"marché acheteurs des calls et vendeurs des puts. {config.SYMBOLE_OPTIONS} seul "
        "(options NDX et NQ non incluses) : un ordre de grandeur, pas une mesure exacte.",
        style="dim",
    )


# --- Assemblage ---

def calculer(ndx_d, vxn_d, fenetre):
    ndx, vxn = ndx_d.serie, vxn_d.serie
    vol_f = volat.vol_realisee(ndx, fenetre)
    vol_20 = volat.vol_realisee(ndx, 20)
    vol_30 = volat.vol_realisee(ndx, 30)
    atr = volat.atr_wilder(ndx_d.ohlc, 14)
    vxn_an = volat.derniere_annee(vxn)
    seuils = volat.seuils_niveaux(vxn_an)
    v = float(vxn.iloc[-1])
    niveau, _ = volat.classer(v, seuils["seuils"]) if seuils else (None, None)
    return {
        "fenetre": fenetre,
        "s_ndx": ndx, "s_vxn": vxn, "s_vol_f": vol_f, "s_vol_20": vol_20, "s_vol_30": vol_30,
        "prix": float(ndx.iloc[-1]),
        "var_prix": float((ndx.iloc[-1] / ndx.iloc[-2] - 1) * 100),
        "vxn": v,
        "var_j": volat.variation(vxn, 1),
        "var_5": volat.variation(vxn, 5),
        "vol_f": vol_f.iloc[-1],
        "vol_30": vol_30.iloc[-1],
        "atr": float(atr.iloc[-1]) if atr is not None else None,
        "pct_vxn": (volat.percentile_rang(vxn_an, v)
                    if len(vxn_an) >= config.HISTORIQUE_MIN_OBS else None),
        "seuils": seuils,
        "niveau": niveau,
        "couleur": COULEURS_NIVEAU.get(niveau, "white"),
    }


def pied(intervalle, legende=True):
    maintenant = datetime.now(ZoneInfo(config.FUSEAU_AFFICHAGE))
    lignes = [
        Text(
            f"Màj {maintenant:%H:%M:%S} · affichage toutes les {intervalle}s · données en cache "
            f"{config.TTL_CACHE_S}s (options {config.TTL_CACHE_OPTIONS_S // 60} min) · "
            "Ctrl+C pour quitter",
            style="dim",
        ),
    ]
    if legende:
        lignes.insert(0, Text(
            "\nVXN : volatilité implicite des options, ~30 j, annualisée. Réalisée : écart-type "
            "des rendements log journaliers, × √252. ATR : amplitude moyenne (Wilder), en points.",
            style="dim",
        ))
    return lignes


def disposer(gauche, droite, deux_colonnes, largeur_gauche=None):
    if not deux_colonnes:
        return Group(*gauche, *droite)
    corps = Table.grid(expand=True, padding=(0, 4))
    if largeur_gauche:
        corps.add_column(width=largeur_gauche)
    else:
        corps.add_column(ratio=1)
    corps.add_column(ratio=1)
    corps.add_row(Group(*gauche), Group(*droite))
    return corps


def construire(fenetre, intervalle, largeur):
    ndx_d = data.charger("^NDX", "1y", "Nasdaq-100")
    vxn_d = data.charger("^VXN", "1y", "VXN")
    statut = bloc_statut(ndx_d, vxn_d)

    def erreur(message):
        return Panel(Group(*statut, Text(f"\n{message}", style="bold red"), *pied(intervalle)),
                     title="📈 NASDAQ VOLATILITÉ", border_style="red", padding=(0, 2))

    if ndx_d.serie is None or vxn_d.serie is None:
        return erreur("Indicateurs indisponibles : aucune valeur n'est inventée.")
    if len(ndx_d.serie) < 40 or len(vxn_d.serie) < 40:
        return erreur("Historique insuffisant pour calculer les indicateurs.")
    try:
        ind = calculer(ndx_d, vxn_d, fenetre)
    except Exception as e:
        return erreur(f"Erreur de calcul : {e}")

    try:
        g = calculer_gamma(ndx_d.serie)
    except Exception as e:
        g = {"analyse": None, "erreur": f"GEX non calculé ({e})."}

    gauche = section_indicateurs(ind) + section_direction(ind) + section_implicite_realisee(ind)
    deux_colonnes = largeur >= LARGEUR_DEUX_COLONNES
    place = (largeur - 10) // 2 if deux_colonnes else largeur - 6
    droite = section_evolution(ind) + section_graphes(ind) + section_gamma(g, place)
    corps = disposer(gauche, droite, deux_colonnes)

    return Panel(
        Group(*statut, Text(""), corps, *pied(intervalle)),
        title="📈 NASDAQ VOLATILITÉ",
        border_style=ind["couleur"],
        padding=(0, 2),
    )


def construire_gex(fenetre, intervalle, largeur):
    """Vue détaillée du gamma : niveaux clés, zones et profil par strike."""
    titre_panneau = "⚡ NASDAQ GAMMA (GEX)"
    ndx_d = data.charger("^NDX", "1y", "Nasdaq-100")
    if ndx_d.serie is None:
        return Panel(Group(*lignes_statut(ndx_d), *pied(intervalle, False)),
                     title=titre_panneau, border_style="red", padding=(0, 2))
    try:
        g = calculer_gamma(ndx_d.serie)
    except Exception as e:
        g = {"options": None, "sous_jacent": None, "analyse": None,
             "erreur": f"GEX non calculé ({e})."}
    statut = lignes_statut(ndx_d)
    if g.get("sous_jacent") is not None:
        statut += lignes_statut(g["sous_jacent"])
    if g.get("options") is not None:
        statut += statut_options(g)
    source = f"Source : {config.SOURCE}"
    if not config.TEMPS_REEL:
        source += " · données différées, non garanties en temps réel"
    statut.append(Text(source + ".", style="dim"))

    a = g["analyse"]
    if a is None:
        options_ko = g.get("options") is not None and g["options"].contrats is None
        message = "GEX non calculé : aucune valeur n'est inventée." if options_ko else g["erreur"]
        return Panel(Group(*statut, Text(f"\n{message}", style="bold red"),
                           *pied(intervalle, False)),
                     title=titre_panneau, border_style="red", padding=(0, 2))

    deux_colonnes = largeur >= LARGEUR_DEUX_COLONNES_GEX
    if deux_colonnes:
        place_gauche, place_droite = LARGEUR_GAUCHE_GEX, largeur - 10 - LARGEUR_GAUCHE_GEX
    else:
        place_gauche = place_droite = largeur - 6
    largeur_barre = max(6, min(25, (place_droite - 52) // 2))
    gauche = [titre("Niveaux clés (points NDX)"), ligne_regime(a), tableau_niveaux(a), Text(""),
              regle_gamma(a, place_gauche), lecture_gamma(a)]
    droite = graphe_profil(a, largeur_barre)
    # Méthode sous les niveaux en deux colonnes, tout en bas sinon.
    (gauche if deux_colonnes else droite).append(methode_gamma())
    return Panel(
        Group(*statut, disposer(gauche, droite, deux_colonnes, LARGEUR_GAUCHE_GEX),
              Text(""), *pied(intervalle, False)),
        title=titre_panneau,
        border_style=COULEURS_REGIME[a["regime"]],
        padding=(0, 2),
    )


def lire_arguments():
    p = argparse.ArgumentParser(description="Volatilité du Nasdaq-100 dans le terminal.")
    p.add_argument("--fenetre", type=int, default=20,
                   help="fenêtre de la volatilité réalisée, en séances (5 à 60, défaut 20)")
    p.add_argument("--intervalle", type=int, default=30,
                   help="rafraîchissement de l'affichage, en secondes (défaut 30)")
    p.add_argument("--gex", action="store_true",
                   help="vue gamma détaillée : niveaux clés et GEX par strike")
    p.add_argument("--une-fois", action="store_true", help="affiche une fois puis quitte")
    args = p.parse_args()
    if not 5 <= args.fenetre <= 60:
        p.error("--fenetre doit être comprise entre 5 et 60")
    if args.intervalle < 5:
        p.error("--intervalle doit valoir au moins 5 secondes")
    return args


def main():
    args = lire_arguments()
    # Les erreurs de téléchargement sont déjà affichées dans le statut des données.
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    console = Console()
    vue = construire_gex if args.gex else construire

    def ecran():
        return vue(args.fenetre, args.intervalle, console.width)

    try:
        if args.une_fois:
            console.print(ecran())
            return
        with Live(ecran(), console=console, refresh_per_second=1) as live:
            while True:
                time.sleep(args.intervalle)
                live.update(ecran())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

"""Tableau de bord Nasdaq-100 / VXN dans le terminal (rich).

Mêmes données et mêmes indicateurs que la version web (web.py) :
    python app.py                      # rafraîchissement automatique
    python app.py --fenetre 30         # fenêtre de la vol. réalisée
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
import volatility as volat

BARRES = "▁▂▃▄▅▆▇█"
SEANCES_GRAPHE = 30
LARGEUR_DEUX_COLONNES = 110  # en dessous : sections empilées

COULEURS_NIVEAU = {"Faible": "green", "Normale": "cyan", "Élevée": "yellow", "Tendue": "red"}
PASTILLES = {"ok": ("●", "green"), "perime": ("●", "yellow"), "indisponible": ("○", "bright_black")}
FLECHES = {"En hausse": ("↑", "red"), "En baisse": ("↓", "green"), "Stable": ("→", "cyan")}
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


def pied(intervalle):
    maintenant = datetime.now(ZoneInfo(config.FUSEAU_AFFICHAGE))
    return [
        Text(
            "\nVXN : volatilité implicite des options, ~30 j, annualisée. Réalisée : écart-type "
            "des rendements log journaliers, × √252. ATR : amplitude moyenne (Wilder), en points.",
            style="dim",
        ),
        Text(
            f"Màj {maintenant:%H:%M:%S} · affichage toutes les {intervalle}s · "
            f"données en cache {config.TTL_CACHE_S}s · Ctrl+C pour quitter",
            style="dim",
        ),
    ]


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

    gauche = section_indicateurs(ind) + section_direction(ind)
    droite = section_implicite_realisee(ind) + section_evolution(ind) + section_graphes(ind)
    if largeur >= LARGEUR_DEUX_COLONNES:
        corps = Table.grid(expand=True, padding=(0, 4))
        corps.add_column(ratio=1)
        corps.add_column(ratio=1)
        corps.add_row(Group(*gauche), Group(*droite))
    else:
        corps = Group(*gauche, *droite)

    return Panel(
        Group(*statut, Text(""), corps, *pied(intervalle)),
        title="📈 NASDAQ VOLATILITÉ",
        border_style=ind["couleur"],
        padding=(0, 2),
    )


def lire_arguments():
    p = argparse.ArgumentParser(description="Volatilité du Nasdaq-100 dans le terminal.")
    p.add_argument("--fenetre", type=int, default=20,
                   help="fenêtre de la volatilité réalisée, en séances (5 à 60, défaut 20)")
    p.add_argument("--intervalle", type=int, default=30,
                   help="rafraîchissement de l'affichage, en secondes (défaut 30)")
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
    try:
        if args.une_fois:
            console.print(construire(args.fenetre, args.intervalle, console.width))
            return
        with Live(construire(args.fenetre, args.intervalle, console.width),
                  console=console, refresh_per_second=1) as live:
            while True:
                time.sleep(args.intervalle)
                live.update(construire(args.fenetre, args.intervalle, console.width))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

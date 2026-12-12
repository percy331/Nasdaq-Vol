"""Exposition gamma des teneurs de marché (GEX), à partir des chaînes d'options.

Hypothèse usuelle, simplificatrice : les teneurs de marché sont acheteurs des calls
et vendeurs des puts détenus par le public. GEX > 0 : en se couvrant, ils amortissent
les mouvements du marché ; GEX < 0 : ils les amplifient.
Fonctions pures, indépendantes de l'affichage.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import config

MULTIPLICATEUR = 100                  # actions (ou indice x 100) par contrat
SECONDES_AN = 365 * 24 * 3600
T_MIN = 1 / (365 * 24)                # 1 heure : évite un gamma infini à l'échéance
IV_MIN, IV_MAX = 0.01, 3.0            # en dehors : volatilité implicite jugée aberrante
PLAGE_STRIKES = 0.25                  # strikes retenus à ± 25 % du cours


def gamma_bs(spot, strike, iv, t, r):
    """Gamma de Black-Scholes (le même pour un call et un put). Accepte des tableaux."""
    racine = iv * np.sqrt(t)
    d1 = (np.log(spot / strike) + (r + 0.5 * iv ** 2) * t) / racine
    return np.exp(-0.5 * d1 ** 2) / np.sqrt(2 * np.pi) / (spot * racine)


def preparer(contrats, spot, maintenant):
    """Ajoute la maturité t (en années) et écarte les contrats inexploitables."""
    expiration = (pd.to_datetime(contrats["echeance"]).dt.tz_localize(config.FUSEAU_MARCHE)
                  + pd.Timedelta(hours=16))
    t = (expiration - pd.Timestamp(maintenant)).dt.total_seconds() / SECONDES_AN
    c = contrats.assign(t=t.to_numpy())
    garder = (
        (c["oi"] > 0)
        & c["iv"].between(IV_MIN, IV_MAX)
        & (c["t"] > 0)
        & ((c["strike"] / spot - 1).abs() <= PLAGE_STRIKES)
    )
    c = c[garder].copy()
    c["t"] = c["t"].clip(lower=T_MIN)
    return c


def gex_contrats(contrats, spot, r=None):
    """GEX de chaque contrat, en $ pour un mouvement de 1 % du sous-jacent (puts < 0)."""
    r = config.TAUX_SANS_RISQUE if r is None else r
    g = gamma_bs(spot, contrats["strike"].to_numpy(), contrats["iv"].to_numpy(),
                 contrats["t"].to_numpy(), r)
    signe = np.where(contrats["type"].to_numpy() == "call", 1.0, -1.0)
    return signe * g * contrats["oi"].to_numpy() * MULTIPLICATEUR * spot ** 2 * 0.01


def profil(contrats, spot):
    """GEX par strike au cours actuel : colonnes call, put et net."""
    df = contrats.assign(gex=gex_contrats(contrats, spot))
    p = df.pivot_table(index="strike", columns="type", values="gex", aggfunc="sum",
                       fill_value=0.0)
    for col in ("call", "put"):
        if col not in p:
            p[col] = 0.0
    p["net"] = p["call"] + p["put"]
    return p[["call", "put", "net"]].sort_index()


def courbe_gex(contrats, spot, amplitude=None, points=241):
    """GEX total si le sous-jacent cotait chacun des prix d'une grille autour du cours."""
    a = config.AMPLITUDE_ZERO_GAMMA if amplitude is None else amplitude
    grille = np.linspace(spot * (1 - a), spot * (1 + a), points)
    return pd.Series([gex_contrats(contrats, s).sum() for s in grille], index=grille)


def zero_gamma(courbe, spot):
    """Prix où le GEX total change de signe, le plus proche du cours. None si aucun."""
    x, y = courbe.index.to_numpy(), courbe.to_numpy()
    i = np.where(np.sign(y[:-1]) * np.sign(y[1:]) < 0)[0]
    if len(i) == 0:
        return None
    racines = x[i] - y[i] * (x[i + 1] - x[i]) / (y[i + 1] - y[i])
    return float(racines[np.argmin(np.abs(racines - spot))])


def analyser(contrats, spot, maintenant):
    """Profil, GEX total, call wall, put wall et zéro gamma. None si rien d'exploitable."""
    c = preparer(contrats, spot, maintenant)
    if c.empty:
        return None
    p = profil(c, spot)
    courbe = courbe_gex(c, spot)
    total = float(p["net"].sum())
    return {
        "profil": p,
        "courbe": courbe,
        "total": total,
        "call_wall": float(p["call"].idxmax()) if p["call"].max() > 0 else None,
        "put_wall": float(p["put"].idxmin()) if p["put"].min() < 0 else None,
        "zero_gamma": zero_gamma(courbe, spot),
        "n_contrats": len(c),
        "oi_total": float(c["oi"].sum()),
    }


def signe_gex(courbe, prix):
    """Signe du GEX total au prix donné (interpolé sur la courbe) : +1, -1 ou 0."""
    return int(np.sign(np.interp(prix, courbe.index.to_numpy(), courbe.to_numpy())))


def regrouper(p, bas, haut, lignes_max=24):
    """Profil par tranches de strikes de pas « rond » entre bas et haut (affichage)."""
    brut = (haut - bas) / lignes_max
    puissance = 10 ** np.floor(np.log10(brut))
    pas = next(m * puissance for m in (1, 2, 2.5, 5, 10) if m * puissance >= brut)
    q = p[(p.index >= bas) & (p.index <= haut)]
    if q.empty:
        return q, pas
    tranches = (np.round(q.index.to_numpy() / pas) * pas).round(6)
    return q.groupby(tranches).sum().sort_index(ascending=False), pas

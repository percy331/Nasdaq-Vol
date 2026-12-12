# Nasdaq-Vol

Suivi de la volatilité du Nasdaq-100 et de l'exposition gamma des teneurs de marché (GEX),
en deux versions qui partagent les mêmes calculs :

- **Terminal** (`app.py`) : tableau de bord rafraîchi automatiquement.
- **Web** (`web.py`) : page Streamlit avec graphiques interactifs.

Données : Yahoo Finance (via `yfinance`), **différées**, sans clé d'API.

## Ce qui est affiché

**Volatilité**

- Nasdaq-100 et variation du jour ; VXN (volatilité implicite à ~30 jours) et ses variations
  sur 1 et 5 séances.
- Volatilité réalisée sur N séances (réglable) et sur 30 séances ; ATR 14 séances.
- Niveau de volatilité (Faible, Normale, Élevée, Tendue) à partir des percentiles du VXN sur
  un an, et percentile actuel du VXN.
- Direction de la volatilité (en hausse, en baisse, stable) ; comparaison implicite et réalisée ;
  évolution sur 1 semaine, 1 mois et 3 mois.
- Statut des données : dernière observation, heure de récupération, séance en cours, données
  périmées ou indisponibles. Aucune valeur n'est inventée quand une donnée manque.

**Gamma (GEX)**

- Régime de gamma (positif : mouvements amortis ; négatif : mouvements amplifiés) et GEX total,
  en dollars par mouvement de 1 %.
- Niveaux clés convertis en points NDX : **zéro gamma** (niveau où le GEX total change de
  signe), **call wall** et **put wall**.
- Profil du GEX par strike (calls et puts) et zones de gamma positif ou négatif.

## Installation

```bash
git clone https://github.com/percy331/Nasdaq-Vol.git
cd Nasdaq-Vol
pip install -r requirements.txt
```

Sans git : bouton vert **Code** sur GitHub, puis **Download ZIP**, et décompresser.
Sous Windows, si `python` ou `pip` ne répond pas, utiliser `py` et `py -m pip`.

## Utilisation

### Terminal

```bash
python app.py                  # tableau de bord, rafraîchi toutes les 30 s
python app.py --gex            # vue gamma détaillée (niveaux clés et GEX par strike)
python app.py --fenetre 30     # fenêtre de la volatilité réalisée (5 à 60 séances)
python app.py --intervalle 60  # rafraîchissement de l'affichage, en secondes
python app.py --une-fois       # affiche une fois puis quitte
```

`Ctrl+C` pour quitter. Le tableau passe sur deux colonnes à partir de 110 caractères de large
(135 pour `--gex`). Sous Windows, Windows Terminal affiche mieux les symboles que l'ancienne
invite de commandes.

### Web

```bash
streamlit run web.py
```

La page s'ouvre sur http://localhost:8501. La barre latérale règle la période affichée,
la fenêtre de volatilité réalisée et les échéances d'options prises en compte pour le GEX ;
le bouton « Rafraîchir » vide le cache. `Ctrl+C` dans le terminal pour arrêter.

## Réglages

Tout se règle dans `config.py`, entre autres :

| Paramètre | Rôle | Défaut |
|---|---|---|
| `FUSEAU_AFFICHAGE` | fuseau des heures affichées | `Europe/Paris` |
| `TTL_CACHE_S` | durée du cache des cours (s) | 300 |
| `SEUILS_MANUELS` | seuils fixes du VXN au lieu des percentiles, ex. `(15, 20, 30)` | `None` |
| `SYMBOLE_OPTIONS` | options utilisées pour le GEX (`"QQQ"` ou `"^NDX"`) | `QQQ` |
| `ECHEANCES_JOURS_MAX` | échéances d'options retenues (jours) | 45 |
| `TTL_CACHE_OPTIONS_S` | durée du cache des options (s) | 1800 |
| `TAUX_SANS_RISQUE` | taux utilisé dans le gamma de Black-Scholes | 0,04 |

## Organisation du code

| Fichier | Contenu |
|---|---|
| `app.py` | version terminal (rich) |
| `web.py` | version web (Streamlit, graphiques Altair) |
| `data.py` | téléchargement, cache, horodatage et statut des cours et des options |
| `volatility.py` | indicateurs de volatilité |
| `gamma.py` | gamma de Black-Scholes, GEX, zéro gamma, call wall et put wall |
| `config.py` | paramètres |
| `vol.py` | script minimal : VXN et volatilité réalisée 20 jours |

## Limites

- Données **différées** et non garanties en temps réel ; les jours fériés ne sont pas gérés
  dans le calcul de fraîcheur.
- Le GEX est une **estimation** : open interest de la veille (publié une fois par jour),
  volatilités implicites de Yahoo, gamma de Black-Scholes, et hypothèse usuelle selon laquelle
  les teneurs de marché sont acheteurs des calls et vendeurs des puts. Seules les options QQQ
  sont prises en compte (pas les options NDX ni NQ) : c'est un ordre de grandeur.
- Outil d'information, pas un conseil en investissement.

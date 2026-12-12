"""Paramètres du projet (modifiables)."""

# --- Données ---
SOURCE = "Yahoo Finance (via yfinance)"
TEMPS_REEL = False                    # données différées
TTL_CACHE_S = 300                     # durée du cache, en secondes
FUSEAU_MARCHE = "America/New_York"
FUSEAU_AFFICHAGE = "Europe/Paris"     # change-le si besoin
RETARD_MAX_JOURS_OUVRES = 1           # au-delà : donnée périmée

# --- Classification de la volatilité (VXN des 12 derniers mois) ---
# Faible < P25 <= Normale < P75 <= Élevée < P90 <= Tendue
PERCENTILES_NIVEAUX = (25, 75, 90)
SEUILS_MANUELS = None                 # ex. (15, 20, 30) pour imposer tes seuils
HISTORIQUE_MIN_OBS = 200              # séances minimum pour les percentiles

# --- Tendance de la volatilité ---
SEANCES_TENDANCE = 5                  # comparaison à il y a 5 séances
FACTEUR_STABILITE = 0.5               # stable si variation < 0,5 x écart-type habituel

# --- Gamma (GEX) ---
SYMBOLE_OPTIONS = "QQQ"               # options les plus liquides sur le Nasdaq-100 ("^NDX" possible)
ECHEANCES_JOURS_MAX = 45              # échéances prises en compte (jours calendaires)
TAUX_SANS_RISQUE = 0.04               # pour le gamma de Black-Scholes
TTL_CACHE_OPTIONS_S = 1800            # l'open interest n'est publié qu'une fois par jour
AMPLITUDE_ZERO_GAMMA = 0.15           # recherche du zéro gamma à ± 15 % du cours
PLAGE_PROFIL = 0.06                   # profil par strike affiché à ± 6 % du cours

from zoneinfo import ZoneInfo

import altair as alt
import pandas as pd
import streamlit as st

import config
import data
import gamma
import volatility as volat

st.set_page_config(page_title="Nasdaq Volatilité", page_icon="📈", layout="wide")
st.title("📈 Nasdaq – Volatilité")

MOIS = {"3mo": 3, "6mo": 6, "1y": 12, "2y": 24}
periode = st.sidebar.selectbox("Période d'affichage", list(MOIS), index=1)
fenetre = st.sidebar.slider("Fenêtre vol. réalisée (séances)", 5, 60, 20)
jours_options = st.sidebar.slider(
    "Échéances d'options pour le GEX (jours)", 7, 90, config.ECHEANCES_JOURS_MAX
)
if st.sidebar.button("🔄 Rafraîchir"):
    data.vider_cache()


def fmt(x, spec):
    return "—" if x is None or pd.isna(x) else format(x, spec)


PASTILLES = {"ok": "🟢", "perime": "🟡", "indisponible": "⚪"}
# GEX : paire divergente validée (bleu = positif / calls, rouge = négatif / puts).
BLEU, ROUGE = "#257de0", "#ec4647"
# Gris lisibles sur fond clair comme sombre (le thème actif n'est pas fiable au 1er chargement).
GRIS_REPERE, GRIS_TEXTE = "#8c8c8c", "#777777"
HAUTEUR_GRAPHE = 340
MARGE_ETIQUETTES = 1.35  # place en haut du graphe pour les noms des repères
NOMS_NIVEAUX = {"call_wall": "Call wall", "zero_gamma": "Zéro gamma", "spot": "Cours",
                "put_wall": "Put wall"}
ZONES = alt.Scale(domain=["Gamma positif", "Gamma négatif"], range=[BLEU, ROUGE])


def afficher_statut(d):
    pastille = PASTILLES[d.statut]
    if d.serie is None:
        st.error(f"{pastille} {d.nom} : {d.message}")
        return
    heure = d.recuperee_le.astimezone(ZoneInfo(config.FUSEAU_AFFICHAGE))
    ligne = (
        f"{pastille} **{d.nom}** · {d.source} · dernière obs. {d.derniere_obs:%d/%m/%Y}"
        f" · récupérée à {heure:%H:%M %Z}"
    )
    if d.seance_en_cours:
        ligne += " · séance en cours (valeur provisoire)"
    st.caption(ligne)
    if d.message:
        st.warning(d.message)


def fmt_dollars(x):
    return f"{x / 1e9:+.2f} Md$" if abs(x) >= 1e9 else f"{x / 1e6:+.0f} M$"


def afficher_statut_options(g):
    if g["sous_jacent"] is not None:
        afficher_statut(g["sous_jacent"])
    o = g["options"]
    pastille = PASTILLES[o.statut]
    if o.contrats is None:
        st.error(f"{pastille} Options {o.symbole} : {o.message}")
        return
    heure = o.recuperee_le.astimezone(ZoneInfo(config.FUSEAU_AFFICHAGE))
    ligne = f"{pastille} **Options {o.symbole}** · {o.source}"
    if o.echeances:
        debut, fin = pd.Timestamp(o.echeances[0]), pd.Timestamp(o.echeances[-1])
        ligne += f" · {len(o.echeances)} échéances du {debut:%d/%m} au {fin:%d/%m/%Y}"
    if g["analyse"]:
        ligne += f" · {g['analyse']['n_contrats']:,} contrats retenus"
    ligne += f" · récupérées à {heure:%H:%M %Z} · open interest de la veille"
    st.caption(ligne)
    if o.message:
        st.warning(o.message)


def rangs_etiquettes(xs, ecart_min):
    """Rang vertical de chaque étiquette (xs croissants) pour qu'elles ne se chevauchent pas."""
    fins, rangs = [], []
    for x in xs:
        for r, fin in enumerate(fins):
            if x - fin >= ecart_min:
                fins[r] = x
                rangs.append(r)
                break
        else:
            fins.append(x)
            rangs.append(len(fins) - 1)
    return rangs


def reperes(niveaux, domaine):
    """Lignes de référence pointillées, avec nom et valeur, sans chevauchement."""
    df = pd.DataFrame(niveaux, columns=["nom", "x"]).sort_values("x")
    df["etiquette"] = df["nom"] + " " + df["x"].map(lambda v: f"{v:,.0f}")
    largeur = domaine[1] - domaine[0]
    df["y"] = [10 + 15 * r for r in rangs_etiquettes(df["x"].tolist(), largeur * 0.14)]
    df["a_droite"] = df["x"] > domaine[1] - largeur * 0.15  # étiquette à gauche du trait
    base = alt.Chart(df)
    regles = base.mark_rule(strokeDash=[6, 4], strokeWidth=1.5, color=GRIS_REPERE).encode(
        x="x:Q",
        tooltip=[alt.Tooltip("nom:N", title="Niveau"),
                 alt.Tooltip("x:Q", title="Points NDX", format=",.0f")],
    )
    textes = [
        base.transform_filter(alt.datum.a_droite == droite)
        .mark_text(align="right" if droite else "left", dx=-4 if droite else 4, fontSize=11,
                   color=GRIS_TEXTE, tooltip=None)
        .encode(x="x:Q", y=alt.Y("y:Q", scale=None), text="etiquette:N")
        for droite in (False, True)
    ]
    return [regles, *textes]


def profil_affiche(a):
    """Profil par tranches sur ± PLAGE_PROFIL du cours, élargi aux niveaux clés."""
    cles = [v for _, v in gamma.niveaux_cles(a)]
    bas = min([a["spot"] * (1 - config.PLAGE_PROFIL)] + cles) * 0.995
    haut = max([a["spot"] * (1 + config.PLAGE_PROFIL)] + cles) * 1.005
    reg, pas = gamma.regrouper(a["profil"], bas, haut, lignes_max=48)
    return reg, pas, bas, haut


def graphe_profil(a):
    """GEX par strike (calls au-dessus de zéro, puts en dessous) sur fond de zones de gamma."""
    ratio = a["ratio"]
    reg, pas, bas, haut = profil_affiche(a)
    domaine = [bas * ratio, haut * ratio]
    axe_x = alt.X("x0:Q", title="Niveau du Nasdaq-100 (points)",
                  scale=alt.Scale(domain=domaine, nice=False, zero=False),
                  axis=alt.Axis(format=",.0f"))

    zones = pd.DataFrame([
        {"x0": d * ratio, "x1": f * ratio, "zone": "Gamma positif" if s > 0 else "Gamma négatif"}
        for d, f, s in gamma.zones(a["courbe"], bas, haut) if s != 0
    ])
    fond = alt.Chart(zones).mark_rect(opacity=0.08, clip=True, tooltip=None).encode(
        x=axe_x, x2="x1:Q",
        color=alt.Color("zone:N", scale=ZONES,
                        legend=alt.Legend(title="Zone", orient="top", symbolOpacity=0.3)),
    )
    barres = pd.DataFrame([
        {"type": t, "x0": (k - pas * 0.4) * ratio, "x1": (k + pas * 0.4) * ratio,
         "gex": r[col] / 1e6, "ndx": k * ratio, "strike": k, "net": r["net"] / 1e6}
        for k, r in reg.iterrows() for t, col in (("Calls", "call"), ("Puts", "put"))
    ])
    sym = config.SYMBOLE_OPTIONS
    encodage = dict(
        x=axe_x, x2="x1:Q",
        y=alt.Y("gex:Q", title="GEX (M$ par 1 %)",
                scale=alt.Scale(domain=[barres["gex"].min() * 1.05,
                                        max(barres["gex"].max(), 0) * MARGE_ETIQUETTES])),
        y2=alt.datum(0),
        color=alt.Color("type:N", scale=alt.Scale(domain=["Calls", "Puts"], range=[BLEU, ROUGE]),
                        legend=alt.Legend(title=None, orient="top")),
        tooltip=[
            alt.Tooltip("ndx:Q", title="≈ points NDX", format=",.0f"),
            alt.Tooltip("strike:Q", title=f"Strike {sym} (tranche de {pas:g})"),
            alt.Tooltip("type:N", title="Type"),
            alt.Tooltip("gex:Q", title="GEX (M$ / 1 %)", format="+,.0f"),
            alt.Tooltip("net:Q", title="Net du strike (M$ / 1 %)", format="+,.0f"),
        ],
    )
    calls = alt.Chart(barres).transform_filter(alt.datum.type == "Calls").mark_bar(
        clip=True, cornerRadiusTopLeft=4, cornerRadiusTopRight=4).encode(**encodage)
    puts = alt.Chart(barres).transform_filter(alt.datum.type == "Puts").mark_bar(
        clip=True, cornerRadiusBottomLeft=4, cornerRadiusBottomRight=4).encode(**encodage)
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=GRIS_REPERE, opacity=0.6, tooltip=None).encode(y="y:Q")
    niveaux = [(NOMS_NIVEAUX[k], v * ratio) for k, v in gamma.niveaux_cles(a)]
    # Calls et puts partagent une échelle de couleur ; le fond a la sienne.
    return (alt.layer(fond, alt.layer(calls, puts), zero, *reperes(niveaux, domaine))
            .resolve_scale(color="independent").properties(height=HAUTEUR_GRAPHE))


def graphe_courbe(a):
    """GEX total si le Nasdaq-100 cotait chaque niveau : où il change de signe."""
    ratio = a["ratio"]
    x = a["courbe"].index.to_numpy() * ratio
    y = a["courbe"].to_numpy() / 1e9

    def zone(v):
        return "Gamma positif" if v >= 0 else "Gamma négatif"

    lignes, seg = [], 0
    for i in range(len(x)):
        if i and y[i - 1] * y[i] < 0:  # point de bascule ajouté aux deux segments
            r = x[i - 1] - y[i - 1] * (x[i] - x[i - 1]) / (y[i] - y[i - 1])
            lignes.append((r, 0.0, seg, zone(y[i - 1])))
            seg += 1
            lignes.append((r, 0.0, seg, zone(y[i])))
        lignes.append((x[i], y[i], seg, zone(y[i])))
    df = pd.DataFrame(lignes, columns=["ndx", "gex", "seg", "zone"])
    domaine = [float(x[0]), float(x[-1])]
    axe_x = alt.X("ndx:Q", title="Niveau du Nasdaq-100 (points)",
                  scale=alt.Scale(domain=domaine, nice=False, zero=False),
                  axis=alt.Axis(format=",.0f"))
    couleur = alt.Color("zone:N", scale=ZONES, legend=alt.Legend(
        title=None, orient="top", symbolType="stroke", symbolStrokeWidth=2, symbolOpacity=1))
    base = alt.Chart(df).encode(x=axe_x, detail="seg:N")
    aire = base.mark_area(opacity=0.1, tooltip=None).encode(
        y=alt.Y("gex:Q", title="GEX total (Md$ par 1 %)",
                scale=alt.Scale(domain=[min(y.min(), 0) * 1.05, max(y.max(), 0) * MARGE_ETIQUETTES])),
        y2=alt.datum(0), color=couleur)
    ligne = base.mark_line(strokeWidth=2, strokeCap="round", strokeJoin="round",
                           tooltip=None).encode(
        y="gex:Q", color=couleur)

    # Survol : traits invisibles pleine hauteur (zone de survol large) + curseur et point.
    survol = alt.selection_point(nearest=True, on="mouseover", fields=["ndx"], empty=False)
    capteurs = alt.Chart(df).mark_rule(opacity=0, strokeWidth=8).encode(
        x="ndx:Q",
        tooltip=[alt.Tooltip("ndx:Q", title="Niveau NDX", format=",.0f"),
                 alt.Tooltip("gex:Q", title="GEX total (Md$ / 1 %)", format="+.2f"),
                 alt.Tooltip("zone:N", title="Zone")],
    ).add_params(survol)
    curseur = alt.Chart(df).mark_rule(color=GRIS_REPERE, opacity=0.6, tooltip=None).encode(
        x="ndx:Q").transform_filter(survol)
    point = alt.Chart(df).mark_point(filled=True, size=90, stroke="white", strokeWidth=2,
                                     opacity=1, tooltip=None).encode(
        x="ndx:Q", y="gex:Q", color=couleur).transform_filter(survol)
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=GRIS_REPERE, opacity=0.6, tooltip=None).encode(y="y:Q")
    niveaux = [(NOMS_NIVEAUX[k], a[k] * ratio) for k in ("spot", "zero_gamma") if a[k] is not None]
    return alt.layer(aire, zero, ligne, curseur, point, *reperes(niveaux, domaine), capteurs
                     ).properties(height=HAUTEUR_GRAPHE)


def lecture_gamma(a):
    if a["regime"] > 0:
        texte = ("**Gamma positif** : pour rester couverts, les teneurs de marché vendent quand "
                 "le marché monte et achètent quand il baisse, ce qui tend à **amortir** les "
                 "mouvements.")
    else:
        texte = ("**Gamma négatif** : pour rester couverts, les teneurs de marché vendent quand "
                 "le marché baisse et achètent quand il monte, ce qui tend à **amplifier** les "
                 "mouvements.")
    zg = a["zero_gamma"]
    if zg is not None:
        ecart = (zg / a["spot"] - 1) * 100
        position = "sous le" if ecart > 0 else "au-dessus du"
        texte += (f" Le cours est {abs(ecart):.1f} % {position} zéro gamma "
                  f"({zg * a['ratio']:,.0f} points NDX).")
    return texte


# --- Données (1 an minimum : nécessaire au percentile et aux seuils) ---
periode_calc = "2y" if periode == "2y" else "1y"
ndx_d = data.charger("^NDX", periode_calc, "Nasdaq-100")
vxn_d = data.charger("^VXN", periode_calc, "VXN")
afficher_statut(ndx_d)
afficher_statut(vxn_d)
if not config.TEMPS_REEL:
    st.caption("⏱ Données différées : non garanties en temps réel.")
if ndx_d.serie is None or vxn_d.serie is None:
    st.stop()

ndx, vxn = ndx_d.serie, vxn_d.serie
if len(ndx) < 40 or len(vxn) < 40:
    st.error("Historique insuffisant pour calculer les indicateurs.")
    st.stop()

# --- Calculs ---
vol_f = volat.vol_realisee(ndx, fenetre)
vol_20 = volat.vol_realisee(ndx, 20)
vol_30 = volat.vol_realisee(ndx, 30)
atr = volat.atr_wilder(ndx_d.ohlc, 14)
vxn_an = volat.derniere_annee(vxn)
seuils = volat.seuils_niveaux(vxn_an)

prix = ndx.iloc[-1]
var_prix = (prix / ndx.iloc[-2] - 1) * 100
v = vxn.iloc[-1]
var_j = volat.variation(vxn, 1)
var_5 = volat.variation(vxn, 5)
pct_vxn = volat.percentile_rang(vxn_an, v) if len(vxn_an) >= config.HISTORIQUE_MIN_OBS else None
atr_val = float(atr.iloc[-1]) if atr is not None else None

# --- Indicateurs principaux ---
l1 = st.columns(4)
l1[0].metric("Nasdaq-100", f"{prix:,.0f}", f"{var_prix:+.2f} %")
l1[1].metric(
    "VXN (implicite, ~30 j)", f"{v:.2f}",
    f"{var_j[0]:+.2f} pt ({var_j[1]:+.1f} %)" if var_j else None, delta_color="off",
)
l1[2].metric(f"Vol. réalisée {fenetre} séances", f"{fmt(vol_f.iloc[-1], '.2f')} %")
if seuils:
    nom_niveau, icone = volat.classer(v, seuils["seuils"])
    l1[3].metric("Niveau de volatilité", f"{icone} {nom_niveau}")
else:
    l1[3].metric("Niveau de volatilité", "⚪ Indisponible")

l2 = st.columns(4)
l2[0].metric("Vol. réalisée 30 séances", f"{fmt(vol_30.iloc[-1], '.2f')} %")
l2[1].metric(
    "ATR 14 séances", f"{fmt(atr_val, ',.0f')} pts",
    f"{atr_val / prix * 100:.2f} % du cours" if atr_val else None, delta_color="off",
)
l2[2].metric(
    "Percentile du VXN (1 an)", f"{pct_vxn:.0f}e" if pct_vxn is not None else "—",
    help="Part des séances de l'année écoulée où le VXN était plus bas qu'aujourd'hui.",
)
l2[3].metric(
    "VXN sur 5 séances", f"{var_5[0]:+.2f} pt" if var_5 else "—",
    f"{var_5[1]:+.1f} %" if var_5 else None, delta_color="off",
)

if seuils:
    a, b, c = seuils["seuils"]
    st.caption(
        f"Niveaux : Faible < {a:.1f} ≤ Normale < {b:.1f} ≤ Élevée < {c:.1f} ≤ Tendue. "
        f"Seuils relatifs ({seuils['origine']}) : ils décrivent l'historique récent, "
        "ce ne sont pas des valeurs universelles."
    )
else:
    st.caption("⚪ Niveau indisponible : historique du VXN insuffisant pour calculer des seuils.")

# --- Direction de la volatilité ---
st.subheader("Direction de la volatilité")
for nom, serie in (("VXN (implicite)", vxn), (f"Réalisée {fenetre} séances", vol_f)):
    t = volat.tendance(serie)
    if t:
        st.markdown(
            f"**{nom}** : {t['icone']} {t['etat']} — {t['delta']:+.2f} pt sur {t['n']} séances "
            f"(zone de stabilité : ±{t['seuil']:.2f} pt)"
        )
    else:
        st.markdown(f"**{nom}** : ⚪ historique insuffisant")

# --- Implicite vs réalisée ---
st.subheader("Implicite vs réalisée")
if pd.notna(vol_f.iloc[-1]):
    ecart = v - vol_f.iloc[-1]
    sens = "au-dessus" if ecart > 0 else "en dessous"
    lecture = (
        "les options anticipent plus de mouvement que celui observé récemment"
        if ecart > 0 else
        "les options anticipent moins de mouvement que celui observé récemment"
    )
    st.markdown(f"Le VXN est **{sens}** de la réalisée de {abs(ecart):.2f} pt : {lecture}.")
st.caption(
    "VXN : volatilité implicite, anticipée par les options sur environ 30 jours, annualisée, "
    "en points de %. Volatilité réalisée : passée, calculée sur les N dernières séances à partir "
    "des rendements logarithmiques journaliers, annualisée (× √252), en %. "
    "ATR : amplitude moyenne journalière (lissage de Wilder), en points d'indice."
)

# --- Évolution sur plusieurs périodes ---
st.subheader("Évolution sur plusieurs périodes")
evol = volat.tableau_evolution(
    {"VXN": vxn, "Réalisée 20 séances": vol_20, "Réalisée 30 séances": vol_30}
)
evol["Écart VXN − réalisée 20"] = evol["VXN"] - evol["Réalisée 20 séances"]
st.dataframe(evol.apply(lambda col: col.map(lambda x: fmt(x, ".2f"))))

# --- Graphiques ---
debut = ndx.index[-1] - pd.DateOffset(months=MOIS[periode])
st.subheader("Volatilité implicite vs réalisée")
df = pd.DataFrame(
    {"VXN (implicite)": vxn, f"Réalisée {fenetre}j": vol_f, "Réalisée 30j": vol_30}
).dropna()
st.line_chart(df[df.index >= debut])

st.subheader("Nasdaq-100")
st.line_chart(ndx[ndx.index >= debut])

# --- Gamma (GEX) ---
st.divider()
st.header("⚡ Gamma (GEX)")
g = gamma.calculer_nasdaq(ndx, jours_options)
afficher_statut_options(g)
a = g["analyse"]
if a is None:
    if g["options"].contrats is not None:
        st.warning(f"GEX non calculé : {g['erreur']}")
else:
    sym = config.SYMBOLE_OPTIONS
    g1 = st.columns(5)
    g1[0].metric(
        "Régime gamma", "🔵 Positif" if a["regime"] > 0 else "🔴 Négatif",
        help="Signe du GEX total au cours actuel.",
    )
    g1[1].metric(
        "GEX total", f"{fmt_dollars(a['total'])}", "par mouvement de 1 %", delta_color="off",
        help="Montant que les teneurs de marché doivent acheter ou vendre pour rester couverts "
             "si le sous-jacent bouge de 1 %.",
    )
    for col, cle in zip(g1[2:], ("zero_gamma", "call_wall", "put_wall")):
        v = a[cle]
        col.metric(
            f"{NOMS_NIVEAUX[cle]} (NDX)", f"{v * a['ratio']:,.0f}" if v is not None else "—",
            f"{(v / a['spot'] - 1) * 100:+.1f} % vs cours" if v is not None else None,
            delta_color="off",
            help=f"{sym} {v:.2f}" if v is not None else
                 f"Aucun changement de signe à ±{config.AMPLITUDE_ZERO_GAMMA:.0%} du cours.",
        )
    st.markdown(lecture_gamma(a))

    st.subheader("GEX par strike et zones de gamma")
    st.altair_chart(graphe_profil(a), width="stretch")
    st.caption(
        f"Calls au-dessus de zéro, puts en dessous, par tranches de strikes {sym} converties en "
        "points NDX. Fond bleu : zone de gamma positif ; fond rouge : zone de gamma négatif "
        "(signe du GEX total si le cours s'y trouvait)."
    )

    st.subheader("GEX total selon le niveau du Nasdaq-100")
    st.altair_chart(graphe_courbe(a), width="stretch")
    st.caption("Le zéro gamma est le niveau où cette courbe change de signe.")

    with st.expander("Tableau des données du profil"):
        reg = profil_affiche(a)[0]
        table = pd.DataFrame({
            "Points NDX": (reg.index * a["ratio"]).round(0),
            f"Strike {sym}": reg.index,
            "Calls (M$ / 1 %)": (reg["call"] / 1e6).round(1),
            "Puts (M$ / 1 %)": (reg["put"] / 1e6).round(1),
            "Net (M$ / 1 %)": (reg["net"] / 1e6).round(1),
        })
        st.dataframe(table, hide_index=True)

    st.caption(
        "Estimation : open interest de la veille (publié une fois par jour), volatilités "
        "implicites Yahoo, gamma de Black-Scholes ; hypothèse usuelle : teneurs de marché "
        f"acheteurs des calls et vendeurs des puts. {sym} seul (options NDX et NQ non incluses) : "
        "un ordre de grandeur, pas une mesure exacte."
    )


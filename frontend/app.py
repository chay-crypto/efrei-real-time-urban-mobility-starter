"""Dashboard métier de la flotte Dott à Paris.

Lancement : streamlit run frontend/app.py   (l'API doit tourner)
"""
from __future__ import annotations

import sys
from pathlib import Path

import plotly.express as px
import plotly.graph_objects as go
import pydeck as pdk
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from frontend import view_model as vm  # noqa: E402
from frontend.api_client import ApiError, MobilityApi  # noqa: E402

PARIS = {"latitude": 48.8566, "longitude": 2.3522}
HISTORY_PERIODS = {"6 dernières heures": 6, "24 dernières heures": 24, "7 derniers jours": 168}

st.set_page_config(page_title="Flotte Dott – Paris", page_icon="🛴", layout="wide")
api = MobilityApi()


# --- barre latérale : filtres --------------------------------------------------

st.sidebar.header("Filtres")
only_critical = st.sidebar.toggle("Uniquement batterie < 20 %", help="Cas d'usage : véhicules à recharger")
battery_range = st.sidebar.slider("Batterie (%)", 0, 100, (0, 100), disabled=only_critical)
min_range = st.sidebar.number_input("Autonomie minimale (km)", min_value=0.0, value=0.0, step=5.0)
availability = st.sidebar.radio("Disponibilité", list(vm.AVAILABILITY_CHOICES), horizontal=True)
try:
    types = ["Tous"] + api.vehicle_types()
except ApiError:
    types = ["Tous"]
vehicle_type = st.sidebar.selectbox("Type de véhicule", types)
period = st.sidebar.selectbox("Période de l'historique", list(HISTORY_PERIODS), index=1)

st.sidebar.header("Actualisation")
auto_refresh = st.sidebar.toggle("Automatique", value=True)
refresh_seconds = st.sidebar.select_slider("Toutes les", options=[30, 60, 120, 300], value=60,
                                           format_func=lambda s: f"{s} s", disabled=not auto_refresh)
if st.sidebar.button("Actualiser maintenant"):
    st.rerun()


def selected_filters() -> dict:
    filters = {
        "min_range_km": min_range or None,
        "available": vm.AVAILABILITY_CHOICES[availability],
        "vehicle_type": None if vehicle_type == "Tous" else vehicle_type,
    }
    if only_critical:
        filters["battery_level"] = "critique"
    else:
        low, high = battery_range
        filters["min_battery"] = low if low > 0 else None
        filters["max_battery"] = high if high < 100 else None
    return filters


# --- contenu principal (rechargé automatiquement) ------------------------------

@st.fragment(run_every=refresh_seconds if auto_refresh else None)
def dashboard():
    try:
        kpis = api.kpis()
        vehicles = vm.vehicles_frame(api.vehicles(**selected_filters()))
        battery_dist = api.battery_distribution()
        range_dist = api.range_distribution()
        status = api.status()
        history = vm.history_frame(api.history(HISTORY_PERIODS[period]))
    except ApiError as exc:
        st.error(f"Impossible de joindre l'API : {exc}")
        st.stop()

    st.title("Flotte Dott – Paris")
    st.caption(
        f"Dernière collecte : **{vm.format_datetime(kpis['last_ingestion'])}** "
        f"({vm.freshness(kpis['last_ingestion'])}) · "
        "Disponibilité estimée : véhicule ni désactivé ni réservé."
    )

    # 8 indicateurs (flotte entière)
    row1 = st.columns(4)
    row1[0].metric("Véhicules", f"{kpis['total']:,}".replace(",", " "))
    row1[1].metric("Disponibles", f"{kpis['available']:,}".replace(",", " "))
    row1[2].metric("Critiques (< 20 %)", f"{kpis['critical']:,}".replace(",", " "))
    row1[3].metric("Batterie moyenne", vm.fmt(kpis["avg_battery"], "%"))
    row2 = st.columns(4)
    row2[0].metric("Autonomie moyenne", vm.fmt(kpis["avg_range_km"], "km"))
    row2[1].metric("Désactivés", kpis["disabled"])
    row2[2].metric("Réservés", kpis["reserved"])
    row2[3].metric("Dernière collecte", vm.freshness(kpis["last_ingestion"]))

    # Carte + fiche détail
    st.subheader(f"Carte · {len(vehicles)} véhicules affichés")
    map_col, detail_col = st.columns([3, 1])
    layer = pdk.Layer(
        "ScatterplotLayer", data=vm.map_records(vehicles), id="vehicles",
        get_position="[lon, lat]", get_fill_color="color",
        get_radius=18, radius_min_pixels=2, radius_max_pixels=8, pickable=True,
    )
    deck = pdk.Deck(
        layers=[layer],
        initial_view_state=pdk.ViewState(**PARIS, zoom=11.5),
        tooltip={"text": "{vehicle_type}\nBatterie : {battery_label}\nAutonomie : {range_label}"},
    )
    with map_col:
        event = st.pydeck_chart(deck, on_select="rerun", selection_mode="single-object", key="map")
    with detail_col:
        selected = (event.selection.objects.get("vehicles") or [None])[0] if event else None
        if selected:
            st.markdown("**Véhicule sélectionné**")
            st.markdown(
                f"- Identifiant : `{selected['vehicle_id'][:8]}…`\n"
                f"- Type : {selected['vehicle_type']}\n"
                f"- Batterie : {selected['battery_label']} ({selected['battery_level']})\n"
                f"- Autonomie : {selected['range_label']}\n"
                f"- Statut : {selected['status']}\n"
                f"- Position : {selected['lat']:.5f}, {selected['lon']:.5f}"
            )
        else:
            st.info("Cliquez sur un véhicule pour afficher sa fiche.")
        st.markdown("**Légende**")
        for level, color in vm.LEVEL_HEX.items():
            st.markdown(f"<span style='color:{color}'>●</span> {level}", unsafe_allow_html=True)

    # Graphiques
    st.subheader("Répartitions (flotte entière)")
    c1, c2, c3 = st.columns(3)
    c1.plotly_chart(px.bar(battery_dist, x="label", y="count", title="Niveaux de batterie",
                           labels={"label": "", "count": "véhicules"}))
    c2.plotly_chart(px.bar(range_dist, x="label", y="count", title="Autonomies",
                           labels={"label": "", "count": "véhicules"}))
    levels = status["by_battery_level"]
    c3.plotly_chart(px.pie(names=list(levels), values=list(levels.values()), hole=0.5,
                           title="Catégories de batterie", color=list(levels),
                           color_discrete_map=vm.LEVEL_HEX))

    c4, c5 = st.columns(2)
    statuses = status["by_status"]
    c4.plotly_chart(px.bar(x=list(statuses), y=list(statuses.values()), title="Statuts",
                           labels={"x": "", "y": "véhicules"}))
    c5.plotly_chart(px.bar(vm.count_by_type(vehicles), x="type", y="véhicules",
                           title="Types (selon les filtres)"))

    st.subheader(f"Évolution · {period}")
    if history.empty:
        st.info("Pas encore d'historique sur cette période : lancez l'ETL plusieurs fois.")
    else:
        h1, h2 = st.columns(2)
        h1.plotly_chart(px.line(history, x="ingested_at", y="avg_battery", markers=True,
                                title="Batterie moyenne (%)", labels={"ingested_at": ""}),
                        width="stretch")
        h2.plotly_chart(px.line(history, x="ingested_at", y="critical", markers=True,
                                title="Véhicules critiques", labels={"ingested_at": ""}),
                        width="stretch")
        weather = go.Figure()
        weather.add_bar(x=history["ingested_at"], y=history["precipitation_mm"],
                        name="Précipitations (mm)", yaxis="y2", opacity=0.4)
        weather.add_scatter(x=history["ingested_at"], y=history["critical"],
                            name="Véhicules critiques", mode="lines+markers")
        weather.update_layout(title="Météo et batteries critiques",
                              yaxis2={"overlaying": "y", "side": "right", "showgrid": False})
        st.plotly_chart(weather)

    # Cas d'usage : liste des véhicules à recharger
    critical = vehicles[vehicles["battery_level"] == "critique"]
    with st.expander(f"Véhicules à recharger dans la sélection ({len(critical)})"):
        table = critical[["vehicle_id", "vehicle_type", "battery_pct", "range_km", "lat", "lon"]]
        st.dataframe(table, hide_index=True)
        st.download_button("Télécharger (CSV)", table.to_csv(index=False),
                           file_name="vehicules_critiques.csv", mime="text/csv")


dashboard()

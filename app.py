import streamlit as st
import streamlit.components.v1 as components
import folium
from streamlit_folium import st_folium
from streamlit_js_eval import get_geolocation
import requests
import polyline
import math
import sqlite3
import pandas as pd
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

st.set_page_config(page_title="Smart Traffic & Traveler Pro", page_icon="🚗", layout="wide")

# ---------------- 1. FREE LOCAL DATABASE (COMMUNITY ALERTS) ----------------
DB_NAME = "traffic_alerts.db"

def init_db():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            alert_type TEXT,
            note TEXT,
            lat REAL,
            lon REAL
        )
    """)
    conn.commit()
    conn.close()

def add_alert(alert_type, note, lat, lon):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    c.execute(
        "INSERT INTO alerts (timestamp, alert_type, note, lat, lon) VALUES (?, ?, ?, ?, ?)",
        (now, alert_type, note, lat, lon),
    )
    conn.commit()
    conn.close()

def get_recent_alerts(limit=30):
    conn = sqlite3.connect(DB_NAME)
    df = pd.read_sql_query(
        f"SELECT timestamp, alert_type, note, lat, lon FROM alerts ORDER BY id DESC LIMIT {limit}",
        conn,
    )
    conn.close()
    return df

init_db()

# ---------------- 2. HELPERS & CACHED APIS ----------------
if "prev_coords" not in st.session_state:
    st.session_state.prev_coords = None
if "heading_deg" not in st.session_state:
    st.session_state.heading_deg = 0.0

def haversine_km(lat1, lon1, lat2, lon2):
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2) ** 2
    )
    return 2 * R * math.asin(math.sqrt(a))

def calculate_bearing(lat1, lon1, lat2, lon2):
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    x = math.sin(dlon) * math.cos(phi2)
    y = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlon)
    return (math.degrees(math.atan2(x, y)) + 360) % 360

def deg_to_compass(deg):
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return dirs[int((deg + 22.5) // 45) % 8]

def speak_text(text, lang_code="en-IN"):
    safe = text.replace('"', "'").replace("\n", " ")
    components.html(
        f"""
        <script>
        if ('speechSynthesis' in window) {{
            window.speechSynthesis.cancel();
            var msg = new SpeechSynthesisUtterance("{safe}");
            msg.lang = "{lang_code}";
            msg.rate = 0.95;
            window.speechSynthesis.speak(msg);
        }}
        </script>
        """,
        height=0,
    )

@st.cache_data(ttl=600, show_spinner=False)
def geocode_place(place_name):
    url = "https://nominatim.openstreetmap.org/search"
    headers = {"User-Agent": "SmartTrafficNavigatorPro/1.0"}
    params = {
        "q": f"{place_name}, Andhra Pradesh, India",
        "format": "json",
        "limit": 1,
        "countrycodes": "in",
    }
    try:
        res = requests.get(url, params=params, headers=headers, timeout=6).json()
        if not res:
            params["q"] = f"{place_name}, India"
            res = requests.get(url, params=params, headers=headers, timeout=6).json()
        if res:
            return float(res[0]["lat"]), float(res[0]["lon"]), res[0]["display_name"]
    except Exception:
        pass
    return None

AMENITY_TAGS = {
    "Petrol Bunk (Fuel)": ("amenity", "fuel", "orange"),
    "Hospital / Clinic": ("amenity", "hospital", "red"),
    "Restaurant / Hotel": ("amenity", "restaurant", "green"),
    "Tiffin Center / Fast Food": ("amenity", "fast_food", "pink"),
    "Cafe / Tea Stall": ("amenity", "cafe", "cadetblue"),
    "Bakery Center": ("shop", "bakery", "yellow"),
    "ATM": ("amenity", "atm", "purple"),
    "Car / Bike Repair": ("shop", "car_repair", "blue"),
}

def _fetch_one_category(lat, lon, label, radius_m, per_category):
    key, val, _ = AMENITY_TAGS[label]
    query = (
        f"[out:json][timeout:8];"
        f'(nwr["{key}"="{val}"](around:{radius_m},{lat},{lon}););'
        f"out center 15;"
    )
    headers = {"User-Agent": "SmartTrafficNavigatorPro/1.0"}
    try:
        r = requests.post(
            "https://overpass-api.de/api/interpreter",
            data={"data": query},
            headers=headers,
            timeout=9,
        )
        elements = r.json().get("elements", [])
        cat_results = []
        for el in elements:
            elat = el.get("lat") or el.get("center", {}).get("lat")
            elon = el.get("lon") or el.get("center", {}).get("lon")
            if not elat or not elon:
                continue
            tags = el.get("tags", {})
            name = tags.get("name", f"Unnamed {label.split(' ')[0]}")
            dist = haversine_km(lat, lon, elat, elon)
            cat_results.append({
                "name": name,
                "type": label,
                "lat": elat,
                "lon": elon,
                "dist_km": dist,
            })
        cat_results.sort(key=lambda x: x["dist_km"])
        return cat_results[:per_category]
    except Exception:
        return []

@st.cache_data(ttl=300, show_spinner=False)
def fetch_nearby_places_fast(lat_round, lon_round, selected_tuple, radius_m=8000, per_category=6):
    if not selected_tuple:
        return []
    all_results = []
    with ThreadPoolExecutor(max_workers=len(selected_tuple)) as executor:
        futures = [
            executor.submit(_fetch_one_category, lat_round, lon_round, label, radius_m, per_category)
            for label in selected_tuple
        ]
        for f in as_completed(futures):
            all_results.extend(f.result())
    all_results.sort(key=lambda x: x["dist_km"])
    return all_results

# ---------------- 3. SIDEBAR: TRIP COST & SETTINGS ----------------
with st.sidebar:
    st.header("Trip Settings / సెట్టింగ్స్ / सेटिंग्स")
    lang = st.radio(
        "Language / భాష / भाषा",
        ["English", "English + Telugu", "English + Hindi"],
        index=1,
    )
    voice_on = st.checkbox("Voice Alerts (Audio Guidance)", value=True)
    st.divider()
    st.subheader("Fuel & Cost Estimator")
    vehicle = st.selectbox("Vehicle Type", ["Car (Petrol)", "Car (Diesel)", "Bike / Scooter", "Auto / Cab"])
    default_mileage = {"Car (Petrol)": 16.0, "Car (Diesel)": 20.0, "Bike / Scooter": 45.0, "Auto / Cab": 22.0}[vehicle]
    default_fuel = {"Car (Petrol)": 109.0, "Car (Diesel)": 97.0, "Bike / Scooter": 109.0, "Auto / Cab": 97.0}[vehicle]
    mileage = st.number_input("Mileage (km/L)", 5.0, 100.0, default_mileage)
    fuel_price = st.number_input("Fuel Price (₹/L)", 50.0, 150.0, default_fuel)
    st.caption("Estimates use your mileage & fuel price plus a rough highway toll estimate for long trips (>60 km).")

# ---------------- 4. MAIN HEADER ----------------
if lang == "English + Telugu":
    st.title("🚗 Smart Traffic & Traveler Pro (స్మార్ట్ ట్రాఫిక్ నావిగేటర్)")
    tab_names = ["🗺️ Route & Satellite Map (రూట్ & మ్యాప్)", "⚠️ Community Road Alerts (రోడ్డు హెచ్చరికలు)"]
    start_lbl = "Enter Starting Location (ప్రారంభ స్థలం)"
    dest_lbl = "Enter Destination (గమ్యస్థానం)"
    via_lbl = "Extra Stop / Via Location (అదనపు స్టాప్)"
    btn_lbl = "Analyze Traffic & Find Easiest Route (రూట్ విశ్లేషించండి)"
    voice_lang = "en-IN"
elif lang == "English + Hindi":
    st.title("🚗 Smart Traffic & Traveler Pro (स्मार्ट ट्रैफिक नेविगेटर)")
    tab_names = ["🗺️ Route & Satellite Map (रूट और मैप)", "⚠️ Community Road Alerts (सड़क अलर्ट)"]
    start_lbl = "Enter Starting Location (शुरुआती स्थान)"
    dest_lbl = "Enter Destination (गंतव्य)"
    via_lbl = "Extra Stop / Via Location (अतिरिक्त स्टॉप)"
    btn_lbl = "Analyze Traffic & Find Easiest Route (रूट विश्लेषण करें)"
    voice_lang = "hi-IN"
else:
    st.title("🚗 Smart Traffic & Traveler Pro")
    tab_names = ["🗺️ Route & Satellite Map", "⚠️ Community Road Alerts"]
    start_lbl = "Enter Starting Location"
    dest_lbl = "Enter Destination"
    via_lbl = "Extra Stop / Via Location (optional)"
    btn_lbl = "Analyze Traffic & Find Easiest Route"
    voice_lang = "en-IN"

st.caption("Live Satellite Rerouting • Fuel Cost Estimator • Nearby Essentials • Community Road Alerts")
tab_nav, tab_alert = st.tabs(tab_names)

# ---------------- TAB 1: NAVIGATION & TRAFFIC ----------------
with tab_nav:
    use_gps = st.checkbox("Use my live GPS location", value=True)
    start_coords = None
    start_label = "Current GPS Location"

    if use_gps:
        loc = get_geolocation()
        if loc and "coords" in loc:
            slat = loc["coords"]["latitude"]
            slon = loc["coords"]["longitude"]
            start_coords = (slat, slon)
            gps_heading = loc["coords"].get("heading")
            if gps_heading is not None and not math.isnan(gps_heading):
                st.session_state.heading_deg = float(gps_heading)
            elif st.session_state.prev_coords is not None:
                plat, plon = st.session_state.prev_coords
                if haversine_km(plat, plon, slat, slon) > 0.005:
                    st.session_state.heading_deg = calculate_bearing(plat, plon, slat, slon)
            st.session_state.prev_coords = (slat, slon)
            compass = deg_to_compass(st.session_state.heading_deg)
            st.success(f"GPS Locked: {slat:.5f}, {slon:.5f} | Direction: **{compass} ({st.session_state.heading_deg:.0f}°)**")
        else:
            st.info("Waiting for browser GPS permission... (or uncheck above to type a start location)")

    if not use_gps:
        start_text = st.text_input(start_lbl, placeholder="e.g., Rajamahendravaram")
        if start_text:
            g = geocode_place(start_text)
            if g:
                start_coords = (g[0], g[1])
                start_label = g[2]
                st.info(f"Matched Start: **{start_label}**")
            else:
                st.warning("Starting location not found. Try adding the city or district name.")

    c1, c2 = st.columns(2)
    with c1:
        dest_text = st.text_input(dest_lbl, placeholder="e.g., Visakhapatnam")
    with c2:
        via_text = st.text_input(via_lbl, placeholder="e.g., Tuni or Anakapalle")

    go_via = "No, go directly to destination"
    if via_text.strip() and dest_text.strip():
        go_via = st.radio(
            f"Do you want to go via {via_text} on the way to {dest_text}?",
            ["Yes, include this stop and give the best route", "No, go directly to destination"],
            horizontal=True,
        )

    show_nearby = st.checkbox("Also load nearby traveler essentials (slower)", value=False)
    selected_essentials = []
    radius_km = 8
    if show_nearby:
        radius_km = st.slider("Nearby Radius (km)", 2, 15, 8)
        selected_essentials = st.multiselect(
            "Select stops to show on the satellite map",
            list(AMENITY_TAGS.keys()),
            default=["Petrol Bunk (Fuel)", "Hospital / Clinic", "Restaurant / Hotel", "ATM"],
        )
        st.caption(
            "🟠 Petrol Bunk | 🔴 Hospital | 🟢 Restaurant/Hotel | "
            "🩷 Tiffin/Fast Food | 🔵 Cafe/Tea | 🟡 Bakery | 🟣 ATM | 🔷 Repair"
        )

    if st.button(btn_lbl, type="primary"):
        if not start_coords:
            st.error("Please allow GPS location or enter a valid starting location.")
        else:
            slat, slon = start_coords
            nearby = []
            if show_nearby and selected_essentials:
                with st.spinner("Searching nearby essentials..."):
                    nearby = fetch_nearby_places_fast(
                        round(slat, 3), round(slon, 3), tuple(selected_essentials), radius_m=radius_km * 1000
                    )

            m = folium.Map(location=[slat, slon], zoom_start=12, tiles=None)
            folium.TileLayer(
                tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
                attr="Esri",
                name="Satellite",
                overlay=False,
                control=True,
            ).add_to(m)
            folium.TileLayer("OpenStreetMap", name="Street Map").add_to(m)
            folium.LayerControl().add_to(m)

            # Moving direction arrow marker
            heading = st.session_state.heading_deg
            arrow_html = f"""
            <div style="transform: rotate({heading}deg); font-size: 28px; color: #00E5FF;
                        text-shadow: 0 0 6px #000000; line-height: 28px; text-align: center;">▲</div>
            """
            folium.Marker(
                [slat, slon],
                popup=f"You ({deg_to_compass(heading)} {heading:.0f}°): {start_label}",
                tooltip=f"Your Position & Direction ({deg_to_compass(heading)})",
                icon=folium.DivIcon(html=arrow_html, icon_size=(30, 30), icon_anchor=(15, 15)),
            ).add_to(m)

            # Plot recent community alerts on the map
            alerts_df = get_recent_alerts(20)
            for _, al in alerts_df.iterrows():
                folium.Marker(
                    [al["lat"], al["lon"]],
                    popup=f"ALERT: {al['alert_type']} - {al['note']} ({al['timestamp']})",
                    tooltip=f"⚠️ {al['alert_type']}",
                    icon=folium.Icon(color="darkred", icon="warning-sign", prefix="glyphicon"),
                ).add_to(m)

            # Plot nearby essentials
            for p in nearby:
                _, _, color = AMENITY_TAGS[p["type"]]
                folium.CircleMarker(
                    location=[p["lat"], p["lon"]],
                    radius=7,
                    color="white",
                    weight=2,
                    fill=True,
                    fill_color=color,
                    fill_opacity=0.95,
                    popup=f"{p['type']}: {p['name']} ({p['dist_km']:.2f} km)",
                    tooltip=f"{p['type']} - {p['name']} ({p['dist_km']:.2f} km)",
                ).add_to(m)

            # Route & Fuel/Toll Comparison
            if dest_text.strip():
                dest = geocode_place(dest_text)
                if not dest:
                    st.warning("Destination not found.")
                else:
                    elat, elon, end_label = dest
                    st.info(f"Matched Destination: **{end_label}**")
                    folium.Marker([elat, elon], popup=f"Destination: {end_label}", icon=folium.Icon(color="red")).add_to(m)

                    waypoints = f"{slon},{slat}"
                    if via_text.strip() and go_via.startswith("Yes"):
                        via = geocode_place(via_text)
                        if via:
                            vlat, vlon, via_label = via
                            st.info(f"Routing via stop: **{via_label}**")
                            waypoints += f";{vlon},{vlat}"
                            folium.Marker([vlat, vlon], popup=f"Stop: {via_label}", icon=folium.Icon(color="orange")).add_to(m)

                    waypoints += f";{elon},{elat}"
                    url = f"https://router.project-osrm.org/route/v1/driving/{waypoints}?overview=full&alternatives=true"
                    try:
                        res = requests.get(url, timeout=8).json()
                    except Exception:
                        res = {}

                    if res.get("code") == "Ok" and res.get("routes"):
                        routes = res["routes"]
                        hour = datetime.now().hour
                        peak_multiplier = 1.45 if (8 <= hour <= 11 or 17 <= hour <= 20) else 1.15

                        st.subheader("Route, Traffic & Cost Comparison")
                        best_route = None
                        route_cards = []

                        for idx, route in enumerate(routes):
                            dist_km = route["distance"] / 1000
                            base_min = route["duration"] / 60
                            traffic_factor = peak_multiplier if idx == 0 else 1.05
                            eta_min = base_min * traffic_factor
                            fuel_cost = (dist_km / mileage) * fuel_price
                            est_toll = round((dist_km / 60) * 85) if (dist_km > 60 and "Bike" not in vehicle) else 0
                            total_cost = fuel_cost + est_toll

                            status = "Heavy/Moderate Traffic" if idx == 0 and peak_multiplier > 1.2 else "Clear / Easy Way"
                            color = "red" if idx == 0 and len(routes) > 1 else "lime"

                            coords = polyline.decode(route["geometry"])
                            folium.PolyLine(
                                coords,
                                color=color,
                                weight=6 if idx == 0 else 5,
                                opacity=0.9,
                                tooltip=f"Route {idx+1}: {dist_km:.1f} km | {eta_min:.0f} min | Est ₹{total_cost:.0f}",
                            ).add_to(m)

                            label = "Primary Route" if idx == 0 else f"Alternate Route {idx}"
                            route_cards.append({
                                "Route": label,
                                "Distance (km)": round(dist_km, 1),
                                "ETA (min)": round(eta_min),
                                "Fuel Est (₹)": round(fuel_cost),
                                "Toll Est (₹)": est_toll,
                                "Total Est (₹)": round(total_cost),
                                "Traffic": status,
                            })
                            if best_route is None or eta_min < best_route[1]:
                                best_route = (label, eta_min, dist_km, total_cost)

                        st.dataframe(pd.DataFrame(route_cards), use_container_width=True)
                        msg = (
                            f"Recommended Easiest Way: {best_route[0]} — "
                            f"{best_route[2]:.1f} km, about {best_route[1]:.0f} minutes, "
                            f"estimated cost Rs. {best_route[3]:.0f}."
                        )
                        st.success(f"**{msg}**")
                        if voice_on:
                            speak_text(msg, voice_lang)

            st_folium(m, width=1000, height=500, returned_objects=[])

            if nearby:
                st.subheader("Nearest Traveler Stops & Essentials")
                st.dataframe(
                    [{"Name": p["name"], "Type": p["type"], "Distance (km)": round(p["dist_km"], 2)} for p in nearby],
                    use_container_width=True,
                )

# ---------------- TAB 2: COMMUNITY ROAD ALERTS ----------------
with tab_alert:
    st.subheader("Report a Road Hazard (Waze-Style Community Alert)")
    a_type = st.selectbox(
        "Alert Type",
        ["Heavy Traffic Jam", "Accident Ahead", "Pothole / Bad Road", "Waterlogging", "Police Check", "Road Closed"],
    )
    a_note = st.text_input("Short Note (optional)", placeholder="e.g., Slow moving near Morampudi junction")
    a_place = st.text_input("Location Name (optional — uses GPS if blank)", placeholder="e.g., Morampudi Junction")

    if st.button("Submit Road Alert", type="primary"):
        coords = None
        if a_place.strip():
            g = geocode_place(a_place)
            if g:
                coords = (g[0], g[1])
        elif st.session_state.prev_coords:
            coords = st.session_state.prev_coords

        if coords:
            add_alert(a_type, a_note or "Reported by traveler", coords[0], coords[1])
            st.success(f"Alert added: **{a_type}** — it will now show on the Satellite Map!")
        else:
            st.error("Please enable GPS in Tab 1 or enter a Location Name above.")

    st.divider()
    st.subheader("Recent Community Alerts")
    recent = get_recent_alerts(20)
    if recent.empty:
        st.info("No road alerts reported yet. Submit one above to test!")
    else:
        st.dataframe(recent, use_container_width=True)
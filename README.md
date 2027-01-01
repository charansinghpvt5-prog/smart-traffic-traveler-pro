# 🚗 Smart Traffic & Traveler Pro

A multilingual (English, Telugu & Hindi) traffic analysis, satellite rerouting, and fuel/toll cost estimator web app built with Python, Streamlit, Folium, and OpenStreetMap.

## Features
- **Live Satellite Rerouting:** Interactive Esri World Imagery satellite map with street map toggle and live GPS direction indicator.
- **Route, Traffic & Cost Comparison:** Compares primary and alternate routes with ETA, estimated fuel cost (₹), and rough highway toll estimates.
- **Via / Extra Stop Routing:** Prompts travelers if they want to route through an optional intermediate stop.
- **Multilingual UI & Voice Alerts:** Supports English, English + Telugu, and English + Hindi with browser-based speech synthesis.
- **Nearby Traveler Essentials:** Parallel search for petrol bunks, hospitals, restaurants, tiffin centers, bakeries, cafes, ATMs, and repair shops.
- **Community Road Alerts:** Waze-style hazard reporting saved locally with SQLite.

## How to Run Locally
```bash
pip install -r requirements.txt
streamlit run app.py

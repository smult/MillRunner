"""
Vei og sti mellom to punkter: adressene rutetjenestene spørres på, og tolking av svarene.

Tjenestene bygger på OpenStreetMap og er gratis og uten nøkkel, men drives på dugnad. Programmet spør derfor
bare én gang per punkt som settes i kartet. Ingenting her bruker nett, så alt kan testes for seg.
"""

from __future__ import annotations

import json

OSRM = "osrm"          # Open Source Routing Machine, slik FOSSGIS kjører den for openstreetmap.org
BROUTER = "brouter"

# navn, type, adresse. Den første prøves først; den neste brukes når den første ikke svarer eller ikke finner vei.
SERVICES = (
    ("OpenStreetMap", OSRM, "https://routing.openstreetmap.de/routed-foot/route/v1/foot/"),
    ("BRouter", BROUTER, "https://brouter.de/brouter"),
)
CREDIT = "© OpenStreetMap-bidragsytere"


def services(osrm_url: str | None = None) -> tuple:
    """Tjenestene som skal brukes. osrm_url bytter ut adressen til den første (en annen OSRM-tjener)."""
    if not osrm_url or not str(osrm_url).lower().startswith(("https://", "http://")):
        return SERVICES
    return ((SERVICES[0][0], OSRM, str(osrm_url).rstrip("/") + "/"),) + SERVICES[1:]


def url(kind: str, base: str, a: tuple, b: tuple) -> str:
    """Adressen som gir ruta til fots fra a til b, begge (lat, lon)."""
    if kind == OSRM:
        return (f"{base}{a[1]:.6f},{a[0]:.6f};{b[1]:.6f},{b[0]:.6f}"
                "?overview=full&geometries=geojson&steps=false&alternatives=false")
    if kind == BROUTER:
        return (f"{base}?lonlats={a[1]:.6f},{a[0]:.6f}%7C{b[1]:.6f},{b[0]:.6f}"
                "&profile=hiking-mountain&alternativeidx=0&format=geojson")
    raise ValueError(f"ukjent rutetjeneste: {kind}")


def parse(kind: str, body: bytes) -> list[tuple]:
    """Punktene (lat, lon) langs ruta i svaret. ValueError hvis svaret ikke inneholder ei rute."""
    try:
        data = json.loads(body)
        if kind == OSRM:
            if data.get("code") != "Ok":
                raise ValueError(str(data.get("code") or "ingen rute"))
            coords = data["routes"][0]["geometry"]["coordinates"]
        elif kind == BROUTER:
            coords = data["features"][0]["geometry"]["coordinates"]
        else:
            raise ValueError(f"ukjent rutetjeneste: {kind}")
        points = [(float(c[1]), float(c[0])) for c in coords]
    except (KeyError, IndexError, TypeError, AttributeError) as e:
        raise ValueError(f"uventet svar ({e})")
    if len(points) < 2 or not all(-90 <= lat <= 90 and -180 <= lon <= 180 for lat, lon in points):
        raise ValueError("svaret inneholder ingen rute")
    return points

"""Builds site/data/rues.geojson: the streets of Thoiry (78616) with their estimated mailboxes, and apart from them
every address with BUILDING_MIN_BOXES mailboxes or more, so that a building can go to its own round.

Sources, downloaded by scripts/download.sh into raw/:
- raw/commune.geojson: outline of the commune (geo.api.gouv.fr)
- raw/ban.csv: addresses of the commune (Base Adresse Nationale)
- raw/batiment.json: buildings with nombre_de_logements (IGN BD TOPO)
- raw/troncon_de_route.json: road sections linked to BAN streets (IGN BD TOPO)
- raw/parcelles.json: cadastral parcels (cadastre Etalab)

A building's dwellings are shared between the addresses inside it. An address with no building, or in a building
with no dwelling count, counts one mailbox. Dwellings of a building without address go to the address placed on the
whole parcel holding it (a farm, an estate), else to the nearest address.
"""

import csv
import json
import math
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
RAW = ROOT / "raw"
OUT = ROOT / "site" / "data" / "rues.geojson"
INSEE = "78616"
NEAREST_BUILDING_M = 25
NEAREST_ADDRESS_M = 80
SAME_PLACE_M = 3
BUILDING_MIN_BOXES = 5
BUILDING_MIN_BOXES_PER_ENTRANCE = 2

LAT0 = math.radians(48.87)


def xy(lon, lat):
    return lon * 111320 * math.cos(LAT0), lat * 110540


def point_in_ring(x, y, ring):
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][:2]
        xj, yj = ring[j][:2]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def point_in_multipolygon(lon, lat, coords):
    for polygon in coords:
        if point_in_ring(lon, lat, polygon[0]) and not any(point_in_ring(lon, lat, hole) for hole in polygon[1:]):
            return True
    return False


def segment_distance(p, a, b):
    (px, py), (ax, ay), (bx, by) = p, a, b
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    t = 0 if length == 0 else max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / length))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def distance_to_multipolygon(lon, lat, coords):
    p = xy(lon, lat)
    best = math.inf
    for polygon in coords:
        ring = [xy(*c[:2]) for c in polygon[0]]
        for a, b in zip(ring, ring[1:]):
            best = min(best, segment_distance(p, a, b))
    return best


def centroid(coords):
    points = [c for polygon in coords for c in polygon[0]]
    return sum(c[0] for c in points) / len(points), sum(c[1] for c in points) / len(points)


def normalized(name):
    name = unicodedata.normalize("NFD", name or "").encode("ascii", "ignore").decode().lower()
    return " ".join(name.replace("-", " ").replace("'", " ").split())


def share(total, parts):
    base, rest = divmod(total, parts)
    return [base + (1 if i < rest else 0) for i in range(parts)]


def number_key(address):
    digits = "".join(ch for ch in address["numero"] if ch.isdigit())
    return int(digits) if digits else 0, address["numero"]


def main():
    commune = json.load(open(RAW / "commune.geojson"))["features"][0]["geometry"]
    commune_coords = commune["coordinates"] if commune["type"] == "MultiPolygon" else [commune["coordinates"]]

    addresses = []
    for row in csv.DictReader(open(RAW / "ban.csv", encoding="utf-8"), delimiter=";"):
        if row["code_insee"] != INSEE:
            continue
        street_id = "_".join(row["id"].split("_")[:2])
        numero = (row["numero"] + (" " + row["rep"] if row["rep"] else "")).strip()
        addresses.append({
            "id": row["id"],
            "street": street_id,
            "street_name": row["nom_voie"],
            "numero": "" if numero == "99999" else numero,
            "lieu_dit": row["nom_ld"],
            "lon": float(row["lon"]),
            "lat": float(row["lat"]),
            "on_parcel": row["type_position"] == "parcelle",
            "old_name": row["source_nom_voie"] == "cadastre",
            "boites": 0,
        })

    # A street name taken from the old cadastre sometimes repeats a current address at the same spot.
    alias_of_street = {}
    kept = []
    for address in addresses:
        here = xy(address["lon"], address["lat"])
        twin = address["old_name"] and next(
            (a for a in addresses if a["street"] != address["street"] and not a["old_name"]
             and math.dist(xy(a["lon"], a["lat"]), here) <= SAME_PLACE_M), None)
        if twin:
            alias_of_street[address["street"]] = twin["street"]
            print(f"doublon ignoré : {address['numero']} {address['street_name']} = {twin['numero']} {twin['street_name']}")
        else:
            kept.append(address)
    addresses = kept

    buildings = []
    for feature in json.load(open(RAW / "batiment.json"))["features"]:
        coords = feature["geometry"]["coordinates"]
        lon, lat = centroid(coords)
        if not point_in_multipolygon(lon, lat, commune_coords):
            continue
        buildings.append({"coords": coords, "logements": feature["properties"]["nombre_de_logements"] or 0,
                          "addresses": []})

    for address in addresses:
        holder = next((b for b in buildings if point_in_multipolygon(address["lon"], address["lat"], b["coords"])), None)
        if holder is None:
            near = min(buildings, key=lambda b: distance_to_multipolygon(address["lon"], address["lat"], b["coords"]))
            if distance_to_multipolygon(address["lon"], address["lat"], near["coords"]) <= NEAREST_BUILDING_M:
                holder = near
        if holder is None:
            address["boites"] = 1
        else:
            holder["addresses"].append(address)
            address["holder"] = holder

    parcel_of_address = []
    for feature in json.load(open(RAW / "parcelles.json"))["features"]:
        geometry = feature["geometry"]
        coords = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
        for address in addresses:
            if address["on_parcel"] and point_in_multipolygon(address["lon"], address["lat"], coords):
                parcel_of_address.append((coords, address))

    orphan_dwellings = 0
    for building in buildings:
        if building["addresses"]:
            if building["logements"] > 0:
                ordered = sorted(building["addresses"], key=number_key)
                for address, part in zip(ordered, share(building["logements"], len(ordered))):
                    address["boites"] += part
            else:
                for address in building["addresses"]:
                    address["boites"] = max(address["boites"], 1)
        elif building["logements"] > 0:
            lon, lat = centroid(building["coords"])
            owner = next((a for coords, a in parcel_of_address if point_in_multipolygon(lon, lat, coords)), None)
            if owner is not None:
                owner["boites"] += building["logements"]
                owner.setdefault("buildings", []).append((lon, lat))
                continue
            bx, by = xy(lon, lat)
            nearest = min(addresses, key=lambda a: math.dist(xy(a["lon"], a["lat"]), (bx, by)))
            if math.dist(xy(nearest["lon"], nearest["lat"]), (bx, by)) <= NEAREST_ADDRESS_M:
                nearest["boites"] += building["logements"]
            else:
                orphan_dwellings += building["logements"]
    for address in addresses:
        address["boites"] = max(address["boites"], 1)
        # The BAN puts such an address at the middle of its parcel, often in a field: show it among its buildings.
        if address.get("buildings"):
            address["lon"] = sum(c[0] for c in address["buildings"]) / len(address["buildings"])
            address["lat"] = sum(c[1] for c in address["buildings"]) / len(address["buildings"])

    sections_by_street = defaultdict(list)
    sections_by_name = defaultdict(list)
    for feature in json.load(open(RAW / "troncon_de_route.json"))["features"]:
        p = feature["properties"]
        line = feature["geometry"]["coordinates"]
        if feature["geometry"]["type"] == "LineString":
            line = [line]
        for side in ("gauche", "droite"):
            if p[f"identifiant_voie_ban_{side}"]:
                sections_by_street[p[f"identifiant_voie_ban_{side}"]].append(line)
            for key in (f"nom_voie_ban_{side}", f"nom_collaboratif_{side}"):
                if p[key]:
                    sections_by_name[normalized(p[key])].append(line)

    # A building with several entrances is one building: its mailboxes are summed over its addresses. A row of
    # terraced houses, drawn as one building by the IGN, has about one mailbox per entrance and stays in its street.
    by_place = defaultdict(list)
    for address in addresses:
        by_place[id(address["holder"]) if "holder" in address else address["id"]].append(address)
    building_groups = [group for group in by_place.values()
                       if sum(a["boites"] for a in group) >= max(BUILDING_MIN_BOXES, BUILDING_MIN_BOXES_PER_ENTRANCE * len(group))]
    for group in building_groups:
        for address in group:
            address["in_building"] = True

    by_street = defaultdict(list)
    for address in addresses:
        by_street[address["street"]].append(address)

    features = []
    for street_id, street_addresses in by_street.items():
        name = street_addresses[0]["street_name"]
        lines = sections_by_street.get(street_id) or sections_by_name.get(normalized(name))
        for alias, target in alias_of_street.items():
            if not lines and target == street_id and alias not in by_street:
                lines = sections_by_street.get(alias)
        unique_lines = []
        for group in lines or []:
            for line in group:
                rounded = [[round(c[0], 6), round(c[1], 6)] for c in line]
                if rounded not in unique_lines:
                    unique_lines.append(rounded)
        if unique_lines:
            geometry = {"type": "MultiLineString", "coordinates": unique_lines}
        else:
            geometry = {"type": "MultiPoint",
                        "coordinates": [[round(a["lon"], 6), round(a["lat"], 6)] for a in street_addresses]}
        buildings_here = sorted((a for a in street_addresses if a.get("in_building")), key=number_key)
        houses = sorted((a for a in street_addresses if not a.get("in_building")), key=number_key)
        if not houses:
            continue
        if not unique_lines:
            geometry = {"type": "MultiPoint", "coordinates": [[round(a["lon"], 6), round(a["lat"], 6)] for a in houses]}
        features.append({
            "type": "Feature",
            "geometry": geometry,
            "properties": {
                "id": street_id,
                "type": "rue",
                "nom": name,
                "boites": sum(a["boites"] for a in houses),
                "adresses": [{"n": a["numero"], "b": a["boites"]} for a in houses],
                "immeubles": [a["numero"] for a in buildings_here],
                "centre": [round(sum(a["lon"] for a in houses) / len(houses), 6),
                           round(sum(a["lat"] for a in houses) / len(houses), 6)],
            },
        })
    for group in building_groups:
        entrances = defaultdict(list)
        for address in sorted(group, key=number_key):
            entrances[address["street_name"]].append(address["numero"])
        streets_first = sorted(entrances, key=lambda street: -len(entrances[street]))
        names = [f"{', '.join(n for n in entrances[street] if n)} {street}".strip() for street in streets_first]
        holder = group[0].get("holder")
        lon, lat = centroid(holder["coords"]) if holder else (group[0]["lon"], group[0]["lat"])
        point = [round(lon, 6), round(lat, 6)]
        first = next(a for a in sorted(group, key=number_key) if a["street_name"] == streets_first[0])
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": point},
            "properties": {
                "id": first["id"],
                "type": "immeuble",
                "nom": " · ".join(names),
                "rue": streets_first[0],
                "boites": sum(a["boites"] for a in group),
                "adresses": [{"n": first["numero"], "b": sum(a["boites"] for a in group)}],
                "entrees": names if len(group) > 1 else [],
                "centre": point,
            },
        })
    features.sort(key=lambda f: (normalized(f["properties"].get("rue", f["properties"]["nom"])),
                                 f["properties"]["type"] == "immeuble",
                                 number_key({"numero": f["properties"]["adresses"][0]["n"]})))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    json.dump({"type": "FeatureCollection", "features": features}, open(OUT, "w", encoding="utf-8"),
              ensure_ascii=False, separators=(",", ":"))
    total = sum(f["properties"]["boites"] for f in features)
    print(f"{sum(1 for f in features if f['properties']['type'] == 'immeuble')} immeubles, "
          f"{sum(1 for f in features if f['properties']['type'] == 'rue')} rues, {len(addresses)} adresses, {total} boîtes, "
          f"{sum(b['logements'] for b in buildings)} logements BD TOPO, {orphan_dwellings} logements non rattachés, "
          f"{sum(1 for f in features if f['geometry']['type'] == 'MultiPoint')} rues sans tracé")


if __name__ == "__main__":
    main()

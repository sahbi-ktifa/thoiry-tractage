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

A street listed in troncons.json is drawn only from its first to its last mailbox, and cut into that many sections
at crossings with named roads, each with about the same work: its mailboxes plus WALK_M_PER_BOX metres of walking per
mailbox.
"""

import csv
import itertools
import json
import math
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
RAW = ROOT / "raw"
OUT = ROOT / "site" / "data" / "rues.geojson"
CORRECTIONS = ROOT / "corrections.json"
SECTIONS = ROOT / "troncons.json"
INSEE = "78616"
NEAREST_BUILDING_M = 25
NEAREST_ADDRESS_M = 80
SAME_PLACE_M = 3
BUILDING_MIN_BOXES = 5
WALK_M_PER_BOX = 40
SECTION_MARGIN_M = 25
CROSSING_M = 2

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


def chained(lines, name):
    pieces = [[tuple(c) for c in line] for line in lines]
    ends = defaultdict(int)
    for piece in pieces:
        ends[piece[0]] += 1
        ends[piece[-1]] += 1
    starts = [point for point, count in ends.items() if count == 1]
    if len(starts) != 2:
        raise SystemExit(f"troncons.json : {name} n'est pas un tracé d'un seul tenant, impossible de la découper")
    chain = [starts[0]]
    while pieces:
        piece = next((p for p in pieces if chain[-1] in (p[0], p[-1])), None)
        if piece is None:
            raise SystemExit(f"troncons.json : {name} n'est pas un tracé d'un seul tenant, impossible de la découper")
        pieces.remove(piece)
        chain += (piece if piece[0] == chain[-1] else piece[::-1])[1:]
    return chain


def distance_to_chain(chain, lon, lat):
    p = xy(lon, lat)
    return min(segment_distance(p, xy(*a), xy(*b)) for a, b in zip(chain, chain[1:]))


def position_on(chain, lon, lat):
    p = xy(lon, lat)
    best, best_at, walked = math.inf, 0, 0
    for a, b in zip(chain, chain[1:]):
        (ax, ay), (bx, by) = xy(*a), xy(*b)
        length = math.hypot(bx - ax, by - ay)
        t = 0 if length == 0 else max(0, min(1, ((p[0] - ax) * (bx - ax) + (p[1] - ay) * (by - ay)) / length ** 2))
        d = math.hypot(p[0] - ax - t * (bx - ax), p[1] - ay - t * (by - ay))
        if d < best:
            best, best_at = d, walked + t * length
        walked += length
    return best_at


def cut(chain, start, end):
    part, walked = [], 0
    for a, b in zip(chain, chain[1:]):
        length = math.dist(xy(*a), xy(*b))
        for at in (start, end):
            if walked <= at <= walked + length and length > 0:
                t = (at - walked) / length
                point = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
                if not part or point != part[-1]:
                    part.append(point)
        if start < walked + length and walked + length < end:
            part.append(b)
        walked += length
    return [[round(c[0], 6), round(c[1], 6)] for c in part]


def numbers_text(addresses):
    numbers = sorted({number_key(a)[0] for a in addresses if number_key(a)[0]})
    ranges = []
    for parity in (1, 0):
        same = [n for n in numbers if n % 2 == parity]
        if same:
            ranges.append(str(same[0]) if same[0] == same[-1] else f"{same[0]} à {same[-1]}")
    return "n° " + " et ".join(ranges) if ranges else "sans numéro"


def sections(name, lines, houses, buildings, count, crossing_points):
    chain = chained(lines, name)
    placed = sorted(((position_on(chain, a["lon"], a["lat"]), a) for a in houses), key=lambda p: p[0])
    # Numbering starts where the numbers are lowest, as a distributor reads the street.
    head = [number_key(a)[0] for _, a in placed[:3]]
    tail = [number_key(a)[0] for _, a in placed[-3:]]
    if sum(head) > sum(tail):
        length = sum(math.dist(xy(*a), xy(*b)) for a, b in zip(chain, chain[1:]))
        chain = chain[::-1]
        placed = sorted(((length - at, a) for at, a in placed), key=lambda p: p[0])
    length = sum(math.dist(xy(*a), xy(*b)) for a, b in zip(chain, chain[1:]))
    building_at = [(position_on(chain, b["lon"], b["lat"]), b) for b in buildings]
    crossings = sorted({round(position_on(chain, lon, lat)) for lon, lat in crossing_points
                        if distance_to_chain(chain, lon, lat) <= CROSSING_M
                        and placed[0][0] < position_on(chain, lon, lat) < placed[-1][0]})

    def work(start, end):
        boxes = sum(a["boites"] for at, a in placed if start <= at < end)
        walked = min(end, placed[-1][0]) - max(start, placed[0][0])
        return boxes + max(0, walked) / WALK_M_PER_BOX

    # Cut only where another road meets the street, choosing the crossings that share the work best.
    best = None
    for chosen in itertools.combinations(crossings, count - 1):
        limits = [-math.inf, *chosen, math.inf]
        works = [work(a, b) for a, b in zip(limits, limits[1:])]
        if any(not any(a <= at < b for at, _ in placed) for a, b in zip(limits, limits[1:])):
            continue
        spread = max(works) - min(works)
        if best is None or spread < best[0]:
            best = (spread, chosen)
    if best is None:
        raise SystemExit(f"troncons.json : {name} n'a pas assez de carrefours pour {count} tronçons "
                         f"({len(crossings)} carrefours avec des maisons de part et d'autre)")

    limits = [max(0, placed[0][0] - SECTION_MARGIN_M), *best[1], min(length, placed[-1][0] + SECTION_MARGIN_M)]
    for number, (start, end) in enumerate(zip(limits, limits[1:]), start=1):
        first, last = number == 1, number == count
        group = sorted((a for at, a in placed if (first or at >= start) and (last or at < end)), key=number_key)
        # A building beyond either end of the street goes to the nearest section.
        inside = sorted((b for at, b in building_at if (first or at >= start) and (last or at < end)), key=number_key)
        yield number, group, cut(chain, start, end), inside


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
    road_ends = []
    for feature in json.load(open(RAW / "troncon_de_route.json"))["features"]:
        p = feature["properties"]
        line = feature["geometry"]["coordinates"]
        if feature["geometry"]["type"] == "LineString":
            line = [line]
        for side in ("gauche", "droite"):
            if p[f"identifiant_voie_ban_{side}"]:
                sections_by_street[p[f"identifiant_voie_ban_{side}"]].append(line)
            # Only a named road makes a crossing: unnamed tracks and paths do not split a round.
            if p[f"nom_voie_ban_{side}"] or p[f"nom_collaboratif_{side}"]:
                road_ends.append((p[f"identifiant_voie_ban_{side}"],
                                  normalized(p[f"nom_voie_ban_{side}"] or p[f"nom_collaboratif_{side}"]),
                                  [part[i][:2] for part in line for i in (0, -1)]))
            for key in (f"nom_voie_ban_{side}", f"nom_collaboratif_{side}"):
                if p[key]:
                    sections_by_name[normalized(p[key])].append(line)

    by_street = defaultdict(list)
    for address in addresses:
        by_street[address["street"]].append(address)

    counted_on_site = json.load(open(CORRECTIONS, encoding="utf-8"))["rues"]
    unknown = set(counted_on_site) - {a[0]["street_name"] for a in by_street.values()}
    if unknown:
        raise SystemExit(f"corrections.json : rue inconnue {sorted(unknown)}")
    section_counts = json.load(open(SECTIONS, encoding="utf-8"))["rues"]
    unknown = set(section_counts) - {a[0]["street_name"] for a in by_street.values()}
    if unknown:
        raise SystemExit(f"troncons.json : rue inconnue {sorted(unknown)}")
    both = set(section_counts) & set(counted_on_site)
    if both:
        raise SystemExit(f"{sorted(both)} : un comptage sur place vaut pour toute la rue, "
                         "la retirer de troncons.json ou de corrections.json")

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
        buildings_here = sorted((a for a in street_addresses if a["boites"] >= BUILDING_MIN_BOXES), key=number_key)
        houses = sorted((a for a in street_addresses if a["boites"] < BUILDING_MIN_BOXES), key=number_key)
        for address in buildings_here:
            point = [round(address["lon"], 6), round(address["lat"], 6)]
            features.append({
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": point},
                "properties": {
                    "id": address["id"],
                    "type": "immeuble",
                    "nom": f"{address['numero']} {name}".strip(),
                    "rue": name,
                    "boites": address["boites"],
                    "adresses": [{"n": address["numero"], "b": address["boites"]}],
                    "centre": point,
                },
            })
        if not houses:
            continue
        # A street listed once is not cut, only drawn from its first to its last mailbox.
        if name in section_counts:
            if not unique_lines:
                raise SystemExit(f"troncons.json : {name} n'a pas de tracé, impossible de la découper")
            count = section_counts[name]
            crossing_points = [point for road_id, road_name, ends in road_ends
                               if road_id != street_id and road_name != normalized(name) for point in ends]
            for number, group, line, inside in sections(name, unique_lines, houses, buildings_here, count,
                                                        crossing_points):
                whole = count == 1
                features.append({
                    "type": "Feature",
                    "geometry": {"type": "LineString", "coordinates": line},
                    "properties": {
                        "id": street_id if whole else f"{street_id}_t{number}",
                        "type": "rue",
                        "nom": name if whole else f"{name} {number}/{count} ({numbers_text(group)})",
                        "rue": name,
                        **({} if whole else {"rue_id": street_id}),
                        "boites": sum(a["boites"] for a in group),
                        "compte_terrain": False,
                        "adresses": [{"n": a["numero"], "b": a["boites"]} for a in group],
                        "immeubles": [b["numero"] for b in inside],
                        "centre": [round(sum(a["lon"] for a in group) / len(group), 6),
                                   round(sum(a["lat"] for a in group) / len(group), 6)],
                    },
                })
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
                "boites": counted_on_site.get(name, sum(a["boites"] for a in houses)),
                "compte_terrain": name in counted_on_site,
                "adresses": [{"n": a["numero"], "b": a["boites"]} for a in houses],
                "immeubles": [a["numero"] for a in buildings_here],
                "centre": [round(sum(a["lon"] for a in houses) / len(houses), 6),
                           round(sum(a["lat"] for a in houses) / len(houses), 6)],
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

#!/bin/sh
# Downloads the open data of Thoiry (78616) into raw/. Run it again to refresh the data, then build_data.py.
set -e
cd "$(dirname "$0")/.."
mkdir -p raw
cd raw
BBOX="48.853706,1.774645,48.886104,1.823085,urn:ogc:def:crs:EPSG::4326"
curl -sf "https://geo.api.gouv.fr/communes?code=78616&format=geojson&geometry=contour" -o commune.geojson
curl -sf "https://adresse.data.gouv.fr/data/ban/adresses/latest/csv/adresses-78.csv.gz" -o adresses-78.csv.gz
gunzip -c adresses-78.csv.gz | awk -F';' 'NR==1 || $7 == "78616"' > ban.csv
for layer in batiment troncon_de_route; do
  curl -sf "https://data.geopf.fr/wfs/ows?service=WFS&version=2.0.0&request=GetFeature&typeName=BDTOPO_V3:$layer&srsName=EPSG:4326&outputFormat=application/json&count=5000&bbox=$BBOX" -o "$layer.json"
done
curl -sf "https://cadastre.data.gouv.fr/bundler/cadastre-etalab/communes/78616/geojson/parcelles" | gunzip -c > parcelles.json
echo "Données téléchargées dans raw/"

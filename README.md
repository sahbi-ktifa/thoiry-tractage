# Tournées de tractage — Thoiry (78)

Planificateur de tournées : on ajoute les personnes, on leur attribue des rues sur la carte ou dans la liste, et on imprime une feuille par personne (carte de ses rues numérotées, numéros à déposer, nombre de boîtes, case « Fait »).

Le site est entièrement statique (dossier `site/`). Le plan est enregistré dans le navigateur ; « Exporter » et « Importer » permettent de le sauvegarder ou de le passer à quelqu'un d'autre.

## Mettre en ligne sur Netlify

1. Aller sur https://app.netlify.com/drop (compte gratuit).
2. Glisser-déposer le dossier `site/`.
3. Netlify donne une adresse du type `https://xxx.netlify.app`, renommable dans « Site configuration ».

Pour une mise à jour, redéposer le dossier `site/` dans l'onglet « Deploys » du site.

## Tester en local

```sh
cd site && python3 -m http.server 8765
```

puis ouvrir http://localhost:8765.

## Données

`site/data/rues.geojson` est calculé par deux scripts (Python 3, sans dépendance) :

```sh
sh scripts/download.sh          # télécharge les données ouvertes dans raw/
python3 scripts/build_data.py   # calcule les boîtes par rue
```

- **Adresses** : Base Adresse Nationale (adresse.data.gouv.fr).
- **Logements par bâtiment et tracé des rues** : IGN BD TOPO (data.geopf.fr).
- **Immeubles** : une adresse de 5 boîtes ou plus devient un point « immeuble » sur la carte, attribuable à part ; ses boîtes ne comptent plus dans sa rue.
- **Calcul** : les logements d'un bâtiment sont répartis entre les adresses qu'il contient ; une adresse sans bâtiment ou sans logement recensé compte une boîte ; les logements d'un bâtiment sans adresse vont à l'adresse la plus proche (80 m au plus).

Quand on a compté les boîtes d'une rue sur place, on note son total dans `corrections.json` ; il remplace l'estimation à la prochaine génération des données.

C'est une estimation : logements vacants, commerces ou boîtes groupées peuvent la faire varier de quelques unités par rue.

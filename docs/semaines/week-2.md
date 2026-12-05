# Semaine 2 — Tests du marché sur une journée

## Démarrage avec 50 ménages

- Mise à jour du script pour inscrire dans `EnergyMarket` les adresses des **50 comptes Anvil**.
- Déploiement vérifié sur Anvil. Chaque ménage a reçu **1 milliard de crédits simulés**. Un deuxième lancement a retrouvé le contrat déjà déployé.
- Association des identifiants du CSV, comme `SOL-001`, aux adresses Anvil dans les scripts de test. Pour convertir les prix, la simulation utilise **1 crédit pour 0,000001 dollar australien**.

[Script de démarrage](../../scripts/start.sh)

## Données générées

Le traitement des mesures Ausgrid de consommation et de production solaire a été ajouté et exécuté pour la période du 1er au 30 décembre 2012. Il a construit un quartier de 50 ménages et transformé les surplus et les manques d’électricité en offres de vente et d’achat.

- `neighbourhood_manifest.csv` liste **50 ménages**, dont 20 avec panneaux solaires et 30 sans.
- `offers.csv` contient **71 960 offres d’achat et de vente**.
- `period_map.csv` donne la date et l’heure des **1 440 périodes**. Le traitement a aussi généré huit graphiques.

[Documentation des fichiers générés](../../data/README.md)

![Surplus et demande d’électricité moyens du quartier par période de 30 minutes](figures/daily-supply-and-demand.png)

*En moyenne sur les 30 jours, le surplus à vendre est le plus élevé autour de midi, tandis que la demande reste supérieure au surplus toute la journée. La zone grise indique l’énergie potentiellement échangeable entre voisins, d’après les mesures Ausgrid.*

## Vérification de 30 minutes

Le script de 30 minutes a préparé **49 achats et 1 vente** pour la période `16`, de 8 h à 8 h 30 le 1er décembre. Cette vérification a utilisé les CSV générés et une connexion Anvil simulée. [Test de 30 minutes](../../test/test_submit_period_offers.py)

## Test d’une journée sur Anvil

Le test sur Anvil a rejoué les offres du **1er décembre 2012**. À 8 h 00, il a réglé l’échange entre le vendeur `SOL-004` et l’acheteur `NSL-001`, la paire définie dans le CSV d’essai. [Test d’une journée](../../test/test_run_market_day.py) · [Paire d’essai](../../test/fixtures/market_day_matches.csv)

| Résultat mesuré sur Anvil | Valeur |
|---|---:|
| Périodes terminées | 48 |
| Offres publiées | 2 399 (2 257 achats et 142 ventes) |
| Échanges entre voisins | 1 échange de 7 Wh |
| Gas utilisé | 244 625 372 unités |
| Frais de transaction | 0,245383 ETH de test |
| Durée du script, hors démarrage d’Anvil | **6 min 3 s** |

Le CSV contient une ligne de résultats par période de 30 minutes. [Résultats par période](../../test/results/market_day_2012-12-01_grid.csv)

### Bilan du réseau électrique

Le script calcule les échanges avec le réseau dans Python, à partir de l’énergie qui reste après le règlement sur Anvil. Le bilan sans réseau a été recalculé à partir des mêmes offres et du même échange.

| Énergie sur la journée | Réseau activé | Réseau désactivé |
|---|---:|---:|
| Achetée au réseau | 1 323,344 kWh | 0 kWh |
| Vendue au réseau | 30,195 kWh | 0 kWh |
| Demande non satisfaite | 0 kWh | 1 323,344 kWh |
| Surplus invendu | 0 kWh | 30,195 kWh |

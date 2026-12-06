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

## Test de 30 minutes sur Anvil

Pour la période `16`, de 8 h à 8 h 30 le 1er décembre, le script a publié **49 offres d’achat et 1 offre de vente** sur Anvil. Il a réglé **7 Wh** pour la paire définie dans le CSV d’essai, puis a relu les quantités restantes dans le contrat. Avec le réseau activé, le bilan calculé dans Python indique **18,952 kWh** à acheter au réseau. [Test de 30 minutes](../../test/test_submit_period_offers.py) · [Paire d’essai](../../test/fixtures/market_day_matches.csv)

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

## Comparaison des tarifs du réseau

Le test a comparé les tarifs fixes et les tarifs variables sur les **48 périodes** du 1er décembre 2012, avec les mêmes offres et quantités que dans le test sur Anvil. La première période utilise les tarifs fixes de **0,30 AUD/kWh** à l’achat et de **0,08 AUD/kWh** à la revente. Ensuite, les deux tarifs sont ajustés selon le rapport entre le prix moyen des offres des 30 minutes précédentes et le prix de référence de **0,19 AUD/kWh**. Chaque offre compte dans la moyenne selon sa quantité d’électricité.

| Sur la journée | Tarifs fixes | Tarifs variables |
|---|---:|---:|
| Dépenses pour acheter au réseau | 397,00 AUD | 611,53 AUD |
| Revenus des ventes au réseau | 2,42 AUD | 3,56 AUD |
| Coût net pour les ménages | **394,59 AUD** | **607,97 AUD** |

Avec cette règle de calcul, le coût net des achats et ventes au réseau a augmenté de **54 %** sur la journée étudiée. [Script de comparaison](../../test/test_adaptive_grid_prices.py) · [Résultats des tarifs par période](../../test/results/adaptive_grid_prices_2012-12-01.csv)

<!-- market-30-days:start -->
## Résultats partiels de la simulation sur 30 jours

Le lancement a terminé **299 périodes**. Elles couvrent les journées du **1er au 6 décembre 2012** et le **7 décembre jusqu’à 5 h 30**. Sur cette partie, Anvil a enregistré **14 943 offres** et réglé **2 704 échanges entre ménages**. Les achats et ventes au réseau ont été calculés dans Python avec les tarifs fixes.

![Échanges entre ménages le matin, l’après-midi et le soir](../../test/results/market-30-days/3f77bf83096a41b5820458c52b463e21/partial_local_by_time_of_day.png)

![Achats et ventes au réseau par jour](../../test/results/market-30-days/3f77bf83096a41b5820458c52b463e21/partial_grid_by_day.png)

[Bilan des 299 périodes](../../test/results/market-30-days/3f77bf83096a41b5820458c52b463e21/market_periods.csv)
<!-- market-30-days:end -->

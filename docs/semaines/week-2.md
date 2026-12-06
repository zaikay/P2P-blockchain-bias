# Semaine 2 — Tests du marché sur une journée

## Démarrage avec 50 ménages

- Mise à jour du script pour inscrire dans `EnergyMarket` les adresses des **50 comptes Anvil**.
- Déploiement vérifié sur Anvil. Chaque ménage a reçu **1 milliard de crédits simulés**. Un deuxième lancement a retrouvé le contrat déjà déployé.
- Association des identifiants du CSV, comme `SOL-001`, aux adresses Anvil dans les scripts de test. Pour convertir les prix, la simulation utilise **1 crédit pour 0,000001 dollar australien**.

[Script de démarrage (Bash/Docker)](../../scripts/start.sh) · [Script de démarrage (Windows)](../../scripts/start.ps1)

## Données générées et agents rationnels

Le traitement des mesures Ausgrid de consommation et de production solaire a été exécuté pour la période du 1er au 30 décembre 2012 (`30 min`, résolution native). Il a construit un quartier de 50 ménages et préparé les bilans d’énergie.

- `neighbourhood_manifest.csv` liste **50 ménages**, dont 20 avec panneaux solaires (`SOL-001..020`) et 30 sans (`NSL-001..030`).
- `offers.csv` contient **71 960 offres d’achat et de vente** de référence sur les **1 440 périodes** (`period_map.csv`), accompagnées de 8 graphiques exploratoires.
- Pour la semaine 2, la classe agent [`Household`](../../biaschain/households.py) implémente la règle rationnelle fondée uniquement sur le prix (`RationalPriceRule`) : chaque ménage évalue dynamiquement son bilan net à chaque période et participe au marché local uniquement si le prix local améliore le tarif du réseau (`feed_in_tariff = 80` crédits/Wh à la vente, `retail_price = 300` crédits/Wh à l’achat), en produisant les mêmes offres que la référence scriptée.

[Documentation des fichiers générés](../../data/README.md) · [Agents rationnels & conservation](../../biaschain/households.py) · [Module de conservation](../../biaschain/conservation.py)

![Surplus et demande d’électricité moyens du quartier par période de 30 minutes](figures/daily-supply-and-demand.png)

*En moyenne sur les 30 jours, le surplus à vendre est le plus élevé autour de midi, tandis que la demande reste supérieure au surplus toute la journée. La zone grise indique l’énergie potentiellement échangeable entre voisins, d’après les mesures Ausgrid.*

## Test d’une journée complète sur Anvil (appariement automatique et conservation)

Le test sur Anvil a rejoué les offres générées par les **50 agents rationnels `Household`** pour le **1er décembre 2012** (48 périodes de 30 minutes) avec l’appariement automatique par priorité de prix (`--auto-match`), le repli sur le réseau (`--grid`) et la vérification en ligne des lois de conservation d’énergie et de crédits (`--verify-conservation`). [Test d’une journée](../../test/test_run_market_day.py) · [Tests de conservation](../../test/test_rational_and_conservation.py)

| Résultat mesuré sur Anvil (`2012-12-01`) | Valeur |
|---|---:|
| Périodes terminées | 48 |
| Offres publiées | 2 399 (2 257 achats et 142 ventes) |
| Échanges entre voisins (`--auto-match`) | **191 échanges pour 30,202 kWh** |
| Part du surplus solaire échangée localement | **100,0 %** |
| Part de la demande du quartier couverte localement | **2,28 %** |
| Gas total utilisé sur la journée | **255 190 627 unités** |
| Frais totaux de transaction | **0,255949 ETH de test** |
| Coût en gas par kWh échangé localement | **8 449 461 gas / kWh** (**0,008475 ETH / kWh**) |

Le CSV contient une ligne de résultats par période de 30 minutes. [Résultats par période](../../test/results/market_day_2012-12-01_grid.csv) · [Métriques de démonstration](../../test/results/week2_demo_metrics.json)

![Énergie échangée localement vs énergie réseau et coût en gas sur la journée du 1er décembre 2012](figures/local-vs-grid-energy.png)

*Répartition période par période de l’énergie échangée localement (30,20 kWh) et importée du réseau (1 293,15 kWh) le 1er décembre 2012, avec le coût en gas associé aux soumissions d’offres et aux 191 règlements P2P.*

### Bilan du réseau électrique et conservation

Les contrôles automatisés de conservation vérifient à chaque période et pour chaque ménage que l’énergie vendue localement plus l’export réseau égale le surplus, que l’énergie achetée localement plus l’import réseau égale le déficit, qu’aucun échange n’a lieu pendant les périodes sans surplus solaire (périodes nocturnes), et que la somme des soldes de crédits `creditsOf` sur Anvil reste strictement constante (jeu à somme nulle) lors des règlements P2P.

| Énergie sur la journée (`2012-12-01`) | Réseau activé | Réseau désactivé |
|---|---:|---:|
| Échangée localement (P2P) | 30,202 kWh | 30,202 kWh |
| Achetée au réseau | 1 293,149 kWh | 0 kWh |
| Vendue au réseau | 0,000 kWh | 0 kWh |
| Demande non satisfaite | 0 kWh | 1 293,149 kWh |
| Surplus invendu | 0 kWh | 0,000 kWh |

## Comparaison des tarifs du réseau

Le test a comparé les tarifs fixes et les tarifs variables sur les **48 périodes** du 1er décembre 2012 à partir des résultats mesurés sur Anvil (`191` échanges locaux pour `30,202 kWh` et `1 293,149 kWh` importés du réseau). La première période utilise les tarifs fixes de **0,30 AUD/kWh** à l’achat et de **0,08 AUD/kWh** à la revente. Ensuite, les deux tarifs sont ajustés selon le rapport entre le prix moyen pondéré des offres des 30 minutes précédentes et le prix de référence de **0,19 AUD/kWh**.

| Sur la journée | Tarifs fixes | Tarifs variables |
|---|---:|---:|
| Dépenses pour acheter au réseau | 387,94 AUD | 598,18 AUD |
| Revenus des ventes au réseau | 0,00 AUD | 0,00 AUD |
| Coût net pour les ménages | **387,94 AUD** | **598,18 AUD** |

Avec cette règle de calcul et un quartier fortement déficitaire en décembre, le coût net des achats au réseau a augmenté de **54,2 %** sur la journée étudiée. [Script de comparaison](../../test/test_adaptive_grid_prices.py) · [Résultats des tarifs par période](../../test/results/adaptive_grid_prices_2012-12-01.csv)

<!-- market-30-days:start -->
## Résultats partiels de la simulation sur 30 jours

Le lancement a terminé **299 périodes**. Elles couvrent les journées du **1er au 6 décembre 2012** et le **7 décembre jusqu’à 5 h 30**. Sur cette partie, Anvil a enregistré **14 943 offres** et réglé **2 704 échanges entre ménages**. Les achats et ventes au réseau ont été calculés dans Python avec les tarifs fixes.

![Échanges entre ménages le matin, l’après-midi et le soir](../../test/results/market-30-days/3f77bf83096a41b5820458c52b463e21/partial_local_by_time_of_day.png)

![Achats et ventes au réseau par jour](../../test/results/market-30-days/3f77bf83096a41b5820458c52b463e21/partial_grid_by_day.png)

[Bilan des 299 périodes](../../test/results/market-30-days/3f77bf83096a41b5820458c52b463e21/market_periods.csv)
<!-- market-30-days:end -->

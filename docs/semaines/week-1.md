# Semaine 1 — Premier échange sur la blockchain

## Anvil et contrat d’échange

- Lancement d’Anvil avec Docker Compose et création de cinq comptes de test pour représenter les ménages.
- Création du contrat `EnergyMarket`. `submitOffer` enregistre une offre avec une quantité et un prix. `settle` règle l’échange entre une offre de vente et une offre d’achat.
- Compilation avec Forge et déploiement du contrat sur Anvil. Dans les essais de cette semaine, chaque ménage a reçu **5 000 crédits simulés** pour payer l’électricité. Les transactions ont été payées en ETH de test.
- Création du script `scripts/start.sh` pour lancer le projet et de la classe Python `Household` pour envoyer les offres et lire les soldes avec `web3.py`.

[Contrat EnergyMarket](../../contracts/EnergyMarket.sol) · [Script de démarrage](../../scripts/start.sh) · [Classe Household](../../biaschain/households.py)

## Tests effectués sur Anvil

| Test | Résultat |
|---|---|
| Première offre de vente | Le ménage A a proposé **2 000 Wh à 2 crédits par Wh**. L’offre a été inscrite dans le bloc 2 et a utilisé **116 796 unités de gas**. |
| Trois offres | A a publié une vente, puis B et C ont publié chacun un achat. Les trois transactions ont utilisé **320 946 unités de gas** au total. |
| Premier échange | B a acheté **1 000 Wh** à A pour **2 000 crédits**. Le solde d’A est passé de 5 000 à 7 000 crédits et celui de B de 5 000 à 3 000. Le règlement a été inscrit dans le bloc 5 et a utilisé **54 710 unités de gas**. |

[Résultat de la première offre](../../test/results/submit_sell_offer.csv) · [Résultat des trois offres](../../test/results/submit_sell_and_buy_offers.csv) · [Graphique des trois offres](../../test/results/submit_sell_and_buy_offers_summary.png) · [Résultat du premier échange](../../test/results/settle_trade.csv)

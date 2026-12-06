<p align="center">
  <img
    src="assets/BiasChain.gif"
    alt="Smart City — Ville connectée d'El Jadida"
    width="60%"
  />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Docker_Compose-2496ED?style=flat-square&amp;logo=docker&amp;logoColor=white" alt="Docker Compose" />
  <img src="https://img.shields.io/badge/Ethereum-3C3C3D?style=flat-square&amp;logo=ethereum&amp;logoColor=white" alt="Ethereum" />
  <img src="https://img.shields.io/badge/Foundry-Anvil_%2B_Forge-30363D?style=flat-square" alt="Foundry (Anvil et Forge)" />
  <img src="https://img.shields.io/badge/Solidity-363636?style=flat-square&amp;logo=solidity&amp;logoColor=white" alt="Solidity" />
  <img src="https://img.shields.io/badge/Python-3776AB?style=flat-square&amp;logo=python&amp;logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/web3.py-02823B?style=flat-square" alt="web3.py" />
  <br />
  <img src="https://img.shields.io/badge/YAML-CB171E?style=flat-square&amp;logo=yaml&amp;logoColor=white" alt="YAML" />
  <img src="https://img.shields.io/badge/CSV_%2F_JSON-545D68?style=flat-square" alt="CSV et JSON" />
  <img src="https://img.shields.io/badge/GitHub-181717?style=flat-square&amp;logo=github&amp;logoColor=white" alt="GitHub" />
  <img src="https://img.shields.io/badge/Zenodo-DOI-1682D4?style=flat-square" alt="Zenodo (DOI)" />
</p>


<p align="center">
  <img
    src="assets/BiasChain-title.svg"
    alt="BiasChain | Échanges pair à pair d’énergie solaire sur blockchain et biais cognitifs des ménages"
  />
</p>

## Démarrer BiasChain

### 1. Exécution conteneurisée (Docker Compose — recommandé)

Le projet est entièrement conteneurisé (`Dockerfile` + `compose.yaml`) avec un nœud **Anvil** (`anvil`), un service de déploiement **Foundry** (`deployer`) et le conteneur Python **BiasChain** (`biaschain`).

```bash
# 1. Démarrer Anvil et déployer EnergyMarket.sol sur les 50 comptes
docker compose --profile market up -d --wait anvil
docker compose --profile market run --rm deployer

# 2. Exécuter le pipeline de données Ausgrid (Semaine 1)
docker compose run --rm biaschain python run_pipeline.py --stage all --force

# 3. Lancer la suite complète des tests hors-ligne (données, agents rationnels, conservation)
docker compose run --rm biaschain

# 4. Rejouer une journée complète sur Anvil avec agents rationnels, appariement automatique et conservation
docker compose run --rm biaschain python test/test_run_market_day.py \
  --day 2012-12-01 --auto-match --grid --use-rational-agents --verify-conservation \
  --output test/results/market_day_2012-12-01_grid.csv

# 5. Générer le graphique de démonstration Semaine 2 et la comparaison des tarifs réseau
docker compose run --rm biaschain python test/test_adaptive_grid_prices.py
docker compose run --rm biaschain python biaschain/week2_report.py
```

### 2. Exécution locale (Linux / macOS / Windows)

```bash
# Installer toutes les dépendances (blockchain + pipeline données)
pip install -r requirements.txt

# Démarrer Anvil et déployer EnergyMarket.sol :
# Linux / macOS (avec Docker) :
bash scripts/start.sh
# Windows (PowerShell avec Foundry ou Docker) :
powershell -ExecutionPolicy Bypass -File scripts/start.ps1

# Pipeline données Ausgrid + tests
python run_pipeline.py --stage all
pytest -v data/tests
python -m unittest discover -s test -p "test_*.py" -v
```

## Comptes rendus hebdomadaires

- [Semaine 1 — Démarrage d’Anvil, publication des premières offres et premier échange](docs/semaines/week-1.md)
- [Semaine 2 — Données Ausgrid, agents rationnels, conservation et tests sur Anvil](docs/semaines/week-2.md)

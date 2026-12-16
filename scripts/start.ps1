# Windows PowerShell helper to start Anvil (native Windows Foundry, WSL Foundry, or Docker) and deploy EnergyMarket.sol
param(
    [switch]$UseWsl,
    [switch]$UseDocker
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$LocalDir = Join-Path $Root ".biaschain"
$ForgeDir = Join-Path $LocalDir "forge"
$SrcDir = Join-Path $ForgeDir "src"
New-Item -ItemType Directory -Force -Path $SrcDir | Out-Null
Copy-Item -Force (Join-Path $Root "contracts\EnergyMarket.sol") (Join-Path $SrcDir "EnergyMarket.sol")

$WinFoundry = Join-Path $env:USERPROFILE ".foundry\bin"
$WinAnvil = Join-Path $WinFoundry "anvil.exe"
$WinForge = Join-Path $WinFoundry "forge.exe"

if (-not $UseWsl -and -not $UseDocker -and (Test-Path $WinAnvil) -and (Test-Path $WinForge)) {
    Write-Host "Starting Anvil via native Windows Foundry..."
    Get-Process anvil -ErrorAction SilentlyContinue | Stop-Process -Force
    Start-Process -FilePath $WinAnvil -ArgumentList "--host", "127.0.0.1", "--port", "8545", "--chain-id", "31337", "--accounts", "50" -WindowStyle Hidden
    Start-Sleep -Seconds 2
    Push-Location $ForgeDir
    & $WinForge build --use 0.8.24 --root . --out out
    Pop-Location
} elseif ($UseWsl) {
    Write-Host "Starting Anvil via WSL Foundry..."
    $WslRoot = wsl wslpath -u ($Root -replace '\\', '/')
    $WslForgeDir = "$WslRoot/.biaschain/forge"
    wsl -d Ubuntu -e bash -lc "export PATH=`"`$HOME/.foundry/bin:`$PATH`"; pkill -f 'anvil.*8545' || true; nohup anvil --host 0.0.0.0 --port 8545 --chain-id 31337 --accounts 50 > /tmp/biaschain_anvil.log 2>&1 &"
    Start-Sleep -Seconds 2
    wsl -d Ubuntu -e bash -lc "export PATH=`"`$HOME/.foundry/bin:`$PATH`"; cd '$WslForgeDir' && forge build --use 0.8.24 --root . --out out"
} else {
    Write-Host "Starting Anvil via Docker Compose..."
    docker compose up -d --wait anvil
    $WslRoot = wsl wslpath -u ($Root -replace '\\', '/')
    $WslForgeDir = "$WslRoot/.biaschain/forge"
    wsl -d Ubuntu -e bash -lc "export PATH=`"`$HOME/.foundry/bin:`$PATH`"; cd '$WslForgeDir' && forge build --use 0.8.24 --root . --out out"
}

python -c @"
import json
from pathlib import Path
from web3 import Web3

w3 = Web3(Web3.HTTPProvider('http://127.0.0.1:8545'))
assert w3.is_connected() and w3.eth.chain_id == 31337, 'Anvil not reachable on 127.0.0.1:8545'
artifact = json.loads(Path('.biaschain/forge/out/EnergyMarket.sol/EnergyMarket.json').read_text())
accounts = w3.eth.accounts
assert len(accounts) == 50, f'Expected 50 accounts, got {len(accounts)}'
Contract = w3.eth.contract(abi=artifact['abi'], bytecode=artifact['bytecode']['object'])
tx_hash = Contract.constructor(accounts, 1_000_000_000, 1, 0, 190, 190).transact({'from': accounts[0]})
receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
assert receipt['status'] == 1, 'Contract deployment failed'
addr = receipt['contractAddress']
Path('.biaschain/market-address.txt').write_text(addr + '\n', encoding='utf-8')
print(f'EnergyMarket deployed at {addr}. Each of the {len(accounts)} households has 1000000000 credits.')
"@

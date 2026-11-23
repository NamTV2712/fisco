$ErrorActionPreference = 'Stop'
$ProjectRoot = $PSScriptRoot
Set-Location -LiteralPath $ProjectRoot

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw 'Install uv from https://docs.astral.sh/uv/getting-started/installation/ and run .\demo.ps1 again.'
}

$env:TIKTOKEN_CACHE_DIR = Join-Path $ProjectRoot '.local/tokenizer'
New-Item -ItemType Directory -Force -Path $env:TIKTOKEN_CACHE_DIR | Out-Null

uv sync --locked --python 3.12
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

uv run --locked python -c "from configs.settings import settings; assert settings.groq_api_key.get_secret_value(), 'Set GROQ_API_KEY in the environment or .env.'"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

uv run --locked python -c "import tiktoken; tiktoken.get_encoding('cl100k_base'); from configs.financebench import P1_EMBEDDING_REVISION; from src.retrieval.embedder import Embedder; Embedder(device='cpu', revision=P1_EMBEDDING_REVISION).embed_query('annual financial statements')"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$BundlePath = Join-Path $ProjectRoot 'data/acceptance-2026-v2'
$FreezePath = Join-Path $BundlePath 'acceptance-freeze.json'
if (-not (Test-Path -LiteralPath $FreezePath)) {
    uv run --locked python -m scripts.prepare_acceptance_2026 --bundle $BundlePath --acquire --index --freeze
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
uv run --locked python -m scripts.run_local_research --bundle $BundlePath --retrieval-policy statement --provider-run --max-provider-calls 500 --max-provider-input-tokens 20000000 --max-provider-output-tokens 2000000 --max-provider-cost-usd 20 --max-provider-evidence-tokens 4096
exit $LASTEXITCODE

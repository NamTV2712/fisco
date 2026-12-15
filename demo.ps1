param(
    [switch]$Rollback,
    [switch]$ResearchLab,
    [switch]$LiveSEC,
    [switch]$LocalOnly
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = $PSScriptRoot
Set-Location -LiteralPath $ProjectRoot

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw 'Install uv from https://docs.astral.sh/uv/getting-started/installation/ and run .\demo.ps1 again.'
}

$env:TIKTOKEN_CACHE_DIR = Join-Path $ProjectRoot '.local/tokenizer'
New-Item -ItemType Directory -Force -Path $env:TIKTOKEN_CACHE_DIR | Out-Null

if ($LocalOnly) {
    uv sync --locked --python 3.12
} else {
    uv sync --locked --python 3.12 --extra enterprise
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

uv run --locked python -c "from configs.settings import settings; assert settings.groq_api_key.get_secret_value(), 'Set GROQ_API_KEY in the environment or .env.'"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

uv run --locked python -c "import tiktoken; tiktoken.get_encoding('cl100k_base'); from configs.financebench import P1_EMBEDDING_CODE_REVISION, P1_EMBEDDING_REVISION; from src.retrieval.embedder import Embedder; Embedder(device='cpu', revision=P1_EMBEDDING_REVISION, code_revision=P1_EMBEDDING_CODE_REVISION).embed_query('annual financial statements')"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if ($ResearchLab) {
    uv run --locked python -c "from sentence_transformers import CrossEncoder; from src.retrieval.frozen_dense import CROSS_ENCODER_MODEL, CROSS_ENCODER_REVISION; CrossEncoder(CROSS_ENCODER_MODEL, revision=CROSS_ENCODER_REVISION, device='cpu').predict([('revenue', 'consolidated statements of income')])"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
$SourceBundlePath = Join-Path $ProjectRoot 'data/acceptance-2026-v2'
$ActivePointerPath = Join-Path $ProjectRoot '.local/filingscope/active.json'
$GenerationRoot = Join-Path $ProjectRoot '.local/filingscope/generations'

if ($Rollback) {
    uv run --locked python -m scripts.rollback_demo_bundle --pointer $ActivePointerPath --generations-root $GenerationRoot
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

$FreezePath = Join-Path $SourceBundlePath 'acceptance-freeze.json'
if (-not (Test-Path -LiteralPath $ActivePointerPath)) {
    if (-not (Test-Path -LiteralPath $FreezePath)) {
        uv run --locked python -m scripts.prepare_acceptance_2026 --bundle $SourceBundlePath --acquire --index --freeze
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    uv run --locked python -m scripts.prepare_demo_bundle --source $SourceBundlePath --pointer $ActivePointerPath --generations-root $GenerationRoot
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

$ServerArgs = @(
    '-m', 'scripts.run_local_research',
    '--active-pointer', $ActivePointerPath,
    '--retrieval-policy', 'statement',
    '--provider-run',
    '--max-provider-calls', '500',
    '--max-provider-input-tokens', '20000000',
    '--max-provider-output-tokens', '2000000',
    '--max-provider-cost-usd', '20',
    '--max-provider-evidence-tokens', '4096'
)

if ($ResearchLab) {
    uv run --locked python -m scripts.prepare_research_lab --pointer $ActivePointerPath --generations-root $GenerationRoot
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $ServerArgs += '--research-lab'
}

if ($LocalOnly) {
    $ServerArgs += @('--metadata-backend', 'local', '--retrieval-backend', 'local')
}

if ($LiveSEC) {
    uv run --locked python -c "from configs.settings import settings; assert '@' in settings.sec_user_agent, 'Set SEC_USER_AGENT with a real contact email in the environment or .env before launching -LiveSEC.'"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $ServerArgs += '--live-sec'
}

if ($LocalOnly) {
    uv run --locked python @ServerArgs
} else {
    uv run --locked --extra enterprise python @ServerArgs
}
exit $LASTEXITCODE

# Builds every part of the project into desktop/backend-dist/meshvoucher-backend (PyInstaller onedir):
#   1. mobile/   React PWA  -> app/mobile   (served at /m)
#   2. app/      FastAPI server + admin panel, captive portal, API docs, icons
# Run from the desktop folder:  npm run build:backend   (or npm run dist for the installer too)
$ErrorActionPreference = 'Stop'
$repo = Resolve-Path (Join-Path $PSScriptRoot '..')
$py = Join-Path $repo '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = 'python' }

# ---- 1. mobile app
$mobile = Join-Path $repo 'mobile'
if (Test-Path (Join-Path $mobile 'package.json')) {
    Write-Host '== Building mobile app (mobile/ -> app/mobile)'
    Push-Location $mobile
    try {
        if (-not (Test-Path 'node_modules')) {
            npm ci --no-audit --no-fund
            if ($LASTEXITCODE -ne 0) { throw 'npm ci (mobile) failed' }
        }
        npm run build
        if ($LASTEXITCODE -ne 0) { throw 'mobile build failed' }
    } finally {
        Pop-Location
    }
}

# ---- 2. backend
Write-Host '== Building backend (PyInstaller)'
& $py -m pip install --quiet pyinstaller
if ($LASTEXITCODE -ne 0) { throw 'pip install pyinstaller failed' }

$data = @(
    '--add-data', "$repo\app\templates;app\templates",
    '--add-data', "$repo\app\static;app\static"
)
if (Test-Path "$repo\app\mobile\index.html") {
    $data += @('--add-data', "$repo\app\mobile;app\mobile")
} else {
    Write-Warning 'app/mobile not built - the mobile app (/m) will be missing from the desktop build'
}

Push-Location $repo
try {
    & $py -m PyInstaller --noconfirm --clean --onedir --console `
        --name meshvoucher-backend `
        --icon (Join-Path $PSScriptRoot 'assets\icon.ico') `
        --distpath (Join-Path $PSScriptRoot 'backend-dist') `
        --workpath (Join-Path $PSScriptRoot 'build\pyinstaller') `
        --specpath (Join-Path $PSScriptRoot 'build') `
        --paths "$repo" `
        @data `
        --collect-submodules app `
        --collect-submodules uvicorn `
        --collect-submodules librouteros `
        --hidden-import multipart `
        --hidden-import python_multipart `
        (Join-Path $PSScriptRoot 'backend_entry.py')
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }
} finally {
    Pop-Location
}

# ---- check every part made it in
$internal = Join-Path $PSScriptRoot 'backend-dist\meshvoucher-backend\_internal\app'
foreach ($part in 'templates\admin\base.html', 'templates\portal\login.html', 'static\admin.js',
                  'static\icons\favicon.ico', 'static\vendor\swagger\swagger-ui-bundle.js', 'mobile\index.html') {
    if (-not (Test-Path (Join-Path $internal $part))) { throw "Missing from build: app\$part" }
}
Write-Host "Backend built with admin panel, portal, API docs and mobile app: $PSScriptRoot\backend-dist\meshvoucher-backend"

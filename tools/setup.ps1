[CmdletBinding()]
param([switch] $SkipChat, [switch] $Check)
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
try {
    $python = '.\.venv\Scripts\python.exe'
    function Invoke-ProjectPython {
        & $python -B @args
        if ($LASTEXITCODE) { throw "Project Python failed with exit code $LASTEXITCODE" }
    }
    if (-not $Check) {
        if (-not (Test-Path -LiteralPath $python)) {
            & py -3.12 -m venv .venv
            if ($LASTEXITCODE) { throw "Python 3.12 with Tk and venv is required." }
        }
        $bundled = Test-Path -LiteralPath 'offline-wheels'
        if ($bundled) {
            Invoke-ProjectPython -m pip install --disable-pip-version-check --no-index --find-links offline-wheels --only-binary=:all: -r requirements.txt
        } else {
            Invoke-ProjectPython -m pip install --disable-pip-version-check --only-binary=:all: -r requirements.txt
        }
        if (-not $SkipChat) {
            $name = 'llama_cpp_python-0.3.2-cp312-cp312-win_amd64.whl'
            $wheel = "offline-wheels/$name"
            if (-not $bundled) {
                New-Item -ItemType Directory -Force -Path build | Out-Null
                $wheel = "build/$name"
                & curl.exe --proto '=https' --retry 2 --max-time 150 -fsSL "https://github.com/abetlen/llama-cpp-python/releases/download/v0.3.2/$name" -o $wheel
                if ($LASTEXITCODE) { throw "Cannot download llama-cpp-python" }
            }
            $sha = [System.Security.Cryptography.SHA256]::Create()
            try {
                $bytes = [System.IO.File]::ReadAllBytes((Join-Path $PWD.Path $wheel))
                $hash = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '')
            } finally {
                $sha.Dispose()
            }
            if ($hash -ne 'E9FDFF5233C395E9BE0BEC3FF14EE98E508C0B7CD106ABEA3CDBB327CB830943') {
                throw "llama-cpp-python wheel hash mismatch"
            }
            Invoke-ProjectPython -m pip install --disable-pip-version-check --no-index --no-deps $wheel
            if (-not $bundled) { Invoke-ProjectPython tools/prepare_text.py --download }
        }
        if (-not $bundled) {
            Invoke-ProjectPython tools/prepare_hearing.py
            Invoke-ProjectPython tools/prepare_sight.py --download
        }
        if (!(Test-Path build/robot-desktop.dll) -or !(Test-Path build/robot-speech.exe)) {
            & "$PSScriptRoot\build.ps1"
        }
    }
    Invoke-ProjectPython -m pip check
    Invoke-ProjectPython tools/prepare_hearing.py --check
    Invoke-ProjectPython tools/prepare_sight.py
    if (-not $SkipChat) {
        Invoke-ProjectPython tools/prepare_text.py
        Invoke-ProjectPython -c 'import llama_cpp'
    }
    Invoke-ProjectPython -c 'import tkinter,cv2,sherpa_onnx,serial,PIL'
    Invoke-ProjectPython -m pip show sounddevice | Out-Null
    foreach ($file in 'build/robot-desktop.dll','build/robot-speech.exe') {
        if (-not (Test-Path -LiteralPath $file)) { throw "Missing $file" }
    }
} finally {
    Pop-Location
}

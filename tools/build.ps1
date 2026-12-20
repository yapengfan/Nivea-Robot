[CmdletBinding()]
param(
    [switch] $Test,
    [switch] $Firmware,
    [switch] $CoreOnly
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

function Assert-LastExit([string] $Step) {
    if ($LASTEXITCODE -ne 0) { throw "$Step failed (exit $LASTEXITCODE)" }
}

if (-not (Get-Command cl.exe -ErrorAction SilentlyContinue) -or $env:VSCMD_ARG_TGT_ARCH -ne 'x64') {
    $locator = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    if (-not (Test-Path -LiteralPath $locator)) { throw "Visual Studio Build Tools with C++ required." }
    $vs = & $locator -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (-not $vs) { throw "Install the MSVC x64 toolchain and Windows SDK." }
    & (Join-Path $vs 'Common7\Tools\Launch-VsDevShell.ps1') -Arch amd64 -HostArch amd64 -SkipAutomaticLocation
}

$flags = @('/nologo', '/std:c++14', '/O2', '/MT', '/EHsc', '/utf-8', '/permissive-', '/W4', '/WX',
           '/DUNICODE', '/D_UNICODE', '/I..\include')
$objects = @('interaction.obj', 'behavior.obj', 'gestures.obj', 'runtime.obj', 'console.obj', 'face.obj')
$build = Join-Path $root 'build'
New-Item -ItemType Directory -Path $build -Force | Out-Null
Push-Location -LiteralPath $build
try {
    & cl.exe @flags /c ..\src\interaction.cpp ..\src\behavior.cpp ..\src\gestures.cpp ..\src\runtime.cpp ..\src\console.cpp ..\src\face.cpp
    Assert-LastExit 'Core'
    & cl.exe @flags @objects ..\tools\simulator.cpp /Fe:robot-simulator.exe
    Assert-LastExit 'Simulator'
    if (-not $CoreOnly) {
        & cl.exe @flags @objects ..\tools\preview.cpp /Fe:robot-preview.exe /link /SUBSYSTEM:WINDOWS
        Assert-LastExit 'Preview'
        & cl.exe @flags @objects ..\tools\desktop.cpp /LD /Fe:robot-desktop.dll
        Assert-LastExit 'Desktop'
        & cl.exe @flags ..\tools\speech.cpp /Fe:robot-speech.exe
        Assert-LastExit 'Speech'
    }
    if ($Test) {
        foreach ($name in 'gesture_tests', 'runtime_tests', 'face_tests', 'media_tests') {
            & cl.exe @flags @objects "..\tests\$name.cpp" "/Fe:$name.exe"
            Assert-LastExit "Compile $name"
            & ".\$name.exe"
            Assert-LastExit $name
        }
        & cl.exe @flags /DNIVEA_CORES3 /I..\tests\fakes @objects ..\src\ltr553.cpp ..\tests\ltr_tests.cpp /Fe:ltr_tests.exe
        Assert-LastExit 'Compile LTR553 tests'
        & .\ltr_tests.exe
        Assert-LastExit 'LTR553 tests'
        $suites = @('..\tests\cli_tests.py', '..\bridge\test_bridge.py', '..\bridge\test_media.py', '..\bridge\test_serial_link.py')
        if (-not $CoreOnly) { $suites += '..\tests\windows_tests.py', '..\tests\speech_options.py' }
        foreach ($suite in $suites) {
            & py -3 -B $suite -v
            Assert-LastExit $suite
        }
        & py -3 -B ..\bridge\bridge.py --demo
        Assert-LastExit 'Offline bridge'
    }
} finally {
    Pop-Location
}

if ($Firmware) {
    $pio = Get-Command pio.exe -ErrorAction SilentlyContinue
    $tool = if ($pio) { $pio.Source } else { Join-Path $HOME '.platformio\penv\Scripts\pio.exe' }
    & $tool run --project-dir $root -e m5stack-cores3 -e esp32-s3-devkitc-1 -e cores3-audio-bench -j 6
    Assert-LastExit 'ESP32-S3'
}

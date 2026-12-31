# Builds dist\Grayline (a folder) and, when Inno Setup is installed, dist\Grayline-Setup.exe. Needs Python 3.12 for Windows.
param([switch]$ToolsOnly)       # -ToolsOnly: just fetch the helper programs
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

# Helper programs, each checked against the file this was written with
$get = @(
  @("hamlib.zip", "https://github.com/Hamlib/Hamlib/releases/download/4.7.2/hamlib-w64-4.7.2.zip", "8553bc6c5c6032e8debf99c017e98f58fed7e07e7c25d04815dc3e8bbe3304c7"),
  @("pat.zip", "https://github.com/la5nta/pat/releases/download/v1.1.0/pat_1.1.0_windows_i386.zip", "b5854b1bc6dc8341b2ee8d5648e8a5990d1bf6d3a4c729df6ba8ce4145b373e0"),
  @("poppler.zip", "https://github.com/oschwartz10612/poppler-windows/releases/download/v26.09.0-0/Release-26.09.0-0.zip", "7a6f256a0ddf7536182246a5733331bf4677cbcc34f4663774947ad34556c8d0"),
  @("ardopcf.exe", "https://github.com/pflarue/ardop/releases/download/1.0.4.1.3/ardopcf_amd64_Windows_64.exe", "a3d6eb8723d954d6520f8f5c951f5aa4ec7adf2179d2ffd024199ff1f21ffb2c"))
New-Item -ItemType Directory -Force build\get, build\tools | Out-Null
foreach ($g in $get) {
  $f = "build\get\$($g[0])"
  if (-not (Test-Path $f)) { Invoke-WebRequest $g[1] -OutFile $f }
  if ((Get-FileHash $f -Algorithm SHA256).Hash.ToLower() -ne $g[2]) { Remove-Item $f; throw "$($g[0]) isn't the expected file" }
  if ($f.EndsWith(".zip")) { Expand-Archive $f "build\get\$($g[0])-x" -Force }
}
function Folder($zip, $exe) { (Get-ChildItem "build\get\$zip-x" -Recurse -Filter $exe | Select-Object -First 1).DirectoryName }
foreach ($p in @(@("hamlib.zip", "rigctld.exe", "hamlib"), @("poppler.zip", "pdftotext.exe", "poppler"), @("pat.zip", "pat.exe", "pat"))) {
  $from = Folder $p[0] $p[1]; if (-not $from) { throw "$($p[1]) isn't in $($p[0])" }
  New-Item -ItemType Directory -Force "build\tools\$($p[2])" | Out-Null; Copy-Item "$from\*" "build\tools\$($p[2])" -Recurse -Force
}
Copy-Item build\get\ardopcf.exe build\tools\ardopcf.exe -Force
if ($ToolsOnly) { return }

python -m pip install -r requirements-windows.txt pyinstaller
if ($LASTEXITCODE) { throw "pip failed" }
python -c "from PIL import Image; Image.open('packaging/grayline.png').save('build/grayline.ico', sizes=[(s, s) for s in (16, 32, 48, 64, 128, 256)])"
python -m PyInstaller --noconfirm --clean --windowed --name Grayline --icon build\grayline.ico --paths . --add-data "ui;ui" --add-data "build\tools;tools" --add-data "LICENSE;." --collect-submodules ham891 --collect-all sounddevice --collect-all bleak --collect-all webview packaging\start.py
if ($LASTEXITCODE) { throw "PyInstaller failed" }
$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($iscc) { & $iscc packaging\windows.iss; if ($LASTEXITCODE) { throw "Inno Setup failed" } } else { "Inno Setup isn't installed, so there's only the dist\Grayline folder." }

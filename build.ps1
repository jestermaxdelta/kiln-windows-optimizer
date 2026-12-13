$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    python -m venv .venv
}
& $python -m pip install -r requirements.txt --disable-pip-version-check
if ($LASTEXITCODE) { throw 'Dependency installation failed' }
& $python -m unittest discover -s tests
if ($LASTEXITCODE) { throw 'Tests failed' }
& $python -m PyInstaller --noconfirm --clean --windowed --onedir --name Kiln --icon assets/mark.ico --add-data 'assets:assets' --collect-submodules dns.rdtypes --exclude-module PIL --exclude-module tkinter app.py
if ($LASTEXITCODE) { throw 'Build failed' }
& $python -c "import subprocess; subprocess.run([r'dist\Kiln\Kiln.exe','--self-test'], timeout=50, check=True)"
if ($LASTEXITCODE) { throw 'Packaged self-test failed' }
Copy-Item -LiteralPath notices,reports -Destination dist\Kiln -Recurse -Force
Copy-Item -LiteralPath README.md,GUIDE.md -Destination dist\Kiln
foreach ($folder in '.github', 'docs', 'assets') {
    New-Item -ItemType Directory -Path "dist\Kiln\$folder" -Force | Out-Null
}
Copy-Item -LiteralPath .github\banner.svg -Destination dist\Kiln\.github
Copy-Item -LiteralPath docs\compare.png,docs\optimizations.png -Destination dist\Kiln\docs
Copy-Item -LiteralPath assets\LUCIDE-LICENSE.txt -Destination dist\Kiln\assets
& $python -c "import shutil; shutil.make_archive('dist/Kiln-2.3.1-win-x64','zip','dist','Kiln')"
if ($LASTEXITCODE) { throw 'ZIP creation failed' }
Get-FileHash -LiteralPath 'dist\Kiln-2.3.1-win-x64.zip'

# Installa Jarvis su Windows, o lo aggiorna. In PowerShell:
#   irm https://raw.githubusercontent.com/FrancescoBettin/jarvis-assistant/master/installa.ps1 | iex
# Lanciato dalla cartella del progetto installa quella, senza scaricare nulla.
# Solo caratteri ASCII: PowerShell 5.1 legge male gli altri.

function Install-Jarvis {
    param([string]$Here)

    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'  # con la barra, PowerShell 5.1 scarica lentissimo
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

    if (-not [Environment]::Is64BitOperatingSystem -or $env:PROCESSOR_ARCHITECTURE -eq 'ARM64') {
        throw 'Serve un PC a 64 bit con processore Intel o AMD.'
    }

    # 1. Il programma
    if ($Here -and (Test-Path (Join-Path $Here 'pyproject.toml'))) {
        $folder = $Here
    } else {
        $folder = Join-Path $HOME 'Jarvis'
        if (Test-Path (Join-Path $folder '.git')) { throw "$folder e' una copia git: aggiornala con git pull." }
        if ((Test-Path $folder) -and -not (Test-Path (Join-Path $folder 'src\jarvis'))) {
            throw "La cartella $folder esiste gia' e non contiene Jarvis: spostala e riprova."
        }
        Write-Host "Scarico Jarvis in $folder..."
        $work = Join-Path ([IO.Path]::GetTempPath()) ('jarvis-' + [guid]::NewGuid())
        New-Item -ItemType Directory $work | Out-Null
        try {
            $zip = Join-Path $work 'jarvis.zip'
            Invoke-WebRequest -UseBasicParsing 'https://github.com/FrancescoBettin/jarvis-assistant/archive/refs/heads/master.zip' -OutFile $zip
            Expand-Archive $zip $work
            $new = Join-Path $work 'jarvis-assistant-master'
            New-Item -ItemType Directory -Force $folder | Out-Null
            # Il codice vecchio va via tutto; .env, data e models non sono nello zip e restano
            $old = Join-Path $folder 'src'
            if (Test-Path $old) { Remove-Item -Recurse -Force $old }
            Get-ChildItem -Force $new | Copy-Item -Destination $folder -Recurse -Force
        } finally {
            Remove-Item -Recurse -Force $work
        }
    }

    # 2. Le librerie di Microsoft che servono ai modelli vocali: su un Windows nuovo mancano
    if (-not (Test-Path "$env:SystemRoot\System32\msvcp140_1.dll")) {
        Write-Host 'Installo le librerie Visual C++ di Microsoft (Windows chiede conferma)...'
        $redist = Join-Path ([IO.Path]::GetTempPath()) 'vc_redist.x64.exe'
        Invoke-WebRequest -UseBasicParsing 'https://aka.ms/vs/17/release/vc_redist.x64.exe' -OutFile $redist
        $done = Start-Process $redist '/install /passive /norestart' -Wait -PassThru
        Remove-Item $redist
        if ($done.ExitCode -notin 0, 1638, 3010) { throw "Visual C++ non installato (codice $($done.ExitCode))." }
    }

    # 3. uv, che pensa a Python e alle librerie
    $uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
    if (-not $uv) {
        Write-Host 'Installo uv...'
        powershell -NoProfile -ExecutionPolicy ByPass -Command 'irm https://astral.sh/uv/install.ps1 | iex' | Out-Host
        $uv = Join-Path $HOME '.local\bin\uv.exe'
        if (-not (Test-Path $uv)) { throw 'uv non installato: https://docs.astral.sh/uv/getting-started/installation/' }
    }

    Push-Location $folder
    try {
        Write-Host 'Installo Python e le librerie: circa 3 GB, qualche minuto...'
        & $uv sync --locked --no-dev --inexact
        if ($LASTEXITCODE) { throw 'Installazione delle librerie non riuscita: il motivo e'' qui sopra. Se Jarvis e'' acceso, spegnilo.' }

        # 4. Le domande
        & (Join-Path $folder '.venv\Scripts\python.exe') -m jarvis --configura
    } finally {
        Pop-Location
    }
}

# Niente exit: con iex chiuderebbe la finestra insieme al messaggio
try { Install-Jarvis -Here $PSScriptRoot } catch { Write-Host "`nInstallazione interrotta. $_" -ForegroundColor Yellow }

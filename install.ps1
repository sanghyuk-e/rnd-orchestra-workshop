# RnD Orchestra workshop edition -- installer for Windows (PowerShell 5.1 or later).
#
#   powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/sanghyuk-e/rnd-orchestra-workshop/main/install.ps1 | iex"
#
# Everything goes into one folder, %USERPROFILE%\rnd-orchestra-workshop, plus a
# shortcut on the desktop and in the Start menu. It needs no administrator, no
# Node, no Python and no git, and it does not edit the user PATH. Running it
# again updates the app and leaves the studies\ folder alone.
#
# THIS FILE IS ASCII ONLY, on purpose. Windows PowerShell 5.1 reads a script
# file without a byte-order mark in the machine's ANSI code page, where the
# bytes of a Korean sentence can decode into quote characters and break the
# parse. What a student is asked and told in Korean is printed by the python
# step at the end (python -m workshop.installer). tests/test_install_scripts.py
# holds this file to ASCII.
#
# Settings, all optional (environment variables):
#   WORKSHOP_AI=codex|claude|both|none   which AI program to install, without asking
#   WORKSHOP_DRY_RUN=1                   say what would happen and change nothing
#   WORKSHOP_NO_LAUNCH=1                 do not open the app when done
#   WORKSHOP_HOME=<folder>               install somewhere else
#   WORKSHOP_REF=<branch or commit>      install that version of this repository
#   WORKSHOP_SOURCE_DIR=<checkout>       install from a folder instead of downloading

function Install-Workshop {
    $ErrorActionPreference = 'Stop'
    # The progress bar makes Invoke-WebRequest many times slower on 5.1.
    $ProgressPreference = 'SilentlyContinue'
    # 5.1 on an older Windows 10 still offers TLS 1.0 first; GitHub refuses it.
    try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }

    $AppId = 'rnd-orchestra-workshop'
    $Repo = 'sanghyuk-e/rnd-orchestra-workshop'
    $UvVersion = '0.13.13'
    $AppHome = if ($env:WORKSHOP_HOME) { $env:WORKSHOP_HOME } else { Join-Path $env:USERPROFILE $AppId }
    $Ref = if ($env:WORKSHOP_REF) { $env:WORKSHOP_REF } else { 'main' }
    $Dry = [bool]$env:WORKSHOP_DRY_RUN

    $Uv = Join-Path $AppHome 'bin\uv.exe'
    $Py = Join-Path $AppHome '.venv\Scripts\python.exe'
    $AppDir = Join-Path $AppHome 'app'
    $total = [Diagnostics.Stopwatch]::StartNew()
    $clock = [Diagnostics.Stopwatch]::StartNew()

    function Step($n, $text) { $clock.Restart(); Write-Host ''; Write-Host "[$n/5] $text" }
    function Timed($name) { Write-Host ('[time] {0} {1:N1}s' -f $name, $clock.Elapsed.TotalSeconds) }
    function Would($text) { Write-Host "  (dry run) $text" }
    function Check($what) { if ($LASTEXITCODE -ne 0) { throw "$what failed (exit code $LASTEXITCODE)" } }

    Write-Host 'Installing RnD Orchestra workshop edition.'
    Write-Host "  Folder: $AppHome"
    if ($Dry) { Write-Host '  Dry run: nothing will be changed.' }

    # uv reads these. Everything it downloads stays inside the app folder, so
    # removing the app is removing that folder.
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $AppHome 'python'
    $env:UV_CACHE_DIR = Join-Path $AppHome 'cache'
    $env:UV_PROJECT_ENVIRONMENT = Join-Path $AppHome '.venv'
    $env:UV_PYTHON_PREFERENCE = 'only-managed'
    $env:UV_NO_PROGRESS = '1'
    $env:PYTHONUTF8 = '1'
    $env:WORKSHOP_HOME = $AppHome

    # ---- 1. stop a running copy ---------------------------------------------
    Step 1 'Stopping the app if it is running.'
    if (Test-Path $Py) {
        if ($Dry) { Would "$Py -m workshop --stop" }
        else { try { & $Py -m workshop --stop | Out-Null } catch { } }
    }
    Timed 'stop'

    # ---- 2. uv ----------------------------------------------------------------
    Step 2 "Getting uv $UvVersion (it downloads Python)."
    $haveUv = $false
    if (Test-Path $Uv) {
        try { $haveUv = ((& $Uv --version) -match (' ' + [regex]::Escape($UvVersion) + ' ')) } catch { $haveUv = $false }
    }
    if ($haveUv) {
        Write-Host '  Already there.'
    } elseif ($Dry) {
        Would "download uv $UvVersion into $AppHome\bin (no PATH change)"
    } else {
        New-Item -ItemType Directory -Force -Path (Join-Path $AppHome 'bin') | Out-Null
        # UV_UNMANAGED_INSTALL: into this folder, no PATH edit, no self-updater.
        # In a child process, so nothing its script does reaches this one.
        $env:UV_UNMANAGED_INSTALL = Join-Path $AppHome 'bin'
        try {
            & powershell -NoProfile -ExecutionPolicy Bypass -Command "`$ProgressPreference='SilentlyContinue'; irm https://astral.sh/uv/$UvVersion/install.ps1 | iex" | Out-Null
        } finally {
            Remove-Item Env:\UV_UNMANAGED_INSTALL -ErrorAction SilentlyContinue
        }
        if (-not (Test-Path $Uv)) { throw 'uv could not be downloaded. Check the internet connection and run this again.' }
    }
    Timed 'uv'

    # ---- 3. this repository -----------------------------------------------------
    Step 3 'Getting the app files.'
    if ($Dry) {
        if ($env:WORKSHOP_SOURCE_DIR) { Would "copy $($env:WORKSHOP_SOURCE_DIR) to $AppDir" }
        else { Would "download https://github.com/$Repo/archive/$Ref.zip and unpack it to $AppDir" }
        Would "leave $AppHome\studies alone"
    } else {
        foreach ($name in @('', 'studies', 'logs')) {
            New-Item -ItemType Directory -Force -Path (Join-Path $AppHome $name) | Out-Null
        }
        $new = Join-Path $AppHome '.app.new'
        if (Test-Path $new) { Remove-Item -Recurse -Force $new }
        if ($env:WORKSHOP_SOURCE_DIR) {
            New-Item -ItemType Directory -Force -Path $new | Out-Null
            $skip = @('.git', '.venv', '.dev-home', '.pytest_cache', 'test-results')
            Get-ChildItem -Force -LiteralPath $env:WORKSHOP_SOURCE_DIR | Where-Object { $skip -notcontains $_.Name } |
                ForEach-Object { Copy-Item -Recurse -Force -LiteralPath $_.FullName -Destination $new }
        } else {
            $zip = Join-Path $AppHome '.app.zip'
            $unpacked = Join-Path $AppHome '.app.unpack'
            if (Test-Path $unpacked) { Remove-Item -Recurse -Force $unpacked }
            Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/$Repo/archive/$Ref.zip" -OutFile $zip
            Expand-Archive -LiteralPath $zip -DestinationPath $unpacked -Force
            $inner = Get-ChildItem -LiteralPath $unpacked -Directory | Select-Object -First 1
            if (-not $inner) { throw 'The downloaded archive was empty.' }
            Move-Item -LiteralPath $inner.FullName -Destination $new
            Remove-Item -Recurse -Force $unpacked
            Remove-Item -Force $zip
        }
        if (-not (Test-Path (Join-Path $new 'pyproject.toml'))) { throw 'The app files could not be downloaded. Check the internet connection and run this again.' }
        $old = Join-Path $AppHome '.app.old'
        if (Test-Path $old) { Remove-Item -Recurse -Force $old }
        if (Test-Path $AppDir) { Move-Item -LiteralPath $AppDir -Destination $old }
        Move-Item -LiteralPath $new -Destination $AppDir
        if (Test-Path $old) { Remove-Item -Recurse -Force $old }
    }
    Timed 'archive'

    # ---- 4. python and the libraries --------------------------------------------
    Step 4 'Getting Python and the analysis libraries. This can take a few minutes.'
    if ($Dry) {
        Would "$Uv sync --project $AppDir --frozen --no-dev  (Python 3.12 and the libraries, inside $AppHome)"
    } else {
        & $Uv sync --project $AppDir --frozen --no-dev
        Check 'uv sync'
        if (-not (Test-Path $Py)) { throw 'The Python environment was not created.' }
    }
    Timed 'sync'

    # ---- 5. the AI program, the shortcuts -----------------------------------------
    Step 5 'Setting up the AI program and the shortcuts.'
    if ($Dry) {
        Would "$Py -m workshop.installer  (choose and install the AI program, make the desktop and Start-menu shortcuts)"
    } else {
        & $Py -m workshop.installer
        Check 'the setup step'
    }
    Timed 'setup'

    Write-Host ''
    Write-Host ('[time] total {0:N1}s' -f $total.Elapsed.TotalSeconds)
    if ((-not $Dry) -and (-not $env:WORKSHOP_NO_LAUNCH)) {
        $link = Join-Path ([Environment]::GetFolderPath('Desktop')) "$AppId.lnk"
        if (Test-Path $link) {
            Write-Host 'Opening the app. The page appears in your browser.'
            Start-Process -FilePath $link
        }
    }
}

# One function, called on the last line: a download that was cut off half way
# then runs nothing instead of half an install.
try {
    Install-Workshop
} catch {
    Write-Host ''
    Write-Host "Install stopped: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'Nothing outside the app folder was changed. You can run the same command again.'
    exit 1
}

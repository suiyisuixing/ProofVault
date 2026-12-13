[CmdletBinding()]
param(
    [ValidateRange(1, 65535)]
    [int] $Port = 18765,
    [string] $Python,
    [switch] $InstallRenderer,
    [switch] $NoBrowser,
    [switch] $SmokeTest
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Invoke-Checked {
    param([string] $Executable, [string[]] $Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Failed: $Executable (exit code $LASTEXITCODE)."
    }
}

function Test-PythonVersion {
    param([string] $Executable, [string[]] $Prefix)
    $check = 'import sys; raise SystemExit(0 if (3, 11) <= sys.version_info[:2] <= (3, 13) else 1)'
    & $Executable @Prefix '-c' $check
    return $LASTEXITCODE -eq 0
}

function Find-Python {
    param([string] $Requested)
    if ($Requested) {
        $command = Get-Command $Requested -CommandType Application -ErrorAction Stop | Select-Object -First 1
        if (Test-PythonVersion $command.Source @()) {
            return @{ Executable = $command.Source; Prefix = @() }
        }
        throw 'The selected Python must be 3.11, 3.12, or 3.13.'
    }
    $launcher = Get-Command 'py.exe' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($launcher) {
        foreach ($version in @('-3.13', '-3.12', '-3.11')) {
            if (Test-PythonVersion $launcher.Source @($version)) {
                return @{ Executable = $launcher.Source; Prefix = @($version) }
            }
        }
    }
    $command = Get-Command 'python.exe' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command -and $command.Source -notmatch '\\Microsoft\\WindowsApps\\' -and (Test-PythonVersion $command.Source @())) {
        return @{ Executable = $command.Source; Prefix = @() }
    }
    throw 'Install a native Python 3.11-3.13 from https://www.python.org/downloads/windows/. Then run this script again.'
}

$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'
$venv = Join-Path $backend '.venv'
$venvPython = Join-Path $venv 'Scripts/python.exe'

$node = Get-Command 'node.exe' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
$npm = Get-Command 'npm.cmd' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $node -or -not $npm) {
    throw 'Install a native Node.js with npm from https://nodejs.org/en/download/. Node.js 20 or newer is required.'
}
$nodeVersion = & $node.Source --version
if ($LASTEXITCODE -ne 0 -or $nodeVersion -notmatch '^v([0-9]+)\.' -or [int] $Matches[1] -lt 20) {
    throw 'Install Node.js 20 or newer, then run this script again.'
}

if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
    if (Test-Path -LiteralPath $venv) {
        throw 'backend/.venv exists without a native Windows Python. Move that virtual environment aside, then run this script again.'
    }
    $selected = Find-Python $Python
    Invoke-Checked $selected.Executable ($selected.Prefix + @('-m', 'venv', $venv))
}
if (-not (Test-PythonVersion $venvPython @())) {
    throw 'The existing backend/.venv must use native Python 3.11-3.13.'
}
Invoke-Checked $venvPython @('-m', 'pip', 'install', '-r', (Join-Path $backend 'requirements.txt'))
if ($InstallRenderer) {
    Invoke-Checked $venvPython @('-m', 'pip', 'install', '-r', (Join-Path $backend 'requirements-render.txt'))
    Invoke-Checked $venvPython @('-m', 'playwright', 'install', 'chromium')
}
Push-Location -LiteralPath $frontend
try {
    $manager = @('exec', '--yes', '--package=pnpm@10.28.1', '--', 'pnpm')
    Invoke-Checked $npm.Source ($manager + @('install', '--frozen-lockfile'))
    Invoke-Checked $npm.Source ($manager + @('run', 'build'))
}
finally {
    Pop-Location
}

$listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
try {
    $listener.Start()
}
catch [System.Net.Sockets.SocketException] {
    throw "Port $Port is already in use. Stop the other service or choose -Port with a free port."
}
finally {
    $listener.Stop()
}

$launch = [guid]::NewGuid().ToString('N')
$uiTicket = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
$values = @{
    PROOFVAULT_UI_TICKET = $uiTicket
    PROOFVAULT_PORT = [string] $Port
    PROOFVAULT_WEB_DIR = Join-Path $frontend 'dist'
    PROOFVAULT_LAUNCH_ID = $launch
    PROOFVAULT_VERSION = $null
    PROOFVAULT_RELEASE_CHANNEL = 'stable'
    PYTHONUTF8 = '1'
}
$previous = @{}
$server = $null
try {
    foreach ($key in $values.Keys) {
        $previous[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
        [Environment]::SetEnvironmentVariable($key, $values[$key], 'Process')
    }
    $server = Start-Process -FilePath $venvPython -ArgumentList 'run_server.py' -WorkingDirectory $backend -NoNewWindow -PassThru
}
finally {
    foreach ($key in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($key, $previous[$key], 'Process')
    }
}

Add-Type -AssemblyName System.Net.Http
$handler = [System.Net.Http.HttpClientHandler]::new()
$handler.UseProxy = $false
$http = [System.Net.Http.HttpClient]::new($handler)
$http.Timeout = [TimeSpan]::FromSeconds(2)
$base = "http://127.0.0.1:$Port"
try {
    $deadline = [DateTime]::UtcNow.AddSeconds(20)
    $ready = $false
    while ([DateTime]::UtcNow -lt $deadline -and -not $server.HasExited) {
        try {
            $response = $http.GetAsync("$base/api/v1/health").GetAwaiter().GetResult()
            try {
                if ($response.IsSuccessStatusCode -and $response.Headers.Contains('X-ProofVault-Launch-ID') -and
                    ($response.Headers.GetValues('X-ProofVault-Launch-ID') -contains $launch)) {
                    $ready = $true
                    break
                }
            }
            finally {
                $response.Dispose()
            }
        }
        catch [System.Net.Http.HttpRequestException] {
            Start-Sleep -Milliseconds 150
            continue
        }
        catch [System.Threading.Tasks.TaskCanceledException] {
            Start-Sleep -Milliseconds 150
            continue
        }
        Start-Sleep -Milliseconds 150
    }
    if (-not $ready) {
        throw 'The ProofVault engine did not become ready. See the engine output above.'
    }
    if ($SmokeTest) {
        $health = $http.GetStringAsync("$base/api/v1/health").GetAwaiter().GetResult() | ConvertFrom-Json
        $releaseChannel = $health.PSObject.Properties['releaseChannel']
        if ($health.version -notmatch '^\d+\.\d+\.\d+$' -or ($releaseChannel -and $releaseChannel.Value -ne 'stable')) {
            throw 'Smoke test did not start the stable ProofVault version.'
        }
        $html = $http.GetStringAsync("$base/").GetAwaiter().GetResult()
        if ($html -notmatch 'id="root"') {
            throw 'Smoke test could not load the built frontend.'
        }
        $http.DefaultRequestHeaders.Add('X-ProofVault-Ticket', $uiTicket)
        $session = $http.PostAsync("$base/api/v1/session", $null).GetAwaiter().GetResult()
        try {
            $grant = $session.Content.ReadAsStringAsync().GetAwaiter().GetResult() | ConvertFrom-Json
            if (-not $session.IsSuccessStatusCode -or $grant.token -notmatch '^[0-9a-f]{64}$') {
                throw 'Failed to establish the local write session.'
            }
        }
        finally {
            $session.Dispose()
            [void]$http.DefaultRequestHeaders.Remove('X-ProofVault-Ticket')
        }
        $research = $http.GetStringAsync("$base/api/v1/research").GetAwaiter().GetResult() | ConvertFrom-Json
        if ([string]::IsNullOrWhiteSpace($research.sources.official.status) -or
            [string]::IsNullOrWhiteSpace($research.sources.crawl4ai.status) -or
            [string]::IsNullOrWhiteSpace($research.sources.publicFeeds.status) -or
            [string]::IsNullOrWhiteSpace($research.sources.wechatPublic.status) -or
            [string]::IsNullOrWhiteSpace($research.sources.wechatExporter.status)) {
            throw 'Smoke test did not receive all public and local source statuses.'
        }
        $watchlist = $http.GetStringAsync("$base/api/v1/workspace/watchlist").GetAwaiter().GetResult() | ConvertFrom-Json
        if ($null -eq $watchlist.PSObject.Properties['items']) {
            throw 'Smoke test did not receive the diligence watchlist.'
        }
        Write-Host "ProofVault v$($health.version) smoke test passed at $base (Crawl4AI $($research.sources.crawl4ai.status), local exporter $($research.sources.wechatExporter.status))."
        return
    }
    $setupUrl = "$base/?settings=api"
    Write-Host "ProofVault is ready at $setupUrl (Ctrl+C to stop)."
    if (-not $NoBrowser) {
        # The browser drops this one-use fragment before it renders the interface.
        Start-Process "${setupUrl}#pv-ticket=$uiTicket"
    }
    $server.WaitForExit()
    if ($server.ExitCode -ne 0) {
        throw "The ProofVault engine stopped with exit code $($server.ExitCode)."
    }
}
finally {
    $http.Dispose()
    if ($server -and -not $server.HasExited) {
        Stop-Process -Id $server.Id -ErrorAction SilentlyContinue
    }
    if ($server) {
        $server.Dispose()
    }
}

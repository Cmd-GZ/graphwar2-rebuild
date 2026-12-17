# Windows PowerShell 5.1 and PowerShell 7. Only verified archives enter the cache.
param(
    [string]$RepoRoot = '',
    [string]$WorkDir = '',
    [string]$Sha256 = '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964',
    [string[]]$Sources = @(
        'https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip'
        'https://mirrors.aliyun.com/python-release/windows/python-3.14.11-embed-amd64.zip'
        'https://mirrors.huaweicloud.com/python/3.14.11/python-3.14.11-embed-amd64.zip'
    ),
    [int]$IdleSeconds = 15,
    [int]$TotalSeconds = 120
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Resolve-AbsolutePath($Path) {
    if ([IO.Path]::IsPathRooted($Path)) {
        return [IO.Path]::GetFullPath($Path)
    }
    return [IO.Path]::GetFullPath((Join-Path $PWD.ProviderPath $Path))
}

function Resolve-BootstrapWorkDir($ScriptRoot, $RepoRoot = '', $WorkDir = '') {
    if ($WorkDir) {
        return Resolve-AbsolutePath $WorkDir
    }
    if ($RepoRoot) {
        $root = Resolve-AbsolutePath $RepoRoot
    } else {
        $reDir = Split-Path -Parent $ScriptRoot
        $root = if ($reDir) { Split-Path -Parent $reDir } else { '' }
        if (!$root) {
            throw "Cannot resolve repository root from $ScriptRoot. Pass -RepoRoot or -WorkDir."
        }
    }
    return Join-Path $root '.gw2-build'
}

function Receive-PythonZip($Url, $Path, $IdleSeconds, $TotalSeconds) {
    $client = [Net.Http.HttpClient]::new()
    $response = $null
    $file = $null
    try {
        $client.DefaultRequestHeaders.UserAgent.ParseAdd('gw2-rebuild-bootstrap')
        $timer = [Diagnostics.Stopwatch]::StartNew()
        $request = $client.GetAsync($Url, [Net.Http.HttpCompletionOption]::ResponseHeadersRead)
        if (!$request.Wait($IdleSeconds * 1000)) {
            throw "No response within $IdleSeconds seconds."
        }
        $response = $request.Result
        $null = $response.EnsureSuccessStatusCode()
        $stream = $response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
        $file = [IO.File]::Create($Path)
        $buffer = [byte[]]::new(65536)
        $size = $response.Content.Headers.ContentLength
        $total = if ($size) { ' / {0:N0} KiB' -f ($size / 1KB) } else { '' }
        $nextReport = 1000
        # ResponseHeadersRead ends the HTTP request timeout at the headers.
        # Bound each body read as well, even if a server sends only a trickle.
        while ($true) {
            $remaining = $TotalSeconds * 1000 - $timer.ElapsedMilliseconds
            if ($remaining -le 0) { throw "Download exceeded $TotalSeconds seconds." }
            $read = $stream.ReadAsync($buffer, 0, $buffer.Length)
            $wait = [Math]::Min([long]($IdleSeconds * 1000), $remaining)
            if (!$read.Wait([int]$wait)) {
                if ($wait -eq $remaining) { throw "Download exceeded $TotalSeconds seconds." }
                throw "No data received for $IdleSeconds seconds."
            }
            $count = $read.Result
            if (!$count) { break }
            $file.Write($buffer, 0, $count)
            if ($timer.ElapsedMilliseconds -ge $nextReport) {
                Write-Host ('  Received {0:N0} KiB{1}' -f ($file.Length / 1KB), $total)
                $nextReport = $timer.ElapsedMilliseconds + 2000
            }
        }
    } finally {
        if ($file) { $file.Dispose() }
        if ($response) { $response.Dispose() }
        $client.Dispose()
    }
}

function Get-PythonZip($Zip, $Sha256, $Sources, $IdleSeconds = 15, $TotalSeconds = 120) {
    if (Test-Path -LiteralPath $Zip -PathType Container) {
        throw "Conflicting directory exists at Python ZIP cache path: $Zip. Remove or move it manually and retry."
    }
    if (Test-Path -LiteralPath $Zip -PathType Leaf) {
        Write-Host 'Checking cached Python ZIP (SHA-256)...'
        if ((Get-FileHash -LiteralPath $Zip -Algorithm SHA256).Hash -eq $Sha256) { return }
        Write-Host 'Cached Python ZIP failed SHA-256 verification.'
    }
    if ($env:GW2_OFFLINE) {
        throw "Missing or invalid cached Python. Supply $Zip or set GW2_PYTHON."
    }

    $resolvedSources = @($Sources | ForEach-Object { $_ -split ',' } | Where-Object { $_ -ne '' })
    if ($resolvedSources.Count -eq 0) {
        throw 'No Python download sources configured.'
    }

    Add-Type -AssemblyName System.Net.Http
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $part = "$Zip.$([Guid]::NewGuid().ToString('N')).part"
    try {
        foreach ($url in $resolvedSources) {
            Write-Host "Downloading Python from $url (idle: $IdleSeconds s, limit: $TotalSeconds s)"
            try {
                Receive-PythonZip $url $part $IdleSeconds $TotalSeconds
                Write-Host 'Checking Python ZIP (SHA-256)...'
                if ((Get-FileHash -LiteralPath $part -Algorithm SHA256).Hash -ne $Sha256) {
                    throw 'Python ZIP checksum mismatch (SHA-256).'
                }
            } catch {
                Write-Warning "Download failed on $(([Uri]$url).Host): $($_.Exception.GetBaseException().Message)"
                continue
            }
            Move-Item -LiteralPath $part -Destination $Zip -Force
            return
        }
        throw "All Python downloads failed. Save the ZIP to $Zip or set GW2_PYTHON. See client\README.md."
    } finally {
        if (Test-Path -LiteralPath $part) { Remove-Item -LiteralPath $part -Force }
    }
}

function Install-LocalPython($WorkDir, $Sha256, $Sources, $IdleSeconds = 15, $TotalSeconds = 120) {
    if (Test-Path -LiteralPath $WorkDir -PathType Leaf) {
        throw "Conflicting file exists at build work directory: $WorkDir. Remove or move it manually and retry."
    }
    $installDir = Join-Path $WorkDir 'python-3.14.11'
    $pythonExe = Join-Path $installDir 'python.exe'
    if (Test-Path -LiteralPath $installDir -PathType Leaf) {
        throw "Conflicting file exists at Python install path: $installDir. Remove or move it manually and retry."
    }
    if (Test-Path -LiteralPath $installDir -PathType Container) {
        if ((Test-Path -LiteralPath $pythonExe -PathType Leaf) -and (Get-Item -LiteralPath $pythonExe).Length -gt 0) {
            Write-Host "Local Python already prepared at $pythonExe."
            return
        }
        throw "Existing Python directory is incomplete or corrupt (missing valid $pythonExe): $installDir. Inspect and remove it manually before retrying."
    }

    $downloads = Join-Path $WorkDir 'downloads'
    if (Test-Path -LiteralPath $downloads -PathType Leaf) {
        throw "Conflicting file exists at download cache directory: $downloads. Remove or move it manually and retry."
    }
    $null = [IO.Directory]::CreateDirectory($downloads)
    $name = 'python-3.14.11-embed-amd64.zip'
    $zip = Join-Path $downloads $name

    Get-PythonZip $zip $Sha256 $Sources $IdleSeconds $TotalSeconds

    Write-Host 'Python SHA-256 verified. Extracting...'
    $tmp = Join-Path $WorkDir ('python-' + [Guid]::NewGuid().ToString('N'))
    try {
        Expand-Archive -LiteralPath $zip -DestinationPath $tmp
        $stagedExe = Join-Path $tmp 'python.exe'
        if (!(Test-Path -LiteralPath $stagedExe -PathType Leaf) -or (Get-Item -LiteralPath $stagedExe).Length -le 0) {
            throw "Extracted Python archive $zip did not contain a valid python.exe."
        }
        [IO.Directory]::Move($tmp, $installDir)
    } finally {
        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }
    }
}

# Dot-sourcing exposes the downloader and installer helpers to offline regression tests.
if ($MyInvocation.InvocationName -ne '.') {
    $work = Resolve-BootstrapWorkDir $PSScriptRoot $RepoRoot $WorkDir
    Install-LocalPython $work $Sha256 $Sources $IdleSeconds $TotalSeconds
}

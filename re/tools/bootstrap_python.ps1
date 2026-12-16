# Windows PowerShell 5.1 and PowerShell 7. Only verified archives enter the cache.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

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
    if (Test-Path -LiteralPath $Zip -PathType Leaf) {
        Write-Host 'Checking cached Python ZIP (SHA-256)...'
        if ((Get-FileHash -LiteralPath $Zip -Algorithm SHA256).Hash -eq $Sha256) { return }
        Write-Host 'Cached Python ZIP failed SHA-256 verification.'
    }
    if ($env:GW2_OFFLINE) {
        throw "Missing or invalid cached Python. Supply $Zip or set GW2_PYTHON."
    }

    Add-Type -AssemblyName System.Net.Http
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $part = "$Zip.$([Guid]::NewGuid().ToString('N')).part"
    try {
        foreach ($url in $Sources) {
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

# Dot-sourcing exposes the downloader to offline regression tests.
if ($MyInvocation.InvocationName -ne '.') {
    $work = Join-Path (Split-Path -Parent $PSScriptRoot) '.gw2-build'
    $downloads = Join-Path $work 'downloads'
    $null = [IO.Directory]::CreateDirectory($downloads)
    $name = 'python-3.14.11-embed-amd64.zip'
    $zip = Join-Path $downloads $name
    $sha256 = '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964'
    $sources = @(
        "https://www.python.org/ftp/python/3.14.11/$name"
        "https://mirrors.aliyun.com/python-release/windows/$name"
        "https://mirrors.huaweicloud.com/python/3.14.11/$name"
    )
    Get-PythonZip $zip $sha256 $sources

    Write-Host 'Python SHA-256 verified. Extracting...'
    $tmp = Join-Path $work ('python-' + [Guid]::NewGuid().ToString('N'))
    try {
        Expand-Archive -LiteralPath $zip -DestinationPath $tmp
        [IO.Directory]::Move($tmp, (Join-Path $work 'python-3.14.11'))
    } finally {
        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }
    }
}

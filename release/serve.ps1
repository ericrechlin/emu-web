# Run emu-web from this folder on Windows without installing anything.
# A small local web server (Windows PowerShell 5.1 or PowerShell 7) that
# sends the two headers the emulators need, then opens the browser.
# Only this computer can connect (it listens on 127.0.0.1). GPL-2.0-or-later.
param([int]$Port = 8000, [switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath((Split-Path -Parent $MyInvocation.MyCommand.Path))
$rootPrefix = $root.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
$types = @{
  '.webmanifest' = 'application/manifest+json'
  '.html' = 'text/html; charset=utf-8'; '.js' = 'text/javascript; charset=utf-8'
  '.wasm' = 'application/wasm'; '.json' = 'application/json'; '.css' = 'text/css'
  '.png' = 'image/png'; '.bmp' = 'image/bmp'; '.ico' = 'image/x-icon'
  '.txt' = 'text/plain; charset=utf-8'; '.md' = 'text/plain; charset=utf-8'
  '.kml' = 'text/plain; charset=utf-8'; '.kmi' = 'text/plain; charset=utf-8'
}
$listener = $null
for ($p = $Port; $p -lt $Port + 50; $p++) {
  try {
    $l = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $p)
    $l.Start(); $listener = $l; break
  } catch { }
}
if (-not $listener) { Write-Host "No free port between $Port and $($Port + 49)."; exit 1 }
$url = "http://127.0.0.1:$p/"
Write-Host "emu-web is running at $url  (close this window to stop)"
if (-not $NoBrowser) { Start-Process $url }

function Send($stream, [int]$code, [string]$reason, [string]$type, [byte[]]$body, [bool]$head) {
  $h = "HTTP/1.1 $code $reason`r`nContent-Type: $type`r`nContent-Length: $($body.Length)`r`n" +
       "Cross-Origin-Opener-Policy: same-origin`r`nCross-Origin-Embedder-Policy: require-corp`r`n" +
       "Cross-Origin-Resource-Policy: same-origin`r`nCache-Control: no-cache`r`nConnection: close`r`n`r`n"
  $hb = [Text.Encoding]::ASCII.GetBytes($h)
  $stream.Write($hb, 0, $hb.Length)
  if (-not $head -and $body.Length) { $stream.Write($body, 0, $body.Length) }
}

while ($true) {
  $client = $listener.AcceptTcpClient()
  try {
    $client.ReceiveTimeout = 3000; $client.SendTimeout = 30000
    $stream = $client.GetStream()
    $reader = New-Object IO.StreamReader($stream, [Text.Encoding]::ASCII, $false, 8192, $true)
    $line = $reader.ReadLine()
    while ($true) { $hdr = $reader.ReadLine(); if ($hdr -eq $null -or $hdr -eq '') { break } }
    if (-not $line) { continue }
    $parts = $line.Split(' ')
    $method = $parts[0]
    if ($method -ne 'GET' -and $method -ne 'HEAD') {
      Send $stream 405 'Method Not Allowed' 'text/plain' ([Text.Encoding]::ASCII.GetBytes('method not allowed')) $false
      continue
    }
    $rel = [Uri]::UnescapeDataString(($parts[1] -split '[?#]')[0]).TrimStart('/')
    if ($rel -eq '' -or $rel.EndsWith('/')) { $rel += 'index.html' }
    $full = [IO.Path]::GetFullPath((Join-Path $root $rel))
    if (-not $full.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase) -or -not (Test-Path -LiteralPath $full -PathType Leaf)) {
      Send $stream 404 'Not Found' 'text/plain' ([Text.Encoding]::ASCII.GetBytes('not found')) ($method -eq 'HEAD')
      continue
    }
    $ext = [IO.Path]::GetExtension($full).ToLowerInvariant()
    $type = $types[$ext]; if (-not $type) { $type = 'application/octet-stream' }
    Send $stream 200 'OK' $type ([IO.File]::ReadAllBytes($full)) ($method -eq 'HEAD')
  } catch {
    # a dropped or idle connection: ignore and serve the next one
  } finally {
    $client.Close()
  }
}

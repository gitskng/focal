# Builds native x64 Windows Focal.exe (WinForms + Edge WebView2, modeled on liuxiaZzz/peek)
# using Windows' built-in .NET Framework 4.8 csc.exe — no Visual Studio required.
param(
  [string]$OutputDir = (Join-Path $env:LOCALAPPDATA 'Programs\Focal'),
  [switch]$NoShortcut,
  [switch]$Launch
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.IO.Compression.FileSystem

$srcDir = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $csc)) {
  throw "Could not find .NET Framework x64 compiler at $csc"
}

$sdk = '1.0.2903.40'
$expectedSha = 'EF128016DD1E51C59178C827ED5B8AA3322C57AFA8675D930F8109505542AD74'
$nuget = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$sdk/microsoft.web.webview2.$sdk.nupkg"

$stage = Join-Path ([IO.Path]::GetTempPath()) ('focal-' + [Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($stage)

try {
  [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
  $zip = Join-Path $stage 'sdk.zip'
  Write-Host "Fetching Microsoft.Web.WebView2 SDK ($sdk)..."
  Invoke-WebRequest -UseBasicParsing -Uri $nuget -OutFile $zip

  $sha = [System.Security.Cryptography.SHA256]::Create()
  $stream = [System.IO.File]::OpenRead($zip)
  try {
    $actualSha = ([BitConverter]::ToString($sha.ComputeHash($stream))).Replace('-', '').ToUpperInvariant()
  } finally {
    $stream.Dispose()
    $sha.Dispose()
  }
  if ($actualSha -ne $expectedSha) {
    throw "SHA-256 verification failed for WebView2 SDK $sdk"
  }
  [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, "$stage\sdk")

  [void](New-Item -ItemType Directory -Path $OutputDir -Force)
  $dest = (Resolve-Path -LiteralPath $OutputDir).Path

  $notices = Join-Path $dest 'Licenses\WebView2'
  [void](New-Item -ItemType Directory -Path $notices -Force)
  Copy-Item -LiteralPath "$stage\sdk\LICENSE.txt", "$stage\sdk\NOTICE.txt" -Destination $notices -Force

  foreach ($lib in 'Core', 'WinForms') {
    Copy-Item -LiteralPath "$stage\sdk\lib\net462\Microsoft.Web.WebView2.$lib.dll" -Destination $dest -Force
  }
  Copy-Item -LiteralPath "$stage\sdk\runtimes\win-x64\native\WebView2Loader.dll" -Destination $dest -Force

  $exePath = Join-Path $dest 'Focal.exe'
  $options = @(
    '/nologo', '/target:winexe', '/platform:x64', '/optimize+',
    '/reference:System.dll', '/reference:System.Core.dll',
    '/reference:System.Drawing.dll', '/reference:System.Windows.Forms.dll',
    "/reference:$dest\Microsoft.Web.WebView2.Core.dll",
    "/reference:$dest\Microsoft.Web.WebView2.WinForms.dll",
    "/resource:$dest\Microsoft.Web.WebView2.Core.dll,Microsoft.Web.WebView2.Core.dll",
    "/resource:$dest\Microsoft.Web.WebView2.WinForms.dll,Microsoft.Web.WebView2.WinForms.dll",
    "/resource:$dest\WebView2Loader.dll,WebView2Loader.dll",
    "/win32icon:$srcDir\focal.ico",
    "/win32manifest:$srcDir\Focal.manifest",
    "/out:$exePath",
    "$srcDir\Focal.cs"
  )

  Write-Host "Compiling Focal.exe..."
  & $csc @options
  if ($LASTEXITCODE -ne 0) {
    throw "Focal.exe compilation failed (exit code $LASTEXITCODE)"
  }

  if (-not $NoShortcut) {
    $startMenu = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Focal.lnk'
    $wsh = New-Object -ComObject WScript.Shell
    $lnk = $wsh.CreateShortcut($startMenu)
    $lnk.TargetPath = $exePath
    $lnk.WorkingDirectory = $dest
    $lnk.IconLocation = "$exePath,0"
    $lnk.Description = 'Focal — Lab Assistant'
    $lnk.Save()
    Write-Host "Added Start Menu shortcut -> $startMenu"
  }

  Write-Host "Installed Focal -> $exePath"
  if ($Launch) {
    Start-Process -FilePath $exePath
  }
} finally {
  Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
}

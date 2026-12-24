$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$homeDir = $PSScriptRoot
$site = Join-Path $homeDir 'site'
# Convert the approved PNG into browser and Windows icon sizes without changing its proportions.
$master = [System.Drawing.Image]::FromFile((Join-Path $homeDir 'assets\fuguang.png'))
$icons = [ordered]@{}
try {
    foreach ($size in 16,20,24,32,40,48,64,96,128,256) {
        $bitmap = [System.Drawing.Bitmap]::new($size, $size, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $canvas = [System.Drawing.Graphics]::FromImage($bitmap)
        $stream = [IO.MemoryStream]::new()
        try {
            $canvas.Clear([System.Drawing.Color]::Transparent)
            $canvas.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
            $canvas.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
            $scale = $size / [Math]::Max($master.Width,$master.Height)
            $w = [Math]::Max(1,[Math]::Round($scale*$master.Width))
            $h = [Math]::Max(1,[Math]::Round($scale*$master.Height))
            $bounds = [System.Drawing.Rectangle]::new([int](($size-$w)/2),[int](($size-$h)/2),[int]$w,[int]$h)
            $canvas.DrawImage($master,$bounds)
            $bitmap.Save($stream,[System.Drawing.Imaging.ImageFormat]::Png)
            $icons[[string]$size] = $stream.ToArray()
            if ($size -eq 128) {
                [IO.File]::WriteAllBytes((Join-Path $site 'fuguang.png'), $stream.ToArray())
            }
        } finally {
            $canvas.Dispose()
            $bitmap.Dispose()
            $stream.Dispose()
        }
    }
} finally { $master.Dispose() }

$ico = Join-Path $site 'fuguang.ico'
$writer = [IO.BinaryWriter]::new([IO.File]::Create($ico))
try {
    $writer.Write([uint16]0)
    $writer.Write([uint16]1)
    $writer.Write([uint16]$icons.Count)
    $offset = 6 + 16 * $icons.Count
    foreach ($key in $icons.Keys) {
        $sizeByte = [byte]([int]$key % 256)
        $writer.Write($sizeByte)
        $writer.Write($sizeByte)
        $writer.Write([uint16]0)
        $writer.Write([uint16]1)
        $writer.Write([uint16]32)
        $writer.Write([uint32]$icons[$key].Length)
        $writer.Write([uint32]$offset)
        $offset += $icons[$key].Length
    }
    foreach ($key in $icons.Keys) { $writer.Write([byte[]]$icons[$key]) }
} finally { $writer.Dispose() }

$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (!(Test-Path -LiteralPath $csc)) { $csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe' }
$exe = Join-Path $homeDir '浮光.exe'
& $csc /nologo /codepage:65001 /target:winexe /optimize+ /platform:anycpu "/win32icon:$ico" "/out:$exe" /reference:System.Drawing.dll /reference:System.Windows.Forms.dll /reference:System.Web.Extensions.dll (Join-Path $homeDir 'PortraitLauncher.cs')
if ($LASTEXITCODE -ne 0) { throw 'Launcher build failed' }
Write-Output "Built $exe"

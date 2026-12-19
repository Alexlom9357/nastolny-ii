param(
    [Parameter(Mandatory=$true)][string]$ImagePath
)
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}

[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics,ContentType=WindowsRuntime] | Out-Null
[Windows.Globalization.Language,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics,ContentType=WindowsRuntime] | Out-Null
[Windows.Storage.Streams.IRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null

$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImagePath)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$softBmp = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])

$items = @()
foreach ($langTag in @("ru", "en-US")) {
    $langObj = New-Object Windows.Globalization.Language($langTag)
    if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($langObj)) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($langObj)
        if ($null -ne $engine) {
            $res = Await ($engine.RecognizeAsync($softBmp)) ([Windows.Media.Ocr.OcrResult])
            foreach ($line in $res.Lines) {
                if ($line.Words.Count -gt 0) {
                    $minX = ($line.Words | ForEach-Object { $_.BoundingRect.X } | Measure-Object -Minimum).Minimum
                    $minY = ($line.Words | ForEach-Object { $_.BoundingRect.Y } | Measure-Object -Minimum).Minimum
                    $maxX = ($line.Words | ForEach-Object { $_.BoundingRect.X + $_.BoundingRect.Width } | Measure-Object -Maximum).Maximum
                    $maxY = ($line.Words | ForEach-Object { $_.BoundingRect.Y + $_.BoundingRect.Height } | Measure-Object -Maximum).Maximum
                    $items += @{
                        kind = "line"
                        lang = $langTag
                        text = $line.Text
                        x = [int](($minX + $maxX) / 2)
                        y = [int](($minY + $maxY) / 2)
                    }
                    foreach ($w in $line.Words) {
                        $r = $w.BoundingRect
                        $items += @{
                            kind = "word"
                            lang = $langTag
                            text = $w.Text
                            x = [int]($r.X + $r.Width / 2)
                            y = [int]($r.Y + $r.Height / 2)
                        }
                    }
                }
            }
        }
    }
}
$stream.Dispose()
$items | ConvertTo-Json -Compress -Depth 4

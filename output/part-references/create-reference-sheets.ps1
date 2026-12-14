Add-Type -AssemblyName System.Drawing
$groups = @(
    @('diagram-LIgXYarvVr2d11n9cxvc-6.png', 'diagram-LIgXYarvVr2d11n9cxvc-14.png', 'diagram-9SQmKI6MfyNz6zyoctoi-58.png', 'diagram-9SQmKI6MfyNz6zyoctoi-57.png'),
    @('diagram-ft8nAqBeA_tsx-qVuHru-4.png', 'diagram-ft8nAqBeA_tsx-qVuHru-17.png', 'motor.webp', 'diagram-LIgXYarvVr2d11n9cxvc-24.png'),
    @('diagram-lt7DK76dzF0X9KkyAzUo-10.png', 'diagram-9SQmKI6MfyNz6zyoctoi-4.png', 'diagram-lt7DK76dzF0X9KkyAzUo-11.png', 'diagram-9SQmKI6MfyNz6zyoctoi-1.png')
)
for ($sheet = 0; $sheet -lt $groups.Count; $sheet++) {
    $canvas = New-Object System.Drawing.Bitmap 1600, 1600
    $graphics = [System.Drawing.Graphics]::FromImage($canvas)
    $graphics.Clear([System.Drawing.Color]::FromArgb(238, 240, 242))
    $graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    for ($index = 0; $index -lt $groups[$sheet].Count; $index++) {
        $file = Join-Path $PSScriptRoot $groups[$sheet][$index]
        if ($file.EndsWith('.webp')) { $file = Join-Path $PSScriptRoot 'diagram-ft8nAqBeA_tsx-qVuHru-19.png' }
        $source = [System.Drawing.Image]::FromFile($file)
        $scale = [Math]::Min(720.0 / $source.Width, 720.0 / $source.Height)
        $width = [int]($source.Width * $scale)
        $height = [int]($source.Height * $scale)
        $x = ($index % 2) * 800 + (800 - $width) / 2
        $y = [Math]::Floor($index / 2) * 800 + (800 - $height) / 2
        $graphics.DrawImage($source, [int]$x, [int]$y, $width, $height)
        $source.Dispose()
    }
    $output = Join-Path $PSScriptRoot ('source-sheet-' + ($sheet + 1) + '.png')
    $canvas.Save($output, [System.Drawing.Imaging.ImageFormat]::Png)
    $graphics.Dispose()
    $canvas.Dispose()
    Write-Output $output
}

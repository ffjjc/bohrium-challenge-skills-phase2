Param(
    [Parameter(Mandatory=$true)][string]$Pptx,
    [Parameter(Mandatory=$true)][string]$Pdf
)
$ErrorActionPreference = "Stop"

# Only the PowerPoint instance created below is managed here. Other running
# Office processes (the user's or another task's) are never terminated.

$result = $null
for ($attempt = 1; $attempt -le 3; $attempt++) {
    $app = $null
    try {
        $app = New-Object -ComObject PowerPoint.Application
        $app.DisplayAlerts = 1
        $pres = $app.Presentations.Open($Pptx, $true, $false, $false)
        $count = $pres.Slides.Count
        $w = $pres.PageSetup.SlideWidth
        $h = $pres.PageSetup.SlideHeight
        if (Test-Path $Pdf) { Remove-Item $Pdf -Force }
        $pres.SaveAs($Pdf, 32)
        $pres.Close()
        $result = @{ ok = $true; slides = $count; width_pt = $w; height_pt = $h; version = $app.Version; attempt = $attempt }
        break
    } catch {
        $result = @{ ok = $false; error = $_.Exception.Message; attempt = $attempt }
        Start-Sleep -Seconds 2
    } finally {
        if ($null -ne $app) {
            try { $app.Quit() } catch { }
            try { [System.Runtime.InteropServices.Marshal]::ReleaseComObject($app) | Out-Null } catch { }
        }
    }
}
$result | ConvertTo-Json -Compress
if (-not $result.ok) { exit 1 }

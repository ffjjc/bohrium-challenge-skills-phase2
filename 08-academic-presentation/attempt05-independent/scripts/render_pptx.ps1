<#
    render_pptx.ps1 - real Office rendering via PowerPoint COM.

    Exported artifacts are produced by PowerPoint itself, so a preview that exists here
    is a genuine render of the deck. Nothing is drawn or approximated by this script.

    PowerPoint occasionally refuses Presentations.Open when a previous invisible
    instance is still shutting down, so the script retries once with a fresh instance
    and waits for its own instance to exit instead of leaving orphan processes.

    Exit codes: 0 ok, 2 PowerPoint COM unavailable, 4 export failed.
#>
param(
    [Parameter(Mandatory = $true)][string]$InFile,
    [Parameter(Mandatory = $true)][string]$PdfOut,
    [Parameter(Mandatory = $true)][string]$PngDir,
    [int]$Width = 1600,
    [int]$Height = 900
)

$ErrorActionPreference = "Stop"

function Close-App($app, $before) {
    if ($null -eq $app) { return }
    try { $app.Quit() } catch {}
    Start-Sleep -Milliseconds 600
    # Kill only processes that did not exist before this script started its instance.
    $now = @(Get-Process POWERPNT -ErrorAction SilentlyContinue)
    $ours = $now | Where-Object { $before -notcontains $_.Id }
    foreach ($p in $ours) {
        for ($i = 0; $i -lt 10; $i++) {
            Start-Sleep -Milliseconds 150
            if (-not (Get-Process -Id $p.Id -ErrorAction SilentlyContinue)) { break }
        }
        try { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } catch {}
    }
    try { [System.Runtime.InteropServices.Marshal]::ReleaseComObject($app) | Out-Null } catch {}
    [GC]::Collect()
    [GC]::WaitForPendingFinalizers()
}

$pdfDir = Split-Path $PdfOut -Parent
if (-not (Test-Path $pdfDir)) { New-Item -ItemType Directory -Path $pdfDir -Force | Out-Null }
if (-not (Test-Path $PngDir)) { New-Item -ItemType Directory -Path $PngDir -Force | Out-Null }

$ok = $false
$lastError = ""
for ($attempt = 1; $attempt -le 3 -and -not $ok; $attempt++) {
    $pp = $null
    $pres = $null
    $before = @()
    if ($attempt -gt 1) { Start-Sleep -Seconds 3 }
    try {
        $before = @(Get-Process POWERPNT -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
        $pp = New-Object -ComObject PowerPoint.Application
        try { $pp.DisplayAlerts = 1 } catch {}   # ppAlertsNone
        $pres = $pp.Presentations.Open($InFile, $true, $false, $false)
        $pres.SaveAs($PdfOut, 32)                # ppSaveAsPDF
        $pres.Export($PngDir, "PNG", $Width, $Height)
        $count = $pres.Slides.Count
        Write-Output "RENDER_OK slides=$count attempt=$attempt"
        $ok = $true
    }
    catch {
        $lastError = $_.Exception.Message
        Write-Output "RENDER_RETRY attempt=$attempt error=$lastError"
    }
    finally {
        if ($null -ne $pres) { try { $pres.Close() } catch {} }
        Close-App $pp $before
    }
}

if (-not $ok) {
    Write-Output "RENDER_FAILED: $lastError"
    exit 4
}
exit 0


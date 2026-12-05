<#
.SYNOPSIS
    Kelola Windows Task Scheduler lokal untuk VELTRIX Go Collector (daemon persisten).
.DESCRIPTION
    Menjalankan collector-go\collector.exe secara otomatis saat user login tanpa hak
    administrator dan tanpa menyimpan kredensial di dalam skrip.
    Catatan: Collector lokal hanya aktif saat komputer menyala dan user login ke Windows.
.EXAMPLE
    .\scripts\collector-task.ps1 -Action install
    .\scripts\collector-task.ps1 -Action start
    .\scripts\collector-task.ps1 -Action status
    .\scripts\collector-task.ps1 -Action stop
    .\scripts\collector-task.ps1 -Action uninstall
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("install", "start", "stop", "status", "uninstall")]
    [string]$Action
)

$ErrorActionPreference = "Stop"

$TaskName = "VELTRIX-Go-Collector"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$CollectorDir = Join-Path $RepoRoot "collector-go"
$CollectorExe = Join-Path $CollectorDir "collector.exe"
$BackendEnv = Join-Path $RepoRoot "backend\.env"

function Get-CollectorProcesses {
    Get-Process -Name "collector" -ErrorAction SilentlyContinue |
        Where-Object {
            try { $_.Path -eq $CollectorExe } catch { $false }
        }
}

switch ($Action) {
    "install" {
        if (-not (Test-Path $CollectorExe)) {
            throw "Binary tidak ditemukan: $CollectorExe. Jalankan 'go build' di folder collector-go terlebih dahulu."
        }
        if (-not (Test-Path $BackendEnv) -and -not $env:DATABASE_URL) {
            throw "Konfigurasi DATABASE_URL tidak ditemukan (tidak ada backend\.env maupun OS env)."
        }

        $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        if ($existing) {
            Write-Host "Task '$TaskName' sudah terdaftar. Memperbarui konfigurasi..."
            Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        }

        $currentUser = "$env:USERDOMAIN\$env:USERNAME"
        $taskAction = New-ScheduledTaskAction -Execute $CollectorExe -WorkingDirectory $CollectorDir
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $currentUser
        $principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet `
            -AllowStartIfOnBatteries `
            -DontStopIfGoingOnBatteries `
            -MultipleInstances IgnoreNew `
            -RestartCount 3 `
            -RestartInterval (New-TimeSpan -Minutes 2) `
            -ExecutionTimeLimit ([TimeSpan]::Zero) `
            -StartWhenAvailable

        Register-ScheduledTask `
            -TaskName $TaskName `
            -Action $taskAction `
            -Trigger $trigger `
            -Principal $principal `
            -Settings $settings `
            -Description "VELTRIX Go Market Data Collector (60s periodic snapshot worker; lokal saat user login)." -ErrorAction Stop | Out-Null

        Write-Host "Task '$TaskName' berhasil didaftarkan (Trigger: AtLogOn $currentUser, RunLevel: Limited, MultipleInstances: IgnoreNew)."
    }

    "start" {
        $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        if (-not $task) {
            throw "Task '$TaskName' belum terdaftar. Jalankan '-Action install' terlebih dahulu."
        }
        Start-ScheduledTask -TaskName $TaskName
        Start-Sleep -Seconds 1
        $procs = @(Get-CollectorProcesses)
        Write-Host "Task '$TaskName' dijalankan. Jumlah proses collector.exe aktif: $($procs.Count)"
    }

    "stop" {
        $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        if ($task) {
            Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        }
        $procs = @(Get-CollectorProcesses)
        foreach ($p in $procs) {
            Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
        }
        Start-Sleep -Milliseconds 500
        $remaining = @(Get-CollectorProcesses)
        Write-Host "Task '$TaskName' dihentikan. Sisa proses collector.exe: $($remaining.Count)"
    }

    "status" {
        $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        $procs = @(Get-CollectorProcesses)
        if ($task) {
            $info = Get-ScheduledTaskInfo -TaskName $TaskName -ErrorAction SilentlyContinue
            [PSCustomObject]@{
                TaskName           = $TaskName
                TaskState          = $task.State
                LastRunTime        = $info.LastRunTime
                LastTaskResult     = $info.LastTaskResult
                ActiveProcessCount = $procs.Count
                ProcessIds         = ($procs.Id -join ",")
            } | Format-List
        } else {
            Write-Host "Task '$TaskName': NOT INSTALLED. Active collector.exe processes: $($procs.Count)"
        }
    }

    "uninstall" {
        & $PSCommandPath -Action stop
        $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        if ($task) {
            Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
            Write-Host "Task '$TaskName' berhasil dihapus dari Windows Task Scheduler."
        } else {
            Write-Host "Task '$TaskName' sudah tidak terdaftar."
        }
    }
}

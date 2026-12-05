[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$PythonPath = "python",
    [ValidatePattern('^([01][0-9]|2[0-3]):[0-5][0-9]$')]
    [string]$SigninTime = "09:00",
    [ValidateRange(1, 1440)]
    [int]$RedeemIntervalMinutes = 30,
    [ValidatePattern('^[\w .-]+$')]
    [string]$TaskNamePrefix = "BD2",
    [switch]$Remove
)

$ErrorActionPreference = "Stop"
if ($env:OS -ne "Windows_NT") {
    throw "Run this script in Windows PowerShell or PowerShell on Windows."
}
$taskNames = @("$TaskNamePrefix-WebShop-Signin", "$TaskNamePrefix-CodeRedeem")
if ($Remove) {
    foreach ($name in $taskNames) {
        if ((Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) -and
            $PSCmdlet.ShouldProcess($name, "Remove scheduled task")) {
            Unregister-ScheduledTask -TaskName $name -Confirm:$false
        }
    }
    return
}

$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$pythonCommand = Get-Command $PythonPath -CommandType Application -ErrorAction Stop
$resolvedPython = & $pythonCommand.Source -c "import sys; assert sys.version_info >= (3,10); print(sys.executable)"
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $resolvedPython -PathType Leaf)) {
    throw "A working Python 3.10+ interpreter is required. Use -PythonPath with its full path."
}
foreach ($name in @("signin.py", "auto_redeem.py", "portable_runtime.py")) {
    if (-not (Test-Path -LiteralPath (Join-Path $projectRoot $name))) {
        throw "Missing project file: $name"
    }
}
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 20)
$signinTrigger = New-ScheduledTaskTrigger -Daily -At $SigninTime
$redeemTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes $RedeemIntervalMinutes)
$definitions = @(
    @{ Name = $taskNames[0]; Script = "signin.py"; Extra = ""; Trigger = $signinTrigger },
    @{ Name = $taskNames[1]; Script = "auto_redeem.py"; Extra = " --skip-signin"; Trigger = $redeemTrigger }
)
foreach ($definition in $definitions) {
    $scriptPath = Join-Path $projectRoot $definition.Script
    $arguments = '-X utf8 -u "{0}"{1}' -f $scriptPath, $definition.Extra
    $action = New-ScheduledTaskAction -Execute $resolvedPython -Argument $arguments -WorkingDirectory $projectRoot
    $task = New-ScheduledTask -Action $action -Trigger $definition.Trigger -Settings $settings -Principal $principal
    if ($PSCmdlet.ShouldProcess($definition.Name, "Register task using $resolvedPython")) {
        Register-ScheduledTask -TaskName $definition.Name -InputObject $task -Force | Out-Null
    }
}
Write-Output "Sign-in: daily at $SigninTime (Windows local time). Redemption: every $RedeemIntervalMinutes minutes."
Write-Output "Tasks use the current Windows user and run while that user is logged on. No credentials are stored in task arguments."

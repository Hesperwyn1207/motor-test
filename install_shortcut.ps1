param([string]$PythonPath)
$ErrorActionPreference = 'Stop'
$projectDir = $PSScriptRoot
if (-not $PythonPath) {
    $PythonPath = (& py -3 -c "import sys; print(sys.executable)").Trim()
    if ($LASTEXITCODE -ne 0) { throw 'Python was not found. Install Python and requirements first.' }
}
$pythonwPath = Join-Path (Split-Path -Parent $PythonPath) 'pythonw.exe'
$scriptPath = Join-Path $projectDir 'motor_test_gui.py'
$iconPath = Join-Path $projectDir 'motor_test.ico'
foreach ($item in @($pythonwPath, $scriptPath, $iconPath)) {
    if (-not (Test-Path -LiteralPath $item)) { throw "Missing file: $item" }
}
$desktopPath = [Environment]::GetFolderPath('Desktop')
$linkPath = Join-Path $desktopPath 'motor test.lnk'
$wsh = New-Object -ComObject WScript.Shell
$link = $wsh.CreateShortcut($linkPath)
$link.TargetPath = $pythonwPath
$link.Arguments = '"' + $scriptPath + '"'
$link.WorkingDirectory = $projectDir
$link.IconLocation = $iconPath + ',0'
$link.Description = 'motor test 4.1 - PX4 timestamp replay, serial and UDP'
$link.Save()
Write-Output "Created: $linkPath"

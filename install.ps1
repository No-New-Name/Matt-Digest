# Sets News Desk up on this PC:
#   * starts it quietly in the background every time you sign in to Windows (hourly refresh + emails)
#   * adds a "News Desk" shortcut to your Desktop that opens the dashboard
#   * starts it right now
# Run from the News Desk folder:   powershell -ExecutionPolicy Bypass -File .\install.ps1
# To undo: delete "News Desk (background).lnk" from shell:startup and the Desktop shortcut.

$ErrorActionPreference = "Stop"
$here   = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $here "newsdesk.py"
$pyw    = (Get-Command pyw.exe -ErrorAction SilentlyContinue).Source
if (-not $pyw) { $pyw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source }
if (-not $pyw) { throw "Python isn't installed (couldn't find pyw.exe or pythonw.exe). Install Python 3 from python.org first." }

$shell = New-Object -ComObject WScript.Shell
function New-Shortcut($path, $arguments, $description) {
    $lnk = $shell.CreateShortcut($path)
    $lnk.TargetPath = $pyw
    $lnk.Arguments = $arguments
    $lnk.WorkingDirectory = $here
    $lnk.Description = $description
    $lnk.IconLocation = "$env:SystemRoot\System32\shell32.dll,13"
    $lnk.Save()
}

$startup = [Environment]::GetFolderPath("Startup")
$desktop = [Environment]::GetFolderPath("Desktop")
New-Shortcut (Join-Path $startup "News Desk (background).lnk") "-3 `"$script`"" "News Desk background refresh and emails"
New-Shortcut (Join-Path $desktop "News Desk.lnk") "-3 `"$script`" --open" "Open News Desk"

Start-Process -FilePath $pyw -ArgumentList "-3", "`"$script`"", "--open" -WorkingDirectory $here
Write-Host "News Desk is installed and running. Dashboard: http://127.0.0.1:8765/"

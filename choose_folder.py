"""Use Windows Forms without requiring a second Python installation or Tk."""
import os
from pathlib import Path
import subprocess
import sys

script = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Application]::EnableVisualStyles()
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = '选择成片总目录'
$dialog.SelectedPath = $env:FUGUANG_INITIAL_FOLDER
$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true
try {
    if ($dialog.ShowDialog($owner) -eq 'OK') {
        [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
        [Console]::Write($dialog.SelectedPath)
    }
} finally {
    $dialog.Dispose()
    $owner.Dispose()
}
"""
exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
result = subprocess.run([str(exe), "-NoProfile", "-STA", "-Command", script],
                        env={**os.environ, "FUGUANG_INITIAL_FOLDER": sys.argv[1] if len(sys.argv)>1 else ""},
                        capture_output=True, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
sys.stdout.buffer.write(result.stdout)

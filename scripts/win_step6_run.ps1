# Step 6 runner (ASCII prompts; room name from rooms.json UTF-8)
try { chcp 65001 | Out-Null } catch {}
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Set-Location (Join-Path $PSScriptRoot "..")

$room = (Get-Content "rooms.json" -Raw -Encoding UTF8 | ConvertFrom-Json).rooms[0].name

Write-Host ""
Write-Host "=== Step 6: open today's vote detail ===" -ForegroundColor Cyan
Write-Host "Room: $room"
Write-Host ""
Write-Host "[1] Bring KakaoTalk window to the front"
Write-Host "[2] Press Enter here to start"
Read-Host

python scripts/win_step_probe.py --step 6 --room $room --click

Write-Host ""
Write-Host "Done. Check vote detail title is 07/05 (today)." -ForegroundColor Yellow
Write-Host "Log: win_step_6.txt"
Read-Host "Press Enter to close"

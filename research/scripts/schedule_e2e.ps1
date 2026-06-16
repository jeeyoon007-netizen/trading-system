<#
.SYNOPSIS
StockPulse E2E 테스트를 다음 평일 오전 10시에 자동으로 구동하도록 1회성 예약 작업을 등록합니다.
테스트가 완료되면 작업 스케줄러에서 본인을 자동으로 삭제합니다.
#>

$ErrorActionPreference = "Stop"
$TaskName = "StockPulseE2ETest"

# 1. 다음 평일 10:00 계산
$Now = Get-Date
$TargetTime = $Now.Date.AddHours(10) # 오늘 10시

# 이미 오늘 10시가 지났거나 오늘이면 내일로, 주말이면 다음주 월요일로 계산
if ($Now -ge $TargetTime) {
    $TargetTime = $TargetTime.AddDays(1)
}

while ($TargetTime.DayOfWeek -in @('Saturday', 'Sunday')) {
    $TargetTime = $TargetTime.AddDays(1)
}

Write-Host "다음 실행 예정 시간: $($TargetTime.ToString('yyyy-MM-dd HH:mm:ss'))"

# 2. 실행할 Action 설정
# (1) 프로젝트 research 폴더로 이동
# (2) KIS_PAPER_E2E=1 환경변수 세팅
# (3) 가상환경 활성화
# (4) pytest 실행 및 로그 저장
# (5) 작업 삭제 (Unregister-ScheduledTask)
$ResearchPath = "C:\trading_system\research"
$CommandString = "cd `"$ResearchPath`"; `$env:KIS_PAPER_E2E='1'; if (Test-Path '.venv\Scripts\Activate.ps1') { . .\.venv\Scripts\Activate.ps1 }; pytest tests/test_kis_paper_execution_e2e.py -v | Tee-Object -FilePath e2e_result.log; Unregister-ScheduledTask -TaskName `"$TaskName`" -Confirm:`$false"

$Action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-WindowStyle Hidden -NoProfile -ExecutionPolicy Bypass -Command `"$CommandString`""

# 3. Trigger 설정 (1회성)
$Trigger = New-ScheduledTaskTrigger -Once -At $TargetTime

# 4. 기존 동일 이름의 Task가 있다면 제거
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "기존 '$TaskName' 예약 작업을 제거했습니다."
}

# 5. 작업 등록
Register-ScheduledTask -Action $Action -Trigger $Trigger -TaskName $TaskName -Description "StockPulse KIS Paper Execution E2E Test" -RunLevel Highest

Write-Host "스케줄러 등록 완료! [$TaskName] 작업이 예약되었습니다."
Write-Host "테스트가 끝나면 자동으로 삭제되며, 결과는 $ResearchPath\e2e_result.log 에 저장됩니다."

#requires -Version 7
# Optional Windows examples. Synthesis stays on this computer.
$ErrorActionPreference='Stop'
$target = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../app/static')).Path
$exhibit = Join-Path $target 'exhibit.wav'
$calendar = Join-Path $target 'calendar.wav'
$original = Join-Path $target '전시 준비 회의_120초.wav'
foreach ($p in @($exhibit,$calendar,$original)) {
    if (Test-Path -LiteralPath $p) { throw "Existing file at $p" }
}
& (Join-Path $PSScriptRoot 'make120.ps1') -Destination $target
Rename-Item -LiteralPath $original -NewName 'exhibit.wav'
$voice=New-Object -ComObject SAPI.SpVoice
$voice.Voice=$voice.GetVoices('Language=412') | Where-Object { $_.GetDescription() -match 'Heami' } | Select-Object -First 1
$voice.Rate=-1
$stream=New-Object -ComObject SAPI.SpFileStream
$fmt=New-Object -ComObject SAPI.SpAudioFormat
$fmt.Type=18
$stream.Format=$fmt
$stream.Open($calendar,3,$false)
try {
    $voice.AudioOutputStream=$stream
    $sentences=@(
      '다음 주 월요일에 회의할까요?', '그날은 안 돼요. 다른 날로 바꿔 주세요.',
      '그럼 화요일 오후 세 시는 어때요?', '아직 확정하지 말고 다시 확인해 볼게요.',
      '시연 영상은 삼 분 이내로 만들어 주세요.', '자료 제출은 목요일 저녁까지 부탁드립니다.',
      '금요일에 예정된 연습은 취소됐습니다.', '토요일 오전 열 시에 도서관에서 만나요.'
    )
    foreach($sentence in $sentences) { [void]$voice.Speak($sentence,16) }
} finally {
    $stream.Close()
}

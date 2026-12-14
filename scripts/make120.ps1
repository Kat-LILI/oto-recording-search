#requires -Version 7
# 단일 화자 합성 회의안. PowerShell 7, Microsoft Heami Desktop, 메모리 출력만 사용한다.
[CmdletBinding()]
param([int]$Rate=-1,[switch]$Preview,[switch]$VerifyOnly,[string]$Destination=$PSScriptRoot)
$ErrorActionPreference='Stop'
$target=Join-Path (Resolve-Path -LiteralPath $Destination).Path '전시 준비 회의_120초.wav'
if((Test-Path -LiteralPath $target) -and -not ($Preview -or $VerifyOnly)){throw 'Existing audio file. Use an empty directory for a new synthesis.'}
$sentences=@(
    '그럼 오늘은 다음 주에 열리는 학과 전시회 준비 상황을 확인해 볼게요.'
    '일단 행사 날짜는 그대로고, 강의실만 바뀌었습니다.'
    '처음에 예약한 곳은 공사를 해서, 학생회관 이 층으로 옮겼어요.'
    '안내문에 아직 예전 강의실이 적혀 있으니까, 오늘 중으로 고쳐 주세요.'
    '문 열고 들어오면 오른쪽에 접수대를 하나 놓겠습니다.'
    '왼쪽에는 작품을 전시하고, 창가 쪽에는 체험 공간을 만들면 좋겠어요.'
    '다만 통로가 좁아서, 접이식 책상은 네 개만 쓰기로 했습니다.'
    '의자도 일단 여덟 개면 충분할 것 같아요.'
    '그다음은 영상인데요, 지난번에 보니까 소리가 좀 작더라고요.'
    '이번에는 자막을 넣고, 행사 전날에 스피커를 연결해서 다시 확인합시다.'
    '소개 영상은 이 분을 넘기지 않도록 편집해 주세요.'
    '원래 수요일까지 받으려고 했는데, 편집할 시간이 더 필요하다고 하셔서요.'
    '최종 영상은 목요일 오후 여섯 시까지 공유 폴더에 올려 주시면 됩니다.'
    '금요일 오전에는 각자 올린 파일이 제대로 열리는지만 확인할게요.'
    '인쇄비는 지난주에 견적을 받았는데, 생각보다 조금 비싸게 나왔어요.'
    '그래서 큰 포스터는 두 장만 인쇄하고 나머지는 화면에 띄우기로 했습니다.'
    '포스터는 출입구하고 엘리베이터 앞에 한 장씩 붙여 주세요.'
    '행사 당일에는 아침 아홉 시 반에 학생회관 앞에서 만날게요.'
    '저는 조금 먼저 가서 강의실 문을 열고 책상을 배치하겠습니다.'
    '혹시 늦게 도착하는 분은 단체 대화방에 먼저 알려 주세요.'
    '그럼 오늘 정한 내용은 제가 정리해서 저녁에 다시 공유할게요.'
)
$voice=New-Object -ComObject SAPI.SpVoice
$set=$voice.GetVoices('Language=412')
$token=@($set | Where-Object { $_.GetDescription() -match 'Heami' }) | Select-Object -First 1
if($null -eq $token){throw 'Microsoft Heami Desktop is required.'}
$voice.Voice=$token
$voice.Rate=$Rate
$pieces=[Collections.Generic.List[byte[]]]::new()
$total=0
$hz=16000
foreach($sentence in $sentences){
    $stream=New-Object -ComObject SAPI.SpMemoryStream
    $fmt=New-Object -ComObject SAPI.SpAudioFormat
    $fmt.Type=18
    $stream.Format=$fmt
    $voice.AudioOutputStream=$stream
    [void]$voice.Speak($sentence,16)
    [byte[]]$raw=$stream.GetData()
    if($raw.Length -lt 32000 -or $raw.Length % 2 -ne 0){throw 'Unexpected sample encoding'}
    $lo=0
    $hi=$raw.Length-2
    while(($lo -lt $hi) -and ([Math]::Abs([int][BitConverter]::ToInt16($raw,$lo)) -lt 64)){ $lo+=2 }
    while(($hi -gt $lo) -and ([Math]::Abs([int][BitConverter]::ToInt16($raw,$hi)) -lt 64)){ $hi-=2 }
    # Leave 75 ms on both sides. No spoken content or timing is stretched.
    $lo=[Math]::Max(0,$lo-2400)
    $hi=[Math]::Min($raw.Length,$hi+2402)
    if($hi -le $lo){throw 'Empty voice output.'}
    $part=[byte[]]::new($hi-$lo)
    [Array]::Copy($raw,$lo,$part,0,$part.Length)
    $pieces.Add($part)
    $total+=$part.Length/2
}
$goal=120*$hz
$pad=$goal-$total
$gap=$pad/($pieces.Count*$hz)
Write-Output ("voice={0}, rate={1}, sections={2}, before padding={3:N3}s, extra gap={4:N3}s" -f $token.GetDescription(),$Rate,$pieces.Count,($total/$hz),$gap)
if($Preview){return}
if($gap -lt .08 -or $gap -gt .85){throw 'Unexpected duration. No audio written.'}
# Half a gap at either end of the recording. Distribute rounding at the sample level.
$pcm=[byte[]]::new($goal*2)
$used=0
for($i=0;$i -lt $pieces.Count;$i++){
    $part=$pieces[$i]
    $offset=$used+2*[Math]::Round(($i+0.5)*$pad/$pieces.Count)
    [Array]::Copy($part,0,$pcm,[int]$offset,$part.Length)
    $used+=$part.Length
}
$container=[IO.MemoryStream]::new()
$output=[IO.BinaryWriter]::new($container)
try{
    $output.Write([Text.Encoding]::ASCII.GetBytes('RIFF'))
    $output.Write([int](36+$pcm.Length))
    $output.Write([Text.Encoding]::ASCII.GetBytes('WAVEfmt '))
    $output.Write([int]16); $output.Write([int16]1); $output.Write([int16]1)
    $output.Write([int]$hz); $output.Write([int](2*$hz)); $output.Write([int16]2); $output.Write([int16]16)
    $output.Write([Text.Encoding]::ASCII.GetBytes('data'))
    $output.Write([int]$pcm.Length); $output.Write($pcm)
} finally { $output.Dispose() }
$data=$container.ToArray()
$expected='3b703b41ef31e7a6a43c354f85773a50031c70b19d6acdd8aa83dbe2ddc89e13'
$sha=[Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($data))
if($data.Length -ne 3840044 -or $sha -ne $expected){
    throw 'The installed voice differs from the fixed benchmark. Use your own authorized recording instead. No new file was written.'
}
if($VerifyOnly) {
    if ((Test-Path -LiteralPath $target) -and (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ne $sha) {
        throw 'Existing file differs from the benchmark.'
    }
    Write-Output ('Reproduced in memory: ' + $sha)
} else {
    $file=[IO.File]::Open($target,[IO.FileMode]::CreateNew)
    try {$file.Write($data,0,$data.Length)} finally {$file.Dispose()}
    Write-Output (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash
}

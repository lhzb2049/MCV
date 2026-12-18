# MCV 语音彩蛋播放（Windows / WPF MediaPlayer）。
# 用法：powershell -NoProfile -STA -File play_cue.ps1 <base64(UTF-8 音频绝对路径)>
$ErrorActionPreference = 'SilentlyContinue'
if ($args.Count -lt 1) { exit 1 }
$path = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($args[0]))
Add-Type -AssemblyName PresentationCore
$p = New-Object System.Windows.Media.MediaPlayer
$p.Open([Uri]$path)
$p.Play()
$n = 0
while (-not $p.NaturalDuration.HasTimeSpan -and $n -lt 80) {
  Start-Sleep -Milliseconds 100
  $n++
}
if ($p.NaturalDuration.HasTimeSpan) {
  Start-Sleep -Milliseconds ([int]$p.NaturalDuration.TimeSpan.TotalMilliseconds + 400)
} else {
  Start-Sleep -Milliseconds 5500
}
$p.Close()

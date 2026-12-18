# MCV 文字彩蛋通知（Windows Toast）。
# 用法：powershell -NoProfile -STA -File notify.ps1 <base64(UTF-8 JSON {"title":..,"message":..})>
$ErrorActionPreference = 'SilentlyContinue'
if ($args.Count -lt 1) { exit 1 }
$data = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($args[0])) | ConvertFrom-Json
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent(
  [Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$x = $t.GetElementsByTagName('text')
$x.Item(0).AppendChild($t.CreateTextNode([string]$data.title)) | Out-Null
$x.Item(1).AppendChild($t.CreateTextNode([string]$data.message)) | Out-Null
$toast = [Windows.UI.Notifications.ToastNotification]::new($t)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('MCV').Show($toast)

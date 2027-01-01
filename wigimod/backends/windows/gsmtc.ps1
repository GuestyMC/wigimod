# One-shot Windows Global System Media Transport Controls query/control helper.
# Usage: powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File gsmtc.ps1 [-Action status|play_pause|next|previous]
param([string]$Action = "status")
$ErrorActionPreference = "SilentlyContinue"
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    })[0]
    if (-not $asTaskGeneric) { '{"available":false}'; exit 0 }
    function Await($WinRtTask, $ResultType) {
        $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
        $netTask = $asTask.Invoke($null, @($WinRtTask))
        $netTask.Wait(-1) | Out-Null
        $netTask.Result
    }
    $managerType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType=WindowsRuntime]
    $manager = Await ($managerType::RequestAsync()) $managerType
    $session = $manager.GetCurrentSession()
    if (-not $session) { '{"available":false}'; exit 0 }
    if ($Action -ne "status") {
        $ok = $false
        switch ($Action) {
            "play_pause" { $ok = Await ($session.TryTogglePlayPauseAsync()) ([bool]) }
            "play"       { $ok = Await ($session.TryPlayAsync()) ([bool]) }
            "pause"      { $ok = Await ($session.TryPauseAsync()) ([bool]) }
            "next"       { $ok = Await ($session.TrySkipNextAsync()) ([bool]) }
            "previous"   { $ok = Await ($session.TrySkipPreviousAsync()) ([bool]) }
        }
        if ($ok) { '{"ok":true}' } else { '{"ok":false}' }
        exit 0
    }
    $propsType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType=WindowsRuntime]
    $props = Await ($session.TryGetMediaPropertiesAsync()) $propsType
    $info = $session.GetPlaybackInfo()
    $tl = $session.GetTimelineProperties()
    $raw = ""
    try { $raw = $info.PlaybackStatus.ToString() } catch { $raw = "Stopped" }
    $status = "Stopped"
    if ($raw -match "Playing") { $status = "Playing" }
    elseif ($raw -match "Paused") { $status = "Paused" }
    elseif ($raw -match "Opened|Changing") { $status = "Playing" }
    $pos = 0.0; $length = 0.0
    try { $pos = [double]$tl.Position.TotalSeconds } catch { $pos = 0.0 }
    try { $length = [double]$tl.EndTime.TotalSeconds - [double]$tl.StartTime.TotalSeconds } catch { $length = 0.0 }
    if ($length -lt 0) { $length = 0.0 }
    $title = ""; $artist = ""; $album = ""; $player = ""
    try { $title = [string]$props.Title } catch { }
    try { $artist = [string]$props.Artist } catch { }
    try { $album = [string]$props.AlbumTitle } catch { }
    try { $player = [string]$session.SourceAppUserModelId } catch { }
    $out = @{
        available = $true
        player = $player
        title = $title
        artist = $artist
        album = $album
        playback_status = $status
        position_s = $pos
        length_s = $length
        can_control = [bool]$info.Controls.IsPlayPauseToggleEnabled
    }
    $out | ConvertTo-Json -Compress -Depth 4
} catch {
    '{"available":false}'
}

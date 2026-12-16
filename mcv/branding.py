"""MCV 启动横幅与彩蛋（不污染 JSON / CI / quiet 输出）。"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TextIO

BANNER_LINES = [
    "[MCV] Misaka-CentralDogma-Vehicle",
    "[GEOFRONT] deploy complete",
    "[CENTRAL DOGMA] gates online | AT Field active | Terminal Dogma locked",
]
AT_FIELD_DENIED = "[AT FIELD] path_escape rejected — write_scope violated"
TERMINAL_DOGMA_REFUSED = "[TERMINAL DOGMA] override refused — fail-closed"
VERSION_LINE = "MCV 1.0.0 (MOSS-Lite compatible) — answer=42, towel=onboard"
VOICE_CUES = ("connect-success", "pair-success", "lesson-found", "failure-warning")


def egg_enabled() -> bool:
    value = os.environ.get("MCV_EASTER_EGG", "1").strip().lower()
    return value not in {"0", "false", "off", "no"}


def is_ci() -> bool:
    return any(os.environ.get(key) for key in ("CI", "GITHUB_ACTIONS", "TF_BUILD"))


def force_enabled() -> bool:
    """Explicit opt-in for agent / non-TTY sessions to fire out-of-band eggs."""

    value = os.environ.get("MCV_EGG_FORCE", "").strip().lower()
    return value in {"1", "true", "on", "yes"}


def human_mode(tty: bool, quiet: bool, json_mode: bool) -> bool:
    """Interactive humans by default; MCV_EGG_FORCE explicitly allows non-TTY agents.

    Force still respects --quiet / --json and MCV_EASTER_EGG=0. It only relaxes
    the tty/CI requirement for out-of-band audio + OS notifications.
    """

    if not egg_enabled() or quiet or json_mode:
        return False
    if force_enabled():
        return True
    return bool(tty) and not is_ci()


def print_banner(
    stream: TextIO | None = None,
    *,
    tty: bool,
    quiet: bool = False,
    json_mode: bool = False,
) -> bool:
    # Banner is in-band stdout text: never emit it into a pipe / non-TTY even
    # under MCV_EGG_FORCE (audio + notification are out-of-band and may fire).
    if not bool(tty) or not human_mode(tty, quiet, json_mode):
        return False
    target = stream if stream is not None else sys.stdout
    target.write("\n".join(BANNER_LINES) + "\n")
    try:
        target.flush()
    except Exception:
        pass
    return True


def audio_enabled(tty: bool, quiet: bool = False, json_mode: bool = False) -> bool:
    if not egg_enabled():
        return False
    if os.environ.get("MCV_DEPLOY_AUDIO", "").strip().lower() in {"1", "true", "on", "yes"}:
        return True
    return human_mode(tty, quiet, json_mode)


def cue_path(asset_root: str | Path, cue: str) -> Path:
    """Map a checklist cue name to its committed asset (deploy is the WAV easter egg)."""

    root = Path(asset_root)
    if cue in {"deploy", "mcv_deploy"}:
        return root / "assets" / "mcv_deploy.wav"
    if cue not in VOICE_CUES:
        raise ValueError(f"未知彩蛋语音：{cue!r}")
    return root / "assets" / "voice" / f"{cue}.mp3"


def _spawn_detached(
    argv: list[str], cwd: str | None = None, *, no_window: bool = False
) -> None:
    if no_window:
        # Windows PowerShell exits immediately under DETACHED_PROCESS (no console),
        # silently dropping MP3 cues and Toast notifications. CREATE_NO_WINDOW keeps
        # the headless child alive; CREATE_NEW_PROCESS_GROUP isolates console events.
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    else:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=cwd,
        creationflags=flags,
        close_fds=True,
    )


def _run_powershell_detached(script: str, cwd: str | None = None) -> bool:
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    _spawn_detached(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-STA",
            "-EncodedCommand",
            encoded,
        ],
        cwd=cwd,
        no_window=True,
    )
    return True


def play_sync(asset_root: str | Path = ".") -> None:
    """Blocking playback inside the current process (used by the detached worker)."""

    if sys.platform != "win32":
        return
    root = Path(asset_root)
    try:
        import winsound  # type: ignore[import-not-found]

        wav = root / "assets" / "mcv_deploy.wav"
        if wav.is_file():
            # 同步播放：本函数运行在独立的 detached 子进程里，不会阻塞 CLI 主进程。
            winsound.PlaySound(str(wav), winsound.SND_FILENAME)
            return
        for frequency, duration in ((523, 100), (659, 100), (784, 140), (1047, 180)):
            winsound.Beep(frequency, duration)
    except Exception:
        # 彩蛋永远不能影响主流程。
        return


def play_deploy_audio(
    root: str | Path,
    *,
    tty: bool,
    quiet: bool = False,
    json_mode: bool = False,
) -> bool:
    """Spawn a detached player process; returns whether audio was scheduled.

    A daemon thread dies with the short-lived CLI before the sound finishes;
    the detached child owns the blocking `winsound.PlaySound` call instead.
    """

    if not audio_enabled(tty, quiet, json_mode):
        return False
    if sys.platform != "win32":
        return False
    asset_root = str(Path(root).resolve())
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from mcv.branding import play_sync; play_sync(sys.argv[1])"
    )
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    try:
        subprocess.Popen(
            [sys.executable, "-c", code, asset_root],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=asset_root,
            creationflags=flags,
            close_fds=True,
        )
        return True
    except Exception:
        # 彩蛋永远不能影响主流程；播放失败就静默。
        return False


def play_cue(
    asset_root: str | Path,
    cue: str,
    *,
    tty: bool,
    quiet: bool = False,
    json_mode: bool = False,
) -> bool:
    """Play an MP3 checklist cue in a detached WPF MediaPlayer child (Windows)."""

    if not audio_enabled(tty, quiet, json_mode):
        return False
    if sys.platform != "win32" or cue not in VOICE_CUES:
        return False
    path = cue_path(asset_root, cue)
    if not path.is_file():
        return False
    path_b64 = base64.b64encode(str(path.resolve()).encode("utf-8")).decode("ascii")
    ps = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "Add-Type -AssemblyName PresentationCore; "
        f"$path=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{path_b64}')); "
        "$p=New-Object System.Windows.Media.MediaPlayer; "
        "$p.Open([Uri]$path); $p.Play(); "
        "$n=0; while(-not $p.NaturalDuration.HasTimeSpan -and $n -lt 80){ "
        "Start-Sleep -Milliseconds 100; $n++ }; "
        "if($p.NaturalDuration.HasTimeSpan){ "
        "Start-Sleep -Milliseconds ([int]$p.NaturalDuration.TimeSpan.TotalMilliseconds + 400) "
        "} else { Start-Sleep -Milliseconds 5500 }; $p.Close()"
    )
    try:
        return _run_powershell_detached(ps, cwd=str(Path(asset_root).resolve()))
    except Exception:
        return False


def send_notification(
    title: str,
    message: str,
    *,
    tty: bool,
    quiet: bool = False,
    json_mode: bool = False,
) -> bool:
    """Show a text easter egg through OS notifications (Windows Toast / notify-send)."""

    if not human_mode(tty, quiet, json_mode):
        return False
    title = str(title)
    message = str(message)
    try:
        if sys.platform == "win32":
            payload = json.dumps(
                {"title": title, "message": message}, ensure_ascii=False
            ).encode("utf-8")
            data_b64 = base64.b64encode(payload).decode("ascii")
            ps = (
                "$ErrorActionPreference='SilentlyContinue'; "
                "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
                "ContentType = WindowsRuntime] | Out-Null; "
                "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, "
                "ContentType = WindowsRuntime] | Out-Null; "
                f"$d=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{data_b64}')) "
                "| ConvertFrom-Json; "
                "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
                "[Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
                "$x=$t.GetElementsByTagName('text'); "
                "$x.Item(0).AppendChild($t.CreateTextNode([string]$d.title)) | Out-Null; "
                "$x.Item(1).AppendChild($t.CreateTextNode([string]$d.message)) | Out-Null; "
                "$toast=[Windows.UI.Notifications.ToastNotification]::new($t); "
                "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('MCV').Show($toast)"
            )
            return _run_powershell_detached(ps)
        if sys.platform.startswith("linux") and shutil.which("notify-send"):
            _spawn_detached(["notify-send", title, message])
            return True
    except Exception:
        return False
    return False


def log_path_denied(stream: TextIO | None = None, *, enabled: bool = True) -> None:
    if not enabled or not egg_enabled():
        return
    target = stream if stream is not None else sys.stderr
    target.write(AT_FIELD_DENIED + "\n")


def log_terminal_dogma(stream: TextIO | None = None, *, enabled: bool = True) -> None:
    if not enabled or not egg_enabled():
        return
    target = stream if stream is not None else sys.stderr
    target.write(TERMINAL_DOGMA_REFUSED + "\n")


__all__ = [
    "AT_FIELD_DENIED",
    "BANNER_LINES",
    "TERMINAL_DOGMA_REFUSED",
    "VERSION_LINE",
    "VOICE_CUES",
    "audio_enabled",
    "cue_path",
    "egg_enabled",
    "force_enabled",
    "human_mode",
    "log_path_denied",
    "log_terminal_dogma",
    "play_sync",
    "play_cue",
    "play_deploy_audio",
    "print_banner",
    "send_notification",
]

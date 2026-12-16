"""MCV 启动横幅与彩蛋（不污染 JSON / CI / quiet 输出）。"""

from __future__ import annotations

import os
import sys
import threading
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


def egg_enabled() -> bool:
    value = os.environ.get("MCV_EASTER_EGG", "1").strip().lower()
    return value not in {"0", "false", "off", "no"}


def is_ci() -> bool:
    return any(os.environ.get(key) for key in ("CI", "GITHUB_ACTIONS", "TF_BUILD"))


def human_mode(tty: bool, quiet: bool, json_mode: bool) -> bool:
    """Only interactive humans see the toy output; JSON/CI stays clean."""

    return egg_enabled() and bool(tty) and not quiet and not json_mode and not is_ci()


def print_banner(
    stream: TextIO | None = None,
    *,
    tty: bool,
    quiet: bool = False,
    json_mode: bool = False,
) -> bool:
    if not human_mode(tty, quiet, json_mode):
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


def _play(root: Path) -> None:
    if sys.platform != "win32":
        return
    try:
        import winsound  # type: ignore[import-not-found]

        wav = root / "assets" / "mcv_deploy.wav"
        if wav.is_file():
            winsound.PlaySound(str(wav), winsound.SND_FILENAME | winsound.SND_ASYNC)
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
    """Spawn a daemon thread; returns whether audio was scheduled."""

    if not audio_enabled(tty, quiet, json_mode):
        return False
    thread = threading.Thread(target=_play, args=(Path(root),), daemon=True)
    thread.start()
    return True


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
    "audio_enabled",
    "egg_enabled",
    "human_mode",
    "log_path_denied",
    "log_terminal_dogma",
    "play_deploy_audio",
    "print_banner",
]

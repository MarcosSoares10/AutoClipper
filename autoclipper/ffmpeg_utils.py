"""Funções utilitárias para falar com ffmpeg / ffprobe."""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass


@dataclass
class VideoInfo:
    duration: float          # segundos
    width: int
    height: int
    fps: float


def check_dependencies(ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe") -> None:
    """Garante que ffmpeg e ffprobe existem; senão, erro claro."""
    for name in (ffmpeg, ffprobe):
        if shutil.which(name) is None:
            raise RuntimeError(
                f"'{name}' não encontrado no PATH. Instale o ffmpeg "
                "(https://ffmpeg.org/download.html) e tente de novo."
            )


def probe(path: str, ffprobe: str = "ffprobe") -> VideoInfo:
    """Lê metadados básicos do vídeo via ffprobe."""
    cmd = [
        ffprobe, "-v", "error",
        "-print_format", "json",
        "-show_format", "-show_streams",
        path,
    ]
    out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    data = json.loads(out)

    vstream = next(
        (s for s in data.get("streams", []) if s.get("codec_type") == "video"),
        None,
    )
    if vstream is None:
        raise RuntimeError(f"Nenhuma trilha de vídeo encontrada em: {path}")

    # duração: pode vir no formato ou no stream
    duration = float(
        data.get("format", {}).get("duration")
        or vstream.get("duration")
        or 0.0
    )

    # fps vem como "30000/1001"
    fps = 0.0
    rate = vstream.get("avg_frame_rate") or vstream.get("r_frame_rate") or "0/1"
    try:
        num, den = rate.split("/")
        fps = float(num) / float(den) if float(den) else 0.0
    except (ValueError, ZeroDivisionError):
        fps = 0.0

    return VideoInfo(
        duration=duration,
        width=int(vstream.get("width", 0)),
        height=int(vstream.get("height", 0)),
        fps=fps,
    )


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    """Roda um comando capturando saída; levanta erro com a stderr do ffmpeg."""
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Comando falhou ({proc.returncode}):\n"
            f"{' '.join(cmd)}\n\n{proc.stderr[-2000:]}"
        )
    return proc

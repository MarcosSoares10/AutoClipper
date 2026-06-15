"""Exportador: corta cada highlight e renderiza no(s) formato(s) escolhido(s)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List

from .config import ExportConfig
from .ffmpeg_utils import run
from .highlights import Highlight
from .reframe import build_vf


@dataclass
class ExportedClip:
    path: str
    mode: str
    start: float
    end: float


def _export_one(
    video_path: str, h: Highlight, out_path: str, mode: str,
    cfg: ExportConfig, ffmpeg: str,
) -> None:
    duration = max(0.1, h.end - h.start)
    vf = build_vf(mode, cfg.vertical_size)

    cmd = [
        ffmpeg, "-y",
        "-ss", f"{h.start:.3f}",   # seek de entrada (rápido)
        "-i", video_path,
        "-t", f"{duration:.3f}",
    ]
    if vf:
        cmd += ["-vf", vf]
    cmd += [
        "-c:v", "libx264",
        "-preset", cfg.preset,
        "-crf", str(cfg.crf),
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", cfg.audio_bitrate,
        "-movflags", "+faststart",
        out_path,
    ]
    run(cmd)


def export_clips(
    video_path: str,
    highlights: List[Highlight],
    output_dir: str,
    cfg: ExportConfig,
    ffmpeg: str = "ffmpeg",
    basename: str = "clipe",
) -> List[ExportedClip]:
    """Exporta todos os highlights. Retorna a lista de arquivos gerados."""
    os.makedirs(output_dir, exist_ok=True)

    if cfg.mode == "both":
        modes = ["original", "vertical"]
    else:
        modes = [cfg.mode]

    results: List[ExportedClip] = []
    for idx, h in enumerate(highlights, start=1):
        for mode in modes:
            suffix = "9x16" if mode in ("vertical", "9:16") else "orig"
            fname = f"{basename}_{idx:02d}_{suffix}.mp4"
            out_path = os.path.join(output_dir, fname)
            _export_one(video_path, h, out_path, mode, cfg, ffmpeg)
            results.append(
                ExportedClip(path=out_path, mode=mode, start=h.start, end=h.end)
            )
    return results

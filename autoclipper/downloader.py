"""Download de vídeo do YouTube (vídeo já gravado) usando yt-dlp.

Para live, veja `live.py`.
"""
from __future__ import annotations

import os
from typing import Optional


def download_youtube(url: str, output_dir: str,
                     max_height: int = 1080) -> str:
    """Baixa o vídeo do YouTube e retorna o caminho do arquivo .mp4.

    Requer o pacote `yt-dlp` (pip install yt-dlp).
    """
    try:
        import yt_dlp  # type: ignore
    except ImportError as e:
        raise RuntimeError(
            "yt-dlp não está instalado. Rode: pip install yt-dlp"
        ) from e

    os.makedirs(output_dir, exist_ok=True)
    out_tmpl = os.path.join(output_dir, "%(id)s.%(ext)s")

    if max_height and max_height > 0:
        fmt = (
            f"bestvideo[height<={max_height}][ext=mp4]+bestaudio[ext=m4a]"
            f"/bestvideo[height<={max_height}]+bestaudio"
            f"/best[height<={max_height}]/best"
        )
    else:
        # max_height=0 → sem restrição de altura, melhor qualidade disponível
        fmt = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"

    ydl_opts = {
        "outtmpl": out_tmpl,
        "format": fmt,
        "merge_output_format": "mp4",
        "quiet": True,
        "no_warnings": True,
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        # caminho final após merge
        path = ydl.prepare_filename(info)
        base, _ = os.path.splitext(path)
        mp4 = base + ".mp4"
        return mp4 if os.path.exists(mp4) else path

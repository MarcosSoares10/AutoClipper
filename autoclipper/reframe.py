"""Reframe: monta o filtro de vídeo do ffmpeg.

- "original": sem corte, mantém o frame como está.
- "vertical" (9:16): crop CENTRAL para proporção 9:16, sem reescalar.
  O tamanho de saída é determinado pelo vídeo de entrada — se entrou
  em 1080p sai em 9:16 nativo; se entrou em 4K sai em 4K 9:16.
  Passe vertical_size=(w, h) para forçar uma resolução específica.

O crop centra horizontal e verticalmente:
    crop_w = maior largura múltipla de 2 que caiba em proporção 9:16
    crop_h = maior altura múltipla de 2 que caiba em proporção 9:16
    x = (iw - crop_w) / 2
    y = (ih - crop_h) / 2

As expressões trunc(..../2)*2 garantem dimensões pares (exigido pelo libx264).
"""
from __future__ import annotations

from typing import Optional, Tuple


def build_vf(
    mode: str,
    vertical_size: Optional[Tuple[int, int]] = None,
) -> Optional[str]:
    """Retorna a string do filtro -vf, ou None se for modo original."""
    mode = mode.lower()
    if mode in ("original", "orig", "16:9", "source"):
        return None

    if mode in ("vertical", "9:16", "story", "reels", "shorts"):
        # crop central 9:16, dimensões pares
        crop = (
            "crop="
            "w='trunc(min(iw,ih*9/16)/2)*2':"
            "h='trunc(min(ih,iw*16/9)/2)*2':"
            "x='(iw-trunc(min(iw,ih*9/16)/2)*2)/2':"
            "y='(ih-trunc(min(ih,iw*16/9)/2)*2)/2'"
        )
        if vertical_size:
            out_w, out_h = vertical_size
            return f"{crop},scale={out_w}:{out_h}:flags=bicubic,setsar=1"
        return f"{crop},setsar=1"

    raise ValueError(
        f"Modo de reframe desconhecido: {mode!r}. "
        "Use 'original', 'vertical' ou 'both'."
    )

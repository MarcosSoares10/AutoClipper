"""Detecção de trocas de cena (opcional).

Usa o filtro `select='gt(scene,thr)'` do ffmpeg e lê os `pts_time` da saída.
Serve para "encaixar" o início/fim do clipe numa troca de cena próxima,
deixando o corte mais limpo. É opcional porque decodifica todos os frames
(lento em vídeos longos).
"""
from __future__ import annotations

import re
import subprocess
from typing import List

_PTS_RE = re.compile(r"pts_time:([0-9.]+)")


def detect_scene_changes(
    path: str,
    threshold: float = 0.4,
    ffmpeg: str = "ffmpeg",
) -> List[float]:
    """Retorna a lista de instantes (s) onde houve troca de cena."""
    cmd = [
        ffmpeg, "-v", "info",
        "-i", path,
        "-filter:v", f"select='gt(scene,{threshold})',showinfo",
        "-f", "null", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    times = [float(m) for m in _PTS_RE.findall(proc.stderr)]
    return sorted(set(times))

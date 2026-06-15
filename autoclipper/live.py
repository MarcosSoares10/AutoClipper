"""Suporte a LIVE do YouTube.

Estratégia (dois sinais que se complementam):

1) ÁUDIO  — mesmo detector de `highlights.py`, rodado periodicamente sobre o
   arquivo que vai sendo gravado.
2) CHAT   — o ritmo de mensagens do chat ao vivo é, na prática, o MELHOR
   detector de momento quente em live: quando "explode" no chat, algo
   aconteceu. A função `chat_rate_spikes` acha esses picos.

Fluxo recomendado:
   - `record_live()` grava a transmissão em disco com yt-dlp,
     gerando um arquivo que cresce com o tempo.
   - Em paralelo, colete os instantes (em segundos desde o início) de cada
     mensagem do chat e passe para `chat_rate_spikes`.
   - Para cada pico, gere um Highlight (centrado no pico) e use o exporter
     normal sobre o arquivo gravado.

A coleta do chat em tempo real depende do ambiente (API do YouTube,
yt-dlp live chat, etc.); por isso aqui entregamos a parte testável (detecção
de picos) e o utilitário de gravação. Veja o README para o wiring completo.
"""
from __future__ import annotations

import subprocess
from typing import List, Sequence

import numpy as np

from .config import HighlightConfig
from .highlights import Highlight


def record_live(url: str, out_path: str,
                max_height: int = 1080) -> subprocess.Popen:
    """Inicia a gravação da live em `out_path` (processo em background).

    Grava a partir do momento atual da transmissão.
    Retorna o Popen; chame `.terminate()` para encerrar.
    """
    cmd = ["yt-dlp", "--no-part"]

    if max_height and max_height > 0:
        h = max_height
        # Tenta nesta ordem:
        # 1. pré-merged mp4 com limite de altura (um arquivo só)
        # 2. vídeo mp4 + áudio m4a separados (yt-dlp faz merge)
        # 3. qualquer vídeo + áudio com limite de altura
        # 4. melhor disponível sem restrição
        fmt = (
            f"b[height<={h}][ext=mp4]"
            f"/bestvideo[height<={h}][ext=mp4]+bestaudio[ext=m4a]"
            f"/bestvideo[height<={h}]+bestaudio"
            f"/best[height<={h}]"
            f"/best"
        )
    else:
        fmt = (
            "b[ext=mp4]"
            "/bestvideo[ext=mp4]+bestaudio[ext=m4a]"
            "/bestvideo+bestaudio"
            "/best"
        )

    cmd += ["-f", fmt, "-o", out_path, url]
    return subprocess.Popen(cmd)


def chat_rate_spikes(
    message_times: Sequence[float],
    bin_seconds: float = 5.0,
    sensitivity: float = 2.0,
    clip_config: HighlightConfig | None = None,
) -> List[Highlight]:
    """Encontra picos no ritmo de mensagens do chat.

    `message_times`: instantes (s, desde o início da live) de cada mensagem.
    `bin_seconds`: tamanho do balde temporal para contar mensagens.
    `sensitivity`: nº de desvios-padrão acima da média para considerar pico.

    Retorna Highlights centrados em cada pico, com a duração-alvo do
    HighlightConfig.
    """
    cfg = clip_config or HighlightConfig()
    if len(message_times) == 0:
        return []

    times = np.asarray(sorted(message_times), dtype=float)
    duration = float(times[-1])
    n_bins = max(1, int(np.ceil(duration / bin_seconds)) + 1)
    counts = np.zeros(n_bins, dtype=float)
    idx = np.floor(times / bin_seconds).astype(int)
    idx = np.clip(idx, 0, n_bins - 1)
    for i in idx:
        counts[i] += 1

    mean, std = float(np.mean(counts)), float(np.std(counts))
    threshold = mean + sensitivity * std

    half = cfg.target_clip_seconds / 2.0
    candidates: List[Highlight] = []
    # picos locais acima do limiar
    for b in range(n_bins):
        if counts[b] <= threshold:
            continue
        is_local_max = (
            (b == 0 or counts[b] >= counts[b - 1]) and
            (b == n_bins - 1 or counts[b] >= counts[b + 1])
        )
        if not is_local_max:
            continue
        peak_t = (b + 0.5) * bin_seconds
        start = max(0.0, peak_t - half)
        end = peak_t + half
        score = (counts[b] - mean) / (std + 1e-9)
        candidates.append(
            Highlight(start=start, end=end, peak=peak_t, score=score)
        )

    # supressão de sobreposição: mantém os mais "quentes" sem clipes colados
    candidates.sort(key=lambda h: h.score, reverse=True)
    chosen: List[Highlight] = []
    for h in candidates:
        if len(chosen) >= cfg.max_clips:
            break
        if any(min(h.end, c.end) - max(h.start, c.start) > 0 for c in chosen):
            continue
        chosen.append(h)
    return sorted(chosen, key=lambda h: h.start)

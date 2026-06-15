"""Detecção de pontos quentes (highlights).

Algoritmo (sem necessidade de treino/ML):

1. Extrai a curva de energia do áudio (RMS por janela) e suaviza.
2. Define um limiar dinâmico: media + sensibilidade * desvio_padrao.
3. Acha regiões contínuas acima do limiar -> candidatos.
4. Para cada candidato, acha o pico e monta um clipe de duração-alvo
   centrado nesse pico.
5. "Encaixa" as bordas no silêncio mais próximo (e, se ligado, numa troca
   de cena) para um corte limpo.
6. Pontua cada clipe (pico + energia sustentada) e aplica supressão de
   sobreposição (NMS), respeitando distância mínima e número máximo.

O ponto de referência temporal de cada clipe é sempre o pico de energia.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

import numpy as np

from .audio import extract_energy, smooth
from .config import HighlightConfig
from .scenes import detect_scene_changes
from .spectral import _norm, compute_feature_curves, music_salience


@dataclass
class Highlight:
    start: float          # segundos
    end: float            # segundos
    peak: float           # instante do pico (referência do clipe)
    score: float          # pontuação relativa (maior = mais "quente")

    @property
    def duration(self) -> float:
        return self.end - self.start


def _find_regions(mask: np.ndarray) -> List[tuple[int, int]]:
    """Acha índices [i, j) de regiões True contíguas num vetor booleano."""
    regions = []
    in_run = False
    start = 0
    for i, v in enumerate(mask):
        if v and not in_run:
            in_run, start = True, i
        elif not v and in_run:
            in_run = False
            regions.append((start, i))
    if in_run:
        regions.append((start, len(mask)))
    return regions


def _local_stats(x: np.ndarray, window: int) -> tuple[np.ndarray, np.ndarray]:
    """Média e desvio-padrão num sliding window centrado em cada frame.

    Usa cumsum — O(n) sem dependências extras.
    Com window >= len(x) cai no comportamento global.
    """
    n = len(x)
    if window <= 1 or window >= n:
        m = np.full(n, float(np.mean(x)))
        s = np.full(n, float(np.std(x)))
        return m, s
    pad = window // 2
    p = np.pad(x.astype(np.float64), pad, mode="edge")
    cs  = np.concatenate([[0.0], np.cumsum(p)])
    cs2 = np.concatenate([[0.0], np.cumsum(p ** 2)])
    lm  = (cs[window : window + n] - cs[:n]) / window
    lsm = (cs2[window : window + n] - cs2[:n]) / window
    lstd = np.sqrt(np.maximum(0.0, lsm - lm ** 2))
    return lm, lstd


def _snap_to_silence(
    idx: int, energy: np.ndarray, silence_thr: float, window: int
) -> int:
    """Procura, dentro de `window` frames, o índice de menor energia (silêncio)
    para servir de borda de corte. Prefere pontos abaixo do limiar de silêncio.
    """
    lo = max(0, idx - window)
    hi = min(len(energy), idx + window + 1)
    segment = energy[lo:hi]
    below = np.where(segment <= silence_thr)[0]
    if below.size:
        # silêncio mais próximo do idx original
        candidates = below + lo
        return int(candidates[np.argmin(np.abs(candidates - idx))])
    # senão, o ponto de menor energia na janela
    return int(lo + np.argmin(segment))


def _snap_to_scene(t: float, scenes: List[float], max_dist: float) -> float:
    if not scenes:
        return t
    arr = np.asarray(scenes)
    j = int(np.argmin(np.abs(arr - t)))
    return float(arr[j]) if abs(arr[j] - t) <= max_dist else t


def make_sequential_highlights(
    duration: float,
    clip_length: float,
    max_clips: int,
    stride: Optional[float] = None,
    min_tail: float = 1.0,
) -> List[Highlight]:
    """Fatia [0, duration] em clipes de `clip_length` (modo SPLIT, sem detecção).

    `stride`: passo entre o início de um clipe e o próximo. Se None, usa
    `clip_length` (clipes colados, sem sobreposição). Menor que clip_length
    gera sobreposição; maior gera intervalos pulados.
    """
    step = stride if (stride and stride > 0) else clip_length
    limit = max_clips if (max_clips and max_clips > 0) else float("inf")
    highlights: List[Highlight] = []
    start = 0.0
    while start < duration and len(highlights) < limit:
        end = min(start + clip_length, duration)
        if end - start >= min_tail:
            highlights.append(
                Highlight(start=start, end=end, peak=(start + end) / 2, score=0.0)
            )
        start += step
    return highlights


class HighlightDetector:
    def __init__(self, config: Optional[HighlightConfig] = None,
                 ffmpeg: str = "ffmpeg"):
        self.cfg = config or HighlightConfig()
        self.ffmpeg = ffmpeg

    def detect(self, video_path: str) -> List[Highlight]:
        cfg = self.cfg
        profile = cfg.profile.lower()

        if profile in ("music", "mixed"):
            fc = compute_feature_curves(
                video_path,
                sample_rate=max(22050, cfg.sample_rate),
                hop_seconds=cfg.hop_seconds,
                ffmpeg=self.ffmpeg,
            )
            times, energy = fc.times, fc.energy
            if energy.size == 0:
                return []
            if profile == "music":
                salience = music_salience(fc, cfg.hop_seconds)
            else:  # mixed: energia + novidade espectral
                salience = _norm(energy) + 0.5 * _norm(fc.flux)
        else:  # energy (padrão): só volume
            times, energy = extract_energy(
                video_path,
                sample_rate=cfg.sample_rate,
                hop_seconds=cfg.hop_seconds,
                ffmpeg=self.ffmpeg,
            )
            if energy.size == 0:
                return []
            salience = energy

        smooth_frames = max(1, int(round(cfg.smooth_seconds / cfg.hop_seconds)))
        sm = smooth(salience, smooth_frames)          # curva para achar picos
        energy_sm = smooth(energy, smooth_frames)      # curva para achar silêncio

        # limiar de silêncio absoluto (para snapping e floor do adaptativo)
        e_mean = float(np.mean(energy_sm))
        silence_thr = max(e_mean * 0.5, float(np.percentile(energy_sm, 20)))
        silence_floor = float(np.percentile(energy_sm, 20))

        lw_frames = int(round(cfg.local_window_seconds / cfg.hop_seconds))
        if cfg.local_window_seconds > 0 and lw_frames < sm.size:
            # Limiar ADAPTATIVO: cada frame é comparado com o trecho ao redor,
            # não com a média de horas de gravação inteiras.
            local_mean, local_std = _local_stats(sm, lw_frames)
            normalized = (sm - local_mean) / (local_std + 1e-9)
            # exige também energia mínima absoluta para não pegar micro-variações
            # em trechos de silêncio
            hot = (normalized > cfg.sensitivity) & (energy_sm > silence_floor)
        else:
            # Limiar global (fallback ou local_window_seconds=0)
            g_mean = float(np.mean(sm))
            g_std  = float(np.std(sm))
            normalized = (sm - g_mean) / (g_std + 1e-9)
            hot = sm > (g_mean + cfg.sensitivity * g_std)

        regions = _find_regions(hot)
        if not regions:
            return []

        scenes: List[float] = []
        if cfg.use_scene_detection:
            scenes = detect_scene_changes(
                video_path, cfg.scene_threshold, self.ffmpeg
            )

        hop = cfg.hop_seconds
        target_frames = int(round(cfg.target_clip_seconds / hop))
        min_frames = int(round(cfg.min_clip_seconds / hop))
        max_frames = int(round(cfg.max_clip_seconds / hop))
        snap_frames = int(round(cfg.snap_window_seconds / hop))
        n = energy.size

        candidates: List[Highlight] = []
        for (i, j) in regions:
            local_peak = i + int(np.argmax(sm[i:j]))
            half = target_frames // 2
            start_f = local_peak - half
            end_f = local_peak + (target_frames - half)

            if cfg.fixed_duration:
                # Duração EXATA: todo clipe com o mesmo tempo, centrado no pico.
                # Sem encaixe em silêncio (que mudaria a duração). Se bater na
                # borda do vídeo, desloca a janela para manter o tempo cheio.
                if start_f < 0:
                    end_f -= start_f
                    start_f = 0
                if end_f > n:
                    start_f -= (end_f - n)
                    end_f = n
                start_f = max(0, start_f)
                end_f = min(n, end_f)
                if end_f <= start_f:
                    continue
            else:
                # garante limites min/max de duração
                length = end_f - start_f
                if length < min_frames:
                    pad = (min_frames - length) // 2
                    start_f -= pad
                    end_f += pad
                if (end_f - start_f) > max_frames:
                    end_f = start_f + max_frames

                start_f = max(0, start_f)
                end_f = min(n, end_f)

                # encaixe em silêncio (usa a curva de energia)
                start_f = _snap_to_silence(start_f, energy_sm, silence_thr, snap_frames)
                end_f = _snap_to_silence(end_f, energy_sm, silence_thr, snap_frames)
                if end_f <= start_f:
                    continue

            start_t = times[start_f] - hop / 2
            end_t = times[min(end_f, n - 1)] + hop / 2
            peak_t = times[local_peak]

            # encaixe opcional em troca de cena
            if scenes:
                start_t = _snap_to_scene(start_t, scenes, cfg.snap_window_seconds)
                end_t = _snap_to_scene(end_t, scenes, cfg.snap_window_seconds)

            start_t = max(0.0, start_t)
            if not cfg.fixed_duration and end_t - start_t < cfg.min_clip_seconds:
                continue

            if cfg.fixed_duration:
                # duração cravada e centrada no pico
                total = n * hop
                dur = cfg.target_clip_seconds
                start_t = max(0.0, peak_t - dur / 2)
                end_t = start_t + dur
                if end_t > total:
                    end_t = total
                    start_t = max(0.0, end_t - dur)

            # pontuação: pico + energia média do trecho, normalizados
            # score = z-score local no pico + contribuição da média do trecho
            peak_val  = float(normalized[local_peak])
            mean_val  = float(np.mean(normalized[start_f:end_f]))
            score = peak_val + 0.5 * mean_val

            candidates.append(
                Highlight(start=start_t, end=end_t, peak=peak_t, score=score)
            )

        return self._suppress(candidates)

    def _suppress(self, cands: List[Highlight]) -> List[Highlight]:
        """Remove sobreposições e respeita distância mínima e máximo de clipes."""
        cfg = self.cfg
        limit = cfg.max_clips if cfg.max_clips and cfg.max_clips > 0 else float("inf")
        cands = sorted(cands, key=lambda h: h.score, reverse=True)
        chosen: List[Highlight] = []
        for h in cands:
            if len(chosen) >= limit:
                break
            ok = True
            for c in chosen:
                overlap = min(h.end, c.end) - max(h.start, c.start)
                if overlap > 0:
                    ok = False
                    break
                if abs(h.start - c.start) < cfg.min_gap_seconds:
                    ok = False
                    break
            if ok:
                chosen.append(h)
        # devolve em ordem cronológica
        return sorted(chosen, key=lambda h: h.start)

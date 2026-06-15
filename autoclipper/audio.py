"""Extração da curva de energia do áudio.

A energia (RMS) do áudio é o sinal mais barato e confiável para achar
"momentos quentes": risadas, gritos, reações, palmas e picos de fala
costumam aparecer como picos de energia.

Lemos o áudio direto do ffmpeg em PCM float32 mono, em streaming, para não
carregar horas de áudio inteiras na memória.
"""
from __future__ import annotations

import subprocess
from typing import Tuple

import numpy as np


def extract_energy(
    path: str,
    sample_rate: int = 16000,
    hop_seconds: float = 0.5,
    ffmpeg: str = "ffmpeg",
) -> Tuple[np.ndarray, np.ndarray]:
    """Retorna (tempos, energia_rms) amostrados a cada `hop_seconds`.

    `tempos[i]` é o instante (s) do centro da janela i.
    `energia[i]` é o RMS daquela janela (0..~1).
    """
    samples_per_hop = max(1, int(round(sample_rate * hop_seconds)))

    cmd = [
        ffmpeg, "-v", "error",
        "-i", path,
        "-vn",                 # ignora vídeo
        "-ac", "1",            # mono
        "-ar", str(sample_rate),
        "-f", "f32le",         # PCM float32 little-endian
        "-",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    energies: list[float] = []
    leftover = np.empty(0, dtype=np.float32)
    read_size = 1 << 20  # 1 MB por leitura

    try:
        assert proc.stdout is not None
        while True:
            chunk = proc.stdout.read(read_size)
            if not chunk:
                break
            samples = np.frombuffer(chunk, dtype=np.float32)
            if leftover.size:
                samples = np.concatenate([leftover, samples])

            n_full = samples.size // samples_per_hop
            if n_full:
                usable = samples[: n_full * samples_per_hop]
                frames = usable.reshape(n_full, samples_per_hop)
                rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1))
                energies.extend(rms.tolist())
                leftover = samples[n_full * samples_per_hop:]
            else:
                leftover = samples
    finally:
        proc.stdout.close()  # type: ignore[union-attr]
        stderr = proc.stderr.read().decode(errors="ignore") if proc.stderr else ""
        proc.wait()

    if proc.returncode not in (0, None) and not energies:
        raise RuntimeError(f"Falha ao extrair áudio:\n{stderr[-1500:]}")

    # último resíduo vira uma janela parcial
    if leftover.size:
        rms = float(np.sqrt(np.mean(leftover.astype(np.float64) ** 2)))
        energies.append(rms)

    energy = np.asarray(energies, dtype=np.float64)
    times = (np.arange(energy.size) + 0.5) * hop_seconds
    return times, energy


def smooth(energy: np.ndarray, window_frames: int) -> np.ndarray:
    """Média móvel simples para tirar ruído da curva de energia."""
    if window_frames <= 1 or energy.size == 0:
        return energy
    window_frames = min(window_frames, energy.size)
    kernel = np.ones(window_frames) / window_frames
    return np.convolve(energy, kernel, mode="same")

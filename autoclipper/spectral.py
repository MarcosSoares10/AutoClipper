"""Features espectrais para detectar momentos musicais (refrão, drop, viradas).

Energia pura (RMS) só enxerga "volume". Para música, os momentos marcantes
aparecem melhor em outros sinais:

- flux (novidade espectral): mudanças bruscas no espectro -> entradas de seção,
  build -> drop, troca verso/refrão. Não depende de ser "mais alto".
- energia de graves: o salto de grave é a assinatura de um drop / batida entrando.
- energia sustentada: refrão/drop são trechos de energia alta e CONTÍNUA.

Tudo é calculado com a FFT do numpy (sem dependências pesadas), em streaming,
em janelas alinhadas ao mesmo `hop_seconds` usado para posicionar os clipes.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass

import numpy as np


@dataclass
class FeatureCurves:
    times: np.ndarray      # centro de cada janela (s)
    energy: np.ndarray     # RMS por janela (volume)
    flux: np.ndarray       # novidade espectral (transições)
    bass: np.ndarray       # energia em graves (<250 Hz)


def compute_feature_curves(
    path: str,
    sample_rate: int = 22050,
    hop_seconds: float = 0.5,
    ffmpeg: str = "ffmpeg",
) -> FeatureCurves:
    """Lê o áudio e devolve as curvas de energia, flux e graves por janela."""
    samples_per_hop = max(256, int(round(sample_rate * hop_seconds)))
    window = np.hanning(samples_per_hop).astype(np.float64)
    freqs = np.fft.rfftfreq(samples_per_hop, d=1.0 / sample_rate)
    bass_mask = freqs < 250.0

    cmd = [
        ffmpeg, "-v", "error", "-i", path,
        "-vn", "-ac", "1", "-ar", str(sample_rate),
        "-f", "f32le", "-",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    energy: list[float] = []
    flux: list[float] = []
    bass: list[float] = []
    prev_mag: np.ndarray | None = None
    leftover = np.empty(0, dtype=np.float32)

    def process_frame(frame: np.ndarray) -> None:
        nonlocal prev_mag
        f = frame.astype(np.float64)
        energy.append(float(np.sqrt(np.mean(f ** 2))))
        mag = np.abs(np.fft.rfft(f * window))
        bass.append(float(np.sum(mag[bass_mask])))
        if prev_mag is not None:
            diff = mag - prev_mag
            flux.append(float(np.sum(diff[diff > 0])))  # half-wave rectified
        else:
            flux.append(0.0)
        prev_mag = mag

    try:
        assert proc.stdout is not None
        while True:
            chunk = proc.stdout.read(1 << 20)
            if not chunk:
                break
            samples = np.frombuffer(chunk, dtype=np.float32)
            if leftover.size:
                samples = np.concatenate([leftover, samples])
            n_full = samples.size // samples_per_hop
            for k in range(n_full):
                seg = samples[k * samples_per_hop:(k + 1) * samples_per_hop]
                process_frame(seg)
            leftover = samples[n_full * samples_per_hop:]
    finally:
        proc.stdout.close()  # type: ignore[union-attr]
        proc.wait()

    e = np.asarray(energy)
    times = (np.arange(e.size) + 0.5) * hop_seconds
    return FeatureCurves(
        times=times,
        energy=e,
        flux=np.asarray(flux),
        bass=np.asarray(bass),
    )


def _norm(x: np.ndarray) -> np.ndarray:
    """Normaliza para 0..1 (robusto a vetor constante)."""
    if x.size == 0:
        return x
    lo, hi = float(np.min(x)), float(np.max(x))
    if hi - lo < 1e-12:
        return np.zeros_like(x)
    return (x - lo) / (hi - lo)


def _trailing_mean(x: np.ndarray, window_frames: int) -> np.ndarray:
    """Média dos `window_frames` quadros ANTERIORES (causal)."""
    if window_frames <= 1 or x.size == 0:
        return x.copy()
    out = np.empty_like(x, dtype=np.float64)
    csum = np.cumsum(np.insert(x.astype(np.float64), 0, 0.0))
    for i in range(x.size):
        a = max(0, i - window_frames)
        out[i] = (csum[i] - csum[a]) / max(1, i - a)
    return out


def music_salience(
    fc: FeatureCurves,
    hop_seconds: float,
    w_flux: float = 0.6,
    w_drop: float = 0.8,
    drop_window_seconds: float = 4.0,
) -> np.ndarray:
    """Combina energia + novidade + salto de grave numa curva de "saliência".

    Picos dessa curva = momentos musicais marcantes (refrão, drop, virada),
    e não apenas o instante mais alto.
    """
    e = _norm(fc.energy)
    fx = _norm(fc.flux)

    # "drop": quanto o grave saltou em relação à média recente anterior
    drop_w = max(1, int(round(drop_window_seconds / hop_seconds)))
    bass_trail = _trailing_mean(fc.bass, drop_w)
    drop = np.maximum(0.0, fc.bass - bass_trail)
    drop = _norm(drop)

    salience = e + w_flux * fx + w_drop * drop
    return salience

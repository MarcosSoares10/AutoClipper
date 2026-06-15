"""Pipeline de alto nível: do vídeo (arquivo ou URL/live) até os clipes prontos.

A detecção de pontos quentes é sempre por ÁUDIO. Não depende de chat.
"""
from __future__ import annotations

import glob
import os
import subprocess
import threading
import time
from typing import List, Optional

from .config import AppConfig
from .downloader import download_youtube
from .exporter import ExportedClip, export_clips
from .ffmpeg_utils import check_dependencies, probe, run
from .highlights import HighlightDetector, make_sequential_highlights
from .live import record_live


def _log(on_progress):
    def log(msg: str):
        if on_progress:
            on_progress(msg)
    return log


def _process_file(input_path: str, cfg: AppConfig, log,
                  basename: str = "clipe") -> List[ExportedClip]:
    """Detecta pontos quentes (ou fatia tudo, no modo split) e exporta clipes."""
    info = probe(input_path, cfg.ffprobe)
    log(f"Vídeo: {info.width}x{info.height}, {info.duration:.0f}s, "
        f"{info.fps:.1f}fps")

    hc = cfg.highlight
    if hc.segment_all:
        log(f"Modo split: fatiando tudo em clipes de {hc.target_clip_seconds:.0f}s...")
        highlights = make_sequential_highlights(
            duration=info.duration,
            clip_length=hc.target_clip_seconds,
            max_clips=hc.max_clips,
            stride=hc.stride_seconds,
        )
    else:
        log(f"Analisando áudio (perfil: {hc.profile}) e detectando pontos quentes...")
        detector = HighlightDetector(hc, cfg.ffmpeg)
        highlights = detector.detect(input_path)
    log(f"{len(highlights)} clipe(s) a gerar.")
    if not highlights:
        return []

    log(f"Exportando clipes (modo: {cfg.export.mode})...")
    clips = export_clips(
        input_path, highlights, cfg.output_dir, cfg.export, cfg.ffmpeg,
        basename=basename,
    )
    log(f"Pronto: {len(clips)} arquivo(s) em '{cfg.output_dir}'.")
    return clips


def _extract_window(src: str, win_start: float, win_end: float,
                    dst: str, ffmpeg: str) -> bool:
    """Extrai [win_start, win_end] de `src` para `dst`. Retorna True se ok."""
    dur = max(0.1, win_end - win_start)
    # tenta cópia (rápida); se falhar, reencoda
    copy_cmd = [
        ffmpeg, "-y", "-v", "error", "-ss", f"{win_start:.3f}",
        "-i", src, "-t", f"{dur:.3f}", "-c", "copy", "-avoid_negative_ts", "1",
        dst,
    ]
    try:
        run(copy_cmd)
        if os.path.getsize(dst) > 0:
            return True
    except RuntimeError:
        pass
    enc_cmd = [
        ffmpeg, "-y", "-v", "error", "-ss", f"{win_start:.3f}",
        "-i", src, "-t", f"{dur:.3f}",
        "-c:v", "libx264", "-preset", "slow", "-crf", "20",
        "-c:a", "aac", dst,
    ]
    try:
        run(enc_cmd)
        return os.path.getsize(dst) > 0
    except (RuntimeError, OSError):
        return False


def _process_window(src: str, win_start: float, win_end: float,
                    cfg: AppConfig, idx: int, log) -> List[ExportedClip]:
    """Extrai uma janela da gravação e a processa como um vídeo offline."""
    seg_dir = os.path.join(cfg.output_dir, "_seg")
    os.makedirs(seg_dir, exist_ok=True)
    seg = os.path.join(seg_dir, f"seg_{idx:03d}.mp4")
    log(f"--- Bloco {idx}: {win_start:.0f}s -> {win_end:.0f}s ---")
    if not _extract_window(src, win_start, win_end, seg, cfg.ffmpeg):
        log(f"Bloco {idx}: não foi possível extrair a janela; pulando.")
        return []

    clips = _process_file(seg, cfg, log, basename=f"live_c{idx:02d}")
    # tempos relativos ao bloco -> tempos absolutos da live (para clareza)
    for c in clips:
        c.start += win_start
        c.end += win_start
    try:
        os.remove(seg)
    except OSError:
        pass
    return clips


def process_in_chunks_file(
    *,
    input_path: str,
    config: Optional[AppConfig] = None,
    chunk_seconds: float = 600.0,
    overlap_seconds: float = 0.0,
    on_progress=None,
) -> List[ExportedClip]:
    """Processa um ARQUIVO finalizado em blocos (simula o fluxo da live).

    Cada bloco usa a mesma lógica do offline (detecção OU --split).
    """
    cfg = config or AppConfig()
    check_dependencies(cfg.ffmpeg, cfg.ffprobe)
    log = _log(on_progress)

    total = probe(input_path, cfg.ffprobe).duration
    clips: List[ExportedClip] = []
    start = 0.0
    idx = 1
    while start < total:
        end = min(start + chunk_seconds, total)
        win_start = max(0.0, start - overlap_seconds)
        clips += _process_window(input_path, win_start, end, cfg, idx, log)
        start = end
        idx += 1
    log(f"Total: {len(clips)} clipe(s) em {idx - 1} bloco(s).")
    return clips


def process_live_chunks(
    *,
    url: str,
    config: Optional[AppConfig] = None,
    chunk_seconds: float = 600.0,
    overlap_seconds: float = 0.0,
    on_progress=None,
    edge_safety: float = 5.0,
    stop_event: Optional[threading.Event] = None,
) -> List[ExportedClip]:
    """Grava a live e processa em blocos DURANTE a transmissão.

    A cada `chunk_seconds` disponíveis, processa o bloco recém-gravado com a
    mesma lógica do offline (detecção OU --split) e já gera os clipes daquele
    bloco — sem esperar a live acabar. `overlap_seconds` reaproveita o final
    do bloco anterior para não cortar momentos na fronteira.
    """
    cfg = config or AppConfig()
    check_dependencies(cfg.ffmpeg, cfg.ffprobe)
    log = _log(on_progress)

    rec_dir = os.path.join(cfg.output_dir, "_live")
    os.makedirs(rec_dir, exist_ok=True)
    rec_path = os.path.join(rec_dir, "live.mp4")

    log(f"Gravando a live e processando a cada {chunk_seconds:.0f}s "
        f"(Ctrl+C para parar)...")
    proc = record_live(url, rec_path, max_height=cfg.download_max_height)
    clips: List[ExportedClip] = []
    t0 = time.monotonic()
    processed_until = 0.0
    idx = 1
    try:
        while proc.poll() is None:
            if stop_event and stop_event.is_set():
                log("Cancelamento solicitado. Encerrando a gravação...")
                break
            available = (time.monotonic() - t0) - edge_safety
            if available - processed_until >= chunk_seconds:
                win_start = max(0.0, processed_until - overlap_seconds)
                win_end = processed_until + chunk_seconds
                clips += _process_window(rec_path, win_start, win_end,
                                         cfg, idx, log)
                processed_until = win_end
                idx += 1
            else:
                time.sleep(2)
    except KeyboardInterrupt:
        log("Interrompido. Encerrando a gravação...")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()

    # processa o que sobrou (cauda) após o fim/parada
    time.sleep(1)
    try:
        total = probe(rec_path, cfg.ffprobe).duration
    except Exception:
        total = processed_until
    if total - processed_until > 1.0:
        win_start = max(0.0, processed_until - overlap_seconds)
        clips += _process_window(rec_path, win_start, total, cfg, idx, log)

    log(f"Total: {len(clips)} clipe(s).")
    if not cfg.keep_recording and os.path.exists(rec_path):
        size_mb = os.path.getsize(rec_path) / 1_048_576
        try:
            os.remove(rec_path)
            log(f"Gravação bruta removida ({size_mb:.0f} MB liberados). "
                "Use --keep-recording para manter.")
        except OSError:
            pass
    return clips


def process(
    *,
    input_path: Optional[str] = None,
    url: Optional[str] = None,
    config: Optional[AppConfig] = None,
    on_progress=None,
) -> List[ExportedClip]:
    """Processa um vídeo JÁ GRAVADO (arquivo local OU URL do YouTube)."""
    cfg = config or AppConfig()
    check_dependencies(cfg.ffmpeg, cfg.ffprobe)
    log = _log(on_progress)

    if not input_path and not url:
        raise ValueError("Forneça input_path (arquivo) ou url (YouTube).")

    if url and not input_path:
        log(f"Baixando do YouTube: {url}")
        input_path = download_youtube(url, os.path.join(cfg.output_dir, "_src"),
                                      max_height=cfg.download_max_height)

    assert input_path
    return _process_file(input_path, cfg, log)


def _newest_media_file(folder: str) -> Optional[str]:
    """Acha o arquivo de mídia mais recente numa pasta.

    Prioridades:
    1. Arquivos de vídeo completos (.mp4, .mkv, .ts, .webm) sem .part
    2. Ignora arquivos de áudio puro (.m4a, .aac, .opus, .mp3)
    3. Ignora arquivos .part (download incompleto)
    4. Prefere o maior arquivo (vídeo > áudio quando há stream separado)
    """
    AUDIO_ONLY = {".m4a", ".aac", ".opus", ".mp3", ".ogg", ".flac"}
    candidates = [
        f for f in glob.glob(os.path.join(folder, "*"))
        if (os.path.isfile(f)
            and not f.endswith(".part")
            and os.path.splitext(f)[1].lower() not in AUDIO_ONLY
            and os.path.getsize(f) > 0)
    ]
    if not candidates:
        return None
    # entre os candidatos, pega o maior (vídeo com áudio embutido > vídeo mudo)
    return max(candidates, key=os.path.getsize)


def process_live(
    *,
    url: str,
    config: Optional[AppConfig] = None,
    duration: Optional[float] = None,
    on_progress=None,
    stop_event: Optional[threading.Event] = None,
) -> List[ExportedClip]:
    """Grava uma live e gera clipes pela detecção de ÁUDIO (sem chat).

    - `duration`: se informado, grava por N segundos e para sozinho.
      Se None, grava até a live acabar OU até você apertar Ctrl+C.
    """
    cfg = config or AppConfig()
    check_dependencies(cfg.ffmpeg, cfg.ffprobe)
    log = _log(on_progress)

    rec_dir = os.path.join(cfg.output_dir, "_live")
    os.makedirs(rec_dir, exist_ok=True)
    rec_path = os.path.join(rec_dir, "live.mp4")

    if duration:
        log(f"Gravando a live por {duration:.0f}s...")
    else:
        log("Gravando a live... (encerra automaticamente quando a transmissão acabar)")

    proc = record_live(url, rec_path, max_height=cfg.download_max_height)
    try:
        deadline = time.monotonic() + duration if duration else None
        while proc.poll() is None:
            if stop_event and stop_event.is_set():
                log("Cancelamento solicitado. Encerrando a gravação...")
                break
            if deadline and time.monotonic() >= deadline:
                break
            time.sleep(1)
    except KeyboardInterrupt:
        log("Interrompido. Encerrando a gravação...")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()

    time.sleep(1)
    recorded = _newest_media_file(rec_dir)
    if not recorded:
        raise RuntimeError(
            "Nada foi gravado. Verifique a URL da live e o yt-dlp."
        )
    size_mb = os.path.getsize(recorded) / 1_048_576
    log(f"Gravação: {os.path.basename(recorded)} ({size_mb:.0f} MB)")
    clips = _process_file(recorded, cfg, log)
    if not cfg.keep_recording:
        try:
            os.remove(recorded)
            log("Gravação bruta removida (use --keep-recording para manter).")
        except OSError:
            pass
    return clips

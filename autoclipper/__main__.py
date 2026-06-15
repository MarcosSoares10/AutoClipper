"""CLI do AutoClipper.

Exemplos:
  # Vídeo já gravado (arquivo local), gerar 9:16:
  python -m autoclipper clip --input video.mp4 --mode vertical -o saida

  # A partir de URL do YouTube, gerar original E 9:16:
  python -m autoclipper clip --url "https://youtu.be/XXXX" --mode both

  # Mais sensível, no máximo 5 clipes de ~20s:
  python -m autoclipper clip --input v.mp4 --sensitivity 0.7 \
      --max-clips 5 --clip-length 20

  # Live: gravar e (depois) clipar pelos picos do chat — ver README.
  python -m autoclipper live --url "https://youtube.com/watch?v=XXXX" -o saida
"""
from __future__ import annotations

import argparse
import sys
import threading

from .config import AppConfig, ExportConfig, HighlightConfig
from .pipeline import (
    process, process_in_chunks_file, process_live, process_live_chunks,
)


def _build_config(args) -> AppConfig:
    vs_raw = args.vertical_size.lower().strip()
    vertical_size = None
    if vs_raw != "auto":
        w, h = (int(x) for x in vs_raw.split("x"))
        vertical_size = (w, h)
    # max_clips: 0 = ilimitado (tanto em detecção quanto em split)
    max_clips = args.max_clips
    return AppConfig(
        output_dir=args.output,
        download_max_height=args.max_height,
        keep_recording=getattr(args, "keep_recording", False),
        export=ExportConfig(
            mode=args.mode,
            vertical_size=vertical_size,
            crf=args.crf,
        ),
        highlight=HighlightConfig(
            sensitivity=args.sensitivity,
            local_window_seconds=args.local_window,
            min_gap_seconds=args.min_gap,
            profile=args.profile,
            target_clip_seconds=args.clip_length,
            min_clip_seconds=args.min_length,
            max_clip_seconds=args.max_length,
            fixed_duration=args.exact,
            max_clips=max_clips,
            segment_all=args.split,
            stride_seconds=args.stride,
            use_scene_detection=args.scenes,
        ),
    )


def _add_common(p: argparse.ArgumentParser) -> None:
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--input", help="Caminho do arquivo de vídeo local.")
    src.add_argument("--url", help="URL do vídeo/live do YouTube.")
    p.add_argument("-o", "--output", default="clipes_gerados",
                   help="Pasta de saída (padrão: clipes_gerados).")
    p.add_argument("--max-height", type=int, default=1080,
                   help="Resolução máxima ao baixar do YouTube "
                        "(ex.: 720, 1080, 1440, 2160). "
                        "0 = melhor disponível. Padrão: 1080.")
    p.add_argument("--mode", default="vertical",
                   choices=["original", "vertical", "both"],
                   help="Formato de saída (padrão: vertical = 9:16).")
    p.add_argument("--vertical-size", default="auto",
                   help="Resolução do 9:16, ex.: 1080x1920. "
                        "Padrão: 'auto' = mantém a resolução nativa do vídeo.")
    p.add_argument("--profile", default="energy",
                   choices=["energy", "music", "mixed"],
                   help="Tipo de detecção: energy (fala/reação), music "
                        "(refrão/drop/virada) ou mixed (conteúdo misto).")
    p.add_argument("--sensitivity", type=float, default=1.0,
                   help="Sensibilidade da detecção. Menor = mais clipes.")
    p.add_argument("--local-window", type=float, default=300.0,
                   help="Janela do limiar adaptativo em segundos (padrão 300 = "
                        "5 min). Compara cada momento com o contexto ao redor, "
                        "não com o vídeo inteiro. 0 = limiar global.")
    p.add_argument("--min-gap", type=float, default=5.0,
                   help="Intervalo mínimo entre clipes em segundos (padrão: 5).")
    p.add_argument("--clip-length", type=float, default=30.0,
                   help="Duração-alvo de cada clipe em segundos.")
    p.add_argument("--min-length", type=float, default=8.0,
                   help="Duração mínima do clipe (s). Ignorado com --exact.")
    p.add_argument("--max-length", type=float, default=90.0,
                   help="Duração máxima do clipe (s). Ignorado com --exact.")
    p.add_argument("--exact", action="store_true",
                   help="Todo clipe com duração EXATA de --clip-length "
                        "(sem ajuste para corte limpo).")
    p.add_argument("--max-clips", type=int, default=0,
                   help="Máximo de clipes (0 = automático: 10 na detecção, "
                        "TODOS no modo --split).")
    p.add_argument("--split", action="store_true",
                   help="Não detecta: fatia o vídeo INTEIRO em clipes de "
                        "--clip-length, um atrás do outro.")
    p.add_argument("--stride", type=float, default=None,
                   help="Passo entre clipes no --split (padrão = --clip-length, "
                        "sem sobreposição). Menor = sobreposição.")
    p.add_argument("--crf", type=int, default=20,
                   help="Qualidade x264 (menor = melhor).")
    p.add_argument("--scenes", action="store_true",
                   help="Refinar cortes com detecção de cena (mais lento).")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="autoclipper",
        description="Editor automático de vídeo com detecção de pontos quentes.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("gui", help="Abrir a interface gráfica.")

    p_clip = sub.add_parser("clip", help="Processar vídeo já gravado.")
    _add_common(p_clip)

    p_live = sub.add_parser("live", help="Gravar/processar uma live.")
    _add_common(p_live)
    p_live.add_argument("--keep-recording", action="store_true",
                        help="Mantém o arquivo bruto da gravação após processar. "
                             "Padrão: apaga automaticamente para liberar espaço.")
    p_live.add_argument("--duration", type=float, default=None,
                        help="Gravar por N segundos e parar. Sem isso, grava "
                             "até a live acabar ou até Ctrl+C.")
    p_live.add_argument("--chunk", type=float, default=None,
                        help="Processar em BLOCOS a cada N segundos durante a "
                             "live (ex.: 600 = a cada 10 min). Usa a mesma "
                             "lógica do offline (detecção ou --split).")
    p_live.add_argument("--chunk-overlap", type=float, default=0.0,
                        help="Margem (s) reaproveitada do bloco anterior, para "
                             "não cortar momentos na fronteira dos blocos.")

    args = parser.parse_args(argv)

    if args.command == "gui":
        from .gui import run as _run_gui
        _run_gui()
        return 0

    cfg = _build_config(args)

    if args.command == "clip":
        clips = process(
            input_path=args.input, url=args.url,
            config=cfg, on_progress=lambda m: print(f"[autoclipper] {m}"),
        )
    elif args.command == "live":
        if args.input:
            # Live já encerrada/baixada como arquivo — sem parada interativa.
            if args.chunk:
                clips = process_in_chunks_file(
                    input_path=args.input, config=cfg,
                    chunk_seconds=args.chunk, overlap_seconds=args.chunk_overlap,
                    on_progress=lambda m: print(f"[autoclipper] {m}"),
                )
            else:
                clips = process(
                    input_path=args.input, config=cfg,
                    on_progress=lambda m: print(f"[autoclipper] {m}"),
                )
        else:
            # Live em andamento: thread lê stdin e seta o evento ao pressionar Enter.
            stop_ev = threading.Event()

            def _wait_stop():
                try:
                    while True:
                        line = sys.stdin.readline().strip().lower()
                        if line in ("q", "quit", "stop", "parar", "sair"):
                            break
                except Exception:
                    pass
                finally:
                    stop_ev.set()

            threading.Thread(target=_wait_stop, daemon=True).start()
            print("[autoclipper] Gravando... Digite 'q' e Enter para parar com segurança.")

            if args.chunk:
                clips = process_live_chunks(
                    url=args.url, config=cfg,
                    chunk_seconds=args.chunk, overlap_seconds=args.chunk_overlap,
                    on_progress=lambda m: print(f"[autoclipper] {m}"),
                    stop_event=stop_ev,
                )
            else:
                clips = process_live(
                    url=args.url, config=cfg, duration=args.duration,
                    on_progress=lambda m: print(f"[autoclipper] {m}"),
                    stop_event=stop_ev,
                )
    else:
        parser.error("comando desconhecido")
        return 2

    if not clips:
        print("[autoclipper] Nenhum ponto quente encontrado. "
              "Tente diminuir --sensitivity.")
        return 0

    print("\nClipes gerados:")
    for c in clips:
        print(f"  - {c.path}  [{c.mode}]  {c.start:.1f}s -> {c.end:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())

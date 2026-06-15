"""AutoClipper — editor automático de vídeo com detecção de pontos quentes.

Uso rápido como biblioteca:

    from autoclipper import process, AppConfig
    from autoclipper.config import ExportConfig, HighlightConfig

    cfg = AppConfig(
        output_dir="saida",
        export=ExportConfig(mode="both"),
        highlight=HighlightConfig(max_clips=5, sensitivity=1.0),
    )
    clips = process(input_path="video.mp4", config=cfg,
                    on_progress=print)
"""
from .config import AppConfig, ExportConfig, HighlightConfig
from .highlights import Highlight, HighlightDetector
from .pipeline import process

__version__ = "0.1.0"
__all__ = [
    "AppConfig",
    "ExportConfig",
    "HighlightConfig",
    "Highlight",
    "HighlightDetector",
    "process",
]

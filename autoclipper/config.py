"""Configurações do AutoClipper.

Todas as opções de funcionamento ficam centralizadas aqui para facilitar
ajustes sem precisar mexer na lógica.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Tuple


@dataclass
class HighlightConfig:
    """Parâmetros da detecção de pontos quentes (highlights)."""

    # Taxa de amostragem usada para analisar o áudio (Hz). 16 kHz é suficiente.
    sample_rate: int = 16000
    # Tamanho de cada janela de análise em segundos (resolução temporal).
    hop_seconds: float = 0.5
    # Janela de suavização da curva de energia, em segundos.
    smooth_seconds: float = 2.0
    # Sensibilidade: quão acima da média (em desvios-padrão) um trecho precisa
    # estar para virar candidato. Menor = mais clipes (mais sensível).
    sensitivity: float = 1.0

    # Janela do limiar ADAPTATIVO (segundos).
    # Cada frame é comparado com a média/desvio do trecho AO REDOR dele,
    # não com o vídeo inteiro — essencial para lives longas onde a energia
    # varia ao longo do tempo. 0 = limiar global (comportamento antigo).
    local_window_seconds: float = 300.0   # 5 minutos por padrão
    min_gap_seconds: float = 5.0

    # Perfil de detecção:
    #   "energy" -> só volume (fala, reação, plateia). Padrão.
    #   "music"  -> espectral (refrão/drop/virada), não só o mais alto.
    #   "mixed"  -> energia + novidade espectral (conteúdo misto: vlog+música).
    profile: str = "energy"

    # Duração-alvo de cada clipe (segundos). O clipe é construído ao redor do pico.
    target_clip_seconds: float = 30.0
    min_clip_seconds: float = 8.0
    max_clip_seconds: float = 90.0
    # Se True, todo clipe sai com EXATAMENTE target_clip_seconds (sem encaixe
    # em silêncio). Se False, a duração varia entre min/max para cortar limpo.
    fixed_duration: bool = False

    # Quantos clipes no máximo retornar (0 = ilimitado).
    max_clips: int = 0

    # Janela (s) ao redor das bordas do clipe onde procuramos silêncio para
    # "encaixar" o corte de forma limpa.
    snap_window_seconds: float = 2.5

    # Modo SPLIT: ignora a detecção e fatia o vídeo inteiro em clipes de
    # target_clip_seconds, um atrás do outro.
    segment_all: bool = False
    # Passo entre clipes no modo split (None = sem sobreposição).
    stride_seconds: Optional[float] = None

    # Usar detecção de troca de cena do ffmpeg para refinar os cortes.
    # Desligado por padrão: em vídeos longos é lento (decodifica todos os frames).
    use_scene_detection: bool = False
    scene_threshold: float = 0.4


@dataclass
class ExportConfig:
    """Parâmetros de exportação dos clipes."""

    # "original", "vertical" (9:16) ou "both".
    mode: str = "vertical"
    # Resolução de saída no modo vertical.
    # None (padrão) = crop 9:16 nativo, sem reescalar.
    # Defina explicitamente (ex.: (1080, 1920)) para forçar um tamanho.
    vertical_size: Optional[Tuple[int, int]] = None
    # Qualidade do x264 (menor = melhor qualidade/maior arquivo).
    crf: int = 20
    preset: str = "slow"
    audio_bitrate: str = "128k"


@dataclass
class AppConfig:
    highlight: HighlightConfig = field(default_factory=HighlightConfig)
    export: ExportConfig = field(default_factory=ExportConfig)
    output_dir: str = "clipes_gerados"
    # Resolução máxima ao baixar do YouTube (0 = melhor disponível).
    download_max_height: int = 1080
    # Se False (padrão), apaga a gravação bruta da live depois de processar.
    # Use --keep-recording para manter o arquivo original.
    keep_recording: bool = False
    # Caminho do binário ffmpeg/ffprobe (caso não estejam no PATH).
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"

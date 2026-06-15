"""Interface gráfica do AutoClipper — construída com Dear PyGui."""
from __future__ import annotations

import os
import queue as _queue
import subprocess
import sys
import threading
from typing import List, Optional

import dearpygui.dearpygui as dpg

try:
    from .config import AppConfig, ExportConfig, HighlightConfig
    from .exporter import ExportedClip
    from .pipeline import (
        process,
        process_in_chunks_file,
        process_live,
        process_live_chunks,
    )
except ImportError:
    import sys as _sys, os as _os
    _sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
    from autoclipper.config import AppConfig, ExportConfig, HighlightConfig
    from autoclipper.exporter import ExportedClip
    from autoclipper.pipeline import (
        process,
        process_in_chunks_file,
        process_live,
        process_live_chunks,
    )

# ─── Thread-safe UI queue ────────────────────────────────────────────────────
_ui_q: _queue.SimpleQueue = _queue.SimpleQueue()


def _enqueue(fn) -> None:
    _ui_q.put(fn)


def _drain() -> None:
    while not _ui_q.empty():
        try:
            _ui_q.get_nowait()()
        except Exception:
            pass


# ─── Widget tags ─────────────────────────────────────────────────────────────
_LOG        = "log_panel"
_CLIPS      = "clips_panel"
_BTN_RUN    = "btn_run"
_BTN_CANCEL = "btn_cancel"

# ─── Runtime state ───────────────────────────────────────────────────────────
_running = False
_stop_event: Optional[threading.Event] = None
_last_clips: List[ExportedClip] = []

# ─── Logging (thread-safe) ───────────────────────────────────────────────────

def _log(msg: str) -> None:
    def _do():
        dpg.add_text(msg, parent=_LOG)
        dpg.set_y_scroll(_LOG, -1.0)
    _enqueue(_do)


# ─── OS helpers ──────────────────────────────────────────────────────────────

def _reveal(path: str) -> None:
    """Abre o Explorer com o arquivo/pasta selecionado."""
    if not path:
        return
    norm = os.path.normpath(path)
    if sys.platform == "win32":
        if os.path.isfile(norm):
            subprocess.Popen(["explorer", "/select,", norm])
        elif os.path.isdir(norm):
            os.startfile(norm)
    elif sys.platform == "darwin":
        target = norm if os.path.isdir(norm) else os.path.dirname(norm)
        subprocess.Popen(["open", target])
    else:
        target = norm if os.path.isdir(norm) else os.path.dirname(norm)
        subprocess.Popen(["xdg-open", target])


# ─── Icon generation (Pillow opcional) ───────────────────────────────────────

def _generate_icon(out_png: str, size: int = 256) -> None:
    try:
        from PIL import Image, ImageDraw  # type: ignore
    except ImportError:
        return
    os.makedirs(os.path.dirname(out_png) or ".", exist_ok=True)

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d   = ImageDraw.Draw(img)
    s   = size / 256

    # fundo arredondado
    d.rounded_rectangle([0, 0, size - 1, size - 1],
                        radius=int(48 * s), fill=(18, 18, 26, 255))

    blue   = (76,  126, 224)
    purple = (124,  92, 246)
    R  = max(1, int(24 * s))
    lw = max(1, int(6  * s))
    bw = max(1, int(9  * s))

    # argolas das tesouras
    lx, ly = int(80 * s), int(80 * s)
    rx, ry = int(176 * s), int(80 * s)
    d.ellipse([lx - R, ly - R, lx + R, ly + R], outline=blue,   width=lw)
    d.ellipse([rx - R, ry - R, rx + R, ry + R], outline=purple, width=lw)

    # lâminas
    d.line([(int(98 * s),  int(97 * s)),  (int(174 * s), int(158 * s))], fill=blue,   width=bw)
    d.line([(int(158 * s), int(97 * s)),  (int(82 * s),  int(158 * s))], fill=purple, width=bw)

    # ponto de cruzamento
    pr = max(1, int(8 * s))
    px, py = int(128 * s), int(121 * s)
    d.ellipse([px - pr, py - pr, px + pr, py + pr], fill=(255, 255, 255, 220))

    # barras de onda
    heights   = [18, 28, 36, 42, 33, 45, 47, 39, 31, 26, 21, 16]
    bar_w     = max(2, int(8 * s))
    gap       = max(1, int(5 * s))
    step      = bar_w + gap
    total_w   = len(heights) * step - gap
    x0        = size // 2 - total_w // 2
    bar_bot   = int(215 * s)

    for i, h in enumerate(heights):
        x  = x0 + i * step
        bh = max(2, int(h * s))
        t  = i / (len(heights) - 1)
        c  = tuple(int(a + (b - a) * t) for a, b in zip(blue, purple))
        d.rounded_rectangle(
            [x, bar_bot - bh, x + bar_w - 1, bar_bot],
            radius=max(1, int(4 * s)), fill=c,
        )

    img.save(out_png)

    ico = os.path.splitext(out_png)[0] + ".ico"
    try:
        img.save(ico, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
    except Exception:
        pass


# ─── Config builder ──────────────────────────────────────────────────────────

def _build_config() -> AppConfig:
    fmt_map = {
        "Story 9:16 (Reels/Shorts)": "vertical",
        "Original": "original",
        "Ambos": "both",
    }
    return AppConfig(
        output_dir=dpg.get_value("output_dir").strip() or "clipes_gerados",
        export=ExportConfig(
            mode=fmt_map.get(dpg.get_value("output_format"), "vertical"),
        ),
        highlight=HighlightConfig(
            profile=dpg.get_value("profile"),
            sensitivity=dpg.get_value("sensitivity"),
            target_clip_seconds=dpg.get_value("clip_length"),
            min_clip_seconds=dpg.get_value("min_length"),
            max_clip_seconds=dpg.get_value("max_length"),
            fixed_duration=dpg.get_value("exact"),
            max_clips=dpg.get_value("max_clips"),
            segment_all=dpg.get_value("split_mode"),
        ),
        keep_recording=(
            dpg.get_value("keep_recording") if dpg.get_value("is_live") else False
        ),
    )


# ─── Clips list ──────────────────────────────────────────────────────────────

def _show_clips(clips: List[ExportedClip]) -> None:
    dpg.delete_item(_CLIPS, children_only=True)
    if not clips:
        dpg.add_text("Nenhum clipe foi gerado.", parent=_CLIPS, color=(200, 100, 100))
        return
    for c in clips:
        name  = os.path.basename(c.path)
        label = f"  {name}   [{c.mode}]   {c.start:.1f}s → {c.end:.1f}s"
        with dpg.group(horizontal=True, parent=_CLIPS):
            dpg.add_text(label)
            p = c.path
            dpg.add_button(
                label="Abrir",
                small=True,
                callback=lambda _s, _a, u=p: _reveal(u),
            )


# ─── Worker thread ────────────────────────────────────────────────────────────

def _worker() -> None:
    global _running, _last_clips
    try:
        cfg        = _build_config()
        is_live    = dpg.get_value("is_live")
        input_type = dpg.get_value("input_type")

        file_val = dpg.get_value("input_file").strip() if input_type == "Arquivo"      else None
        url_val  = dpg.get_value("input_url").strip()  if input_type == "URL YouTube"  else None

        if not file_val and not url_val:
            _log("Erro: informe um arquivo ou URL antes de executar.")
            return

        chunk_v   = dpg.get_value("chunk_minutes") * 60.0
        dur_v     = dpg.get_value("live_duration_min") * 60.0
        overlap_v = dpg.get_value("chunk_overlap")
        chunk     = chunk_v if chunk_v > 0 else None
        duration  = dur_v   if dur_v   > 0 else None
        overlap   = overlap_v

        if is_live:
            if file_val:
                clips = (
                    process_in_chunks_file(
                        input_path=file_val, config=cfg,
                        chunk_seconds=chunk, overlap_seconds=overlap,
                        on_progress=_log,
                    ) if chunk else
                    process(input_path=file_val, config=cfg, on_progress=_log)
                )
            else:
                clips = (
                    process_live_chunks(
                        url=url_val, config=cfg,
                        chunk_seconds=chunk, overlap_seconds=overlap,
                        on_progress=_log, stop_event=_stop_event,
                    ) if chunk else
                    process_live(
                        url=url_val, config=cfg,
                        duration=duration, on_progress=_log,
                        stop_event=_stop_event,
                    )
                )
        else:
            clips = process(
                input_path=file_val, url=url_val,
                config=cfg, on_progress=_log,
            )

        _last_clips = clips
        _log(f"Concluído! {len(clips)} clipe(s) gerado(s).")
        _enqueue(lambda c=clips: _show_clips(c))

    except Exception as exc:
        _log(f"Erro: {exc}")
    finally:
        _running = False
        _enqueue(lambda: dpg.configure_item(_BTN_RUN,    enabled=True))
        _enqueue(lambda: dpg.configure_item(_BTN_CANCEL, enabled=False))


# ─── Button callbacks ─────────────────────────────────────────────────────────

def _cb_run(*_) -> None:
    global _running, _stop_event
    if _running:
        return
    _running = True
    _stop_event = threading.Event()
    dpg.configure_item(_BTN_RUN,    enabled=False)
    dpg.configure_item(_BTN_CANCEL, enabled=True)
    dpg.delete_item(_LOG,   children_only=True)
    dpg.delete_item(_CLIPS, children_only=True)
    _log("Iniciando...")
    threading.Thread(target=_worker, daemon=True).start()


def _cb_cancel(*_) -> None:
    global _running
    _log("Cancelamento solicitado — aguarde a gravação encerrar...")
    _running = False
    if _stop_event:
        _stop_event.set()


# ─── Widget callbacks ─────────────────────────────────────────────────────────

def _cb_input_type(*_) -> None:
    is_file = dpg.get_value("input_type") == "Arquivo"
    dpg.configure_item("g_file", show=is_file)
    dpg.configure_item("g_url",  show=not is_file)


def _cb_live(*_) -> None:
    dpg.configure_item("g_live", show=dpg.get_value("is_live"))


def _cb_split(*_) -> None:
    dpg.configure_item("g_detection", show=not dpg.get_value("split_mode"))


def _cb_browse_file(_s, app_data) -> None:
    dpg.set_value("input_file", app_data.get("file_path_name", ""))


def _cb_browse_output(_s, app_data) -> None:
    path = app_data.get("file_path_name") or app_data.get("current_path", "")
    if path:
        dpg.set_value("output_dir", path)


# ─── Tema ─────────────────────────────────────────────────────────────────────

def _apply_theme() -> None:
    with dpg.theme() as global_theme:
        with dpg.theme_component(dpg.mvAll):
            dpg.add_theme_color(dpg.mvThemeCol_WindowBg,        (18,  18,  26))
            dpg.add_theme_color(dpg.mvThemeCol_ChildBg,         (23,  23,  34))
            dpg.add_theme_color(dpg.mvThemeCol_FrameBg,         (33,  33,  48))
            dpg.add_theme_color(dpg.mvThemeCol_FrameBgHovered,  (43,  43,  62))
            dpg.add_theme_color(dpg.mvThemeCol_FrameBgActive,   (53,  53,  76))
            dpg.add_theme_color(dpg.mvThemeCol_Button,          (54,  92,  196))
            dpg.add_theme_color(dpg.mvThemeCol_ButtonHovered,   (74, 112,  216))
            dpg.add_theme_color(dpg.mvThemeCol_ButtonActive,    (34,  72,  176))
            dpg.add_theme_color(dpg.mvThemeCol_Header,          (54,  92,  196, 155))
            dpg.add_theme_color(dpg.mvThemeCol_HeaderHovered,   (54,  92,  196, 210))
            dpg.add_theme_color(dpg.mvThemeCol_SliderGrab,      (76, 126,  224))
            dpg.add_theme_color(dpg.mvThemeCol_SliderGrabActive,(96, 146,  244))
            dpg.add_theme_color(dpg.mvThemeCol_CheckMark,       (72, 188,   96))
            dpg.add_theme_color(dpg.mvThemeCol_Text,            (220, 220, 235))
            dpg.add_theme_color(dpg.mvThemeCol_TextDisabled,    (110, 110, 135))
            dpg.add_theme_color(dpg.mvThemeCol_TitleBgActive,   (24,  52,  126))
            dpg.add_theme_color(dpg.mvThemeCol_PopupBg,         (23,  23,  36))
            dpg.add_theme_color(dpg.mvThemeCol_ScrollbarBg,     (18,  18,  26))
            dpg.add_theme_color(dpg.mvThemeCol_ScrollbarGrab,   (54,  54,  78))
            dpg.add_theme_color(dpg.mvThemeCol_Separator,       (52,  52,  76))
            dpg.add_theme_style(dpg.mvStyleVar_WindowRounding,  8)
            dpg.add_theme_style(dpg.mvStyleVar_FrameRounding,   5)
            dpg.add_theme_style(dpg.mvStyleVar_GrabRounding,    5)
            dpg.add_theme_style(dpg.mvStyleVar_PopupRounding,   5)
            dpg.add_theme_style(dpg.mvStyleVar_ItemSpacing,     8,  6)
            dpg.add_theme_style(dpg.mvStyleVar_WindowPadding,   14, 14)
            dpg.add_theme_style(dpg.mvStyleVar_FramePadding,    8,  5)
            dpg.add_theme_style(dpg.mvStyleVar_IndentSpacing,   16)
    dpg.bind_theme(global_theme)

    # Botão Executar — verde
    with dpg.theme() as t_run:
        with dpg.theme_component(dpg.mvButton):
            dpg.add_theme_color(dpg.mvThemeCol_Button,        (36, 126,  62))
            dpg.add_theme_color(dpg.mvThemeCol_ButtonHovered, (50, 156,  80))
            dpg.add_theme_color(dpg.mvThemeCol_ButtonActive,  (26, 106,  52))
    dpg.bind_item_theme(_BTN_RUN, t_run)

    # Botão Cancelar — vermelho
    with dpg.theme() as t_cancel:
        with dpg.theme_component(dpg.mvButton):
            dpg.add_theme_color(dpg.mvThemeCol_Button,        (158,  38,  38))
            dpg.add_theme_color(dpg.mvThemeCol_ButtonHovered, (188,  58,  58))
            dpg.add_theme_color(dpg.mvThemeCol_ButtonActive,  (128,  28,  28))
    dpg.bind_item_theme(_BTN_CANCEL, t_cancel)


# ─── Layout helpers ───────────────────────────────────────────────────────────

def _sec(label: str) -> None:
    dpg.add_spacer(height=8)
    dpg.add_text(label, color=(100, 150, 255))
    dpg.add_separator()
    dpg.add_spacer(height=3)


# ─── Construção da UI ─────────────────────────────────────────────────────────

def _build_ui() -> None:
    # Diálogos de arquivo
    with dpg.file_dialog(tag="fd_input", directory_selector=False, show=False,
                         callback=_cb_browse_file, width=640, height=440):
        dpg.add_file_extension(".mp4",  color=(100, 220, 100))
        dpg.add_file_extension(".mkv",  color=(100, 220, 100))
        dpg.add_file_extension(".webm", color=(100, 220, 100))
        dpg.add_file_extension(".ts",   color=(100, 220, 100))
        dpg.add_file_extension(".*")

    with dpg.file_dialog(tag="fd_output", directory_selector=True, show=False,
                         callback=_cb_browse_output, width=640, height=440):
        pass

    with dpg.window(label="AutoClipper", tag="main_win", no_close=True):

        # ── Cabeçalho ───────────────────────────────────────────────────────
        dpg.add_text("AutoClipper", color=(100, 150, 255))
        dpg.add_text(
            "Editor automático de vídeo com detecção de pontos quentes",
            color=(130, 130, 165),
        )
        dpg.add_separator()

        # ── Fonte ────────────────────────────────────────────────────────────
        _sec("Fonte")
        dpg.add_radio_button(
            tag="input_type",
            items=["Arquivo", "URL YouTube"],
            default_value="Arquivo",
            horizontal=True,
            callback=_cb_input_type,
        )
        dpg.add_spacer(height=4)

        with dpg.group(tag="g_file", horizontal=True):
            dpg.add_input_text(
                tag="input_file",
                hint="Caminho do arquivo de vídeo local...",
                width=-100,
            )
            dpg.add_button(
                label="Procurar", width=92,
                callback=lambda: dpg.show_item("fd_input"),
            )

        with dpg.group(tag="g_url", horizontal=True, show=False):
            dpg.add_input_text(
                tag="input_url",
                hint="https://youtu.be/...",
                width=-1,
            )

        # ── Modo ─────────────────────────────────────────────────────────────
        _sec("Modo")
        dpg.add_checkbox(
            tag="is_live",
            label="Live — gravar e processar transmissão ao vivo",
            callback=_cb_live,
        )

        with dpg.group(tag="g_live", show=False):
            dpg.add_spacer(height=4)
            dpg.add_text(
                "  Para parar: use o botão  ■ Parar gravação  abaixo.",
                color=(180, 160, 80), indent=16,
            )
            dpg.add_spacer(height=4)
            with dpg.group(horizontal=True):
                dpg.add_text("Duração máxima (min, 0 = sem limite):", indent=16)
                dpg.add_input_float(
                    tag="live_duration_min", default_value=0.0,
                    step=5.0, step_fast=30.0, width=100,
                )
            with dpg.group(horizontal=True):
                dpg.add_text("Processar em blocos a cada (min, 0 = uma vez no fim):", indent=16)
                dpg.add_input_float(
                    tag="chunk_minutes", default_value=10.0,
                    step=5.0, step_fast=30.0, width=100,
                )
            with dpg.group(horizontal=True):
                dpg.add_text("Sobreposição entre blocos (s):", indent=16)
                dpg.add_input_float(
                    tag="chunk_overlap", default_value=0.0,
                    step=5.0, step_fast=30.0, width=100,
                )
            dpg.add_checkbox(
                tag="keep_recording",
                label="Manter gravação bruta após processar",
                indent=16,
            )

        # ── Detecção ──────────────────────────────────────────────────────────
        _sec("Detecção")
        dpg.add_checkbox(
            tag="split_mode",
            label="Modo split — fatiar o vídeo inteiro sem detectar pontos quentes",
            callback=_cb_split,
        )
        dpg.add_spacer(height=5)

        with dpg.group(tag="g_detection"):
            with dpg.group(horizontal=True):
                dpg.add_text("Perfil:")
                dpg.add_combo(
                    tag="profile",
                    items=["energy", "music", "mixed"],
                    default_value="mixed",
                    width=115,
                )
                dpg.add_spacer(width=10)
                dpg.add_text(
                    "energy = fala/reação   ·   music = refrão/drop   ·   mixed = misto",
                    color=(120, 120, 158),
                )
            dpg.add_spacer(height=6)
            with dpg.group(horizontal=True):
                dpg.add_text("Sensibilidade:")
                dpg.add_spacer(width=4)
                dpg.add_slider_float(
                    tag="sensitivity",
                    default_value=1.0, min_value=0.1, max_value=3.0,
                    format="%.2f", width=300,
                )
                dpg.add_spacer(width=8)
                dpg.add_text("← mais clipes      menos clipes →", color=(120, 120, 158))

        # ── Duração dos cortes ────────────────────────────────────────────────
        _sec("Duração dos cortes")
        with dpg.group(horizontal=True):
            dpg.add_text("Duração alvo:")
            dpg.add_spacer(width=4)
            dpg.add_slider_float(
                tag="clip_length",
                default_value=30.0, min_value=5.0, max_value=180.0,
                format="%.0f s", width=300,
            )
        dpg.add_spacer(height=6)
        dpg.add_text(
            "  Limite de corte no silêncio: o clipe pode encolher/esticar até esses valores para cortar limpo.",
            color=(120, 120, 158),
        )
        dpg.add_spacer(height=4)
        with dpg.group(horizontal=True):
            dpg.add_text("Clipe mínimo (s):")
            dpg.add_input_float(
                tag="min_length", default_value=8.0,
                step=1.0, step_fast=5.0, width=100,
            )
            dpg.add_spacer(width=14)
            dpg.add_text("Clipe máximo (s):")
            dpg.add_input_float(
                tag="max_length", default_value=90.0,
                step=5.0, step_fast=30.0, width=100,
            )
            dpg.add_spacer(width=14)
            dpg.add_checkbox(tag="exact", label="Duração exata (ignora os limites acima)")
        dpg.add_spacer(height=6)
        with dpg.group(horizontal=True):
            dpg.add_text("Máx. clipes (0 = automático):")
            dpg.add_input_int(
                tag="max_clips", default_value=0,
                step=1, step_fast=5,
                min_value=0, min_clamped=True,
                width=100,
            )

        # ── Formato de saída ──────────────────────────────────────────────────
        _sec("Formato de saída")
        dpg.add_radio_button(
            tag="output_format",
            items=["Story 9:16 (Reels/Shorts)", "Original", "Ambos"],
            default_value="Story 9:16 (Reels/Shorts)",
            horizontal=True,
        )

        # ── Pasta de saída ────────────────────────────────────────────────────
        _sec("Pasta de saída")
        with dpg.group(horizontal=True):
            dpg.add_input_text(
                tag="output_dir",
                default_value="clipes_gerados",
                width=-205,
            )
            dpg.add_button(
                label="Procurar", width=92,
                callback=lambda: dpg.show_item("fd_output"),
            )
            dpg.add_button(
                label="Abrir pasta", width=100,
                callback=lambda: _reveal(dpg.get_value("output_dir")),
            )

        # ── Botões de ação ────────────────────────────────────────────────────
        dpg.add_spacer(height=12)
        with dpg.group(horizontal=True):
            dpg.add_button(
                tag=_BTN_RUN,
                label="  ▶  Executar  ",
                callback=_cb_run,
                width=160, height=38,
            )
            dpg.add_button(
                tag=_BTN_CANCEL,
                label="  ■  Parar gravação  ",
                callback=_cb_cancel,
                width=170, height=38,
                enabled=False,
            )

        # ── Log ───────────────────────────────────────────────────────────────
        _sec("Log de execução")
        with dpg.child_window(tag=_LOG, height=165, border=True, autosize_x=True):
            dpg.add_text("Aguardando execução...", color=(110, 110, 148))

        # ── Clipes gerados ────────────────────────────────────────────────────
        _sec("Clipes gerados")
        with dpg.child_window(tag=_CLIPS, height=185, border=True, autosize_x=True):
            dpg.add_text("Nenhum clipe ainda.", color=(110, 110, 148))


# ─── Entry point ──────────────────────────────────────────────────────────────

def run() -> None:
    _assets  = os.path.normpath(
        os.path.join(os.path.dirname(__file__), "..", "assets")
    )
    icon_png = os.path.join(_assets, "icon.png")
    icon_ico = os.path.join(_assets, "icon.ico")

    if not os.path.exists(icon_png):
        _generate_icon(icon_png)

    dpg.create_context()
    dpg.create_viewport(
        title="AutoClipper",
        width=860, height=960,
        min_width=700, min_height=620,
    )
    dpg.setup_dearpygui()

    _build_ui()
    _apply_theme()

    if os.path.exists(icon_ico):
        try:
            dpg.set_viewport_small_icon(icon_ico)
            dpg.set_viewport_large_icon(icon_ico)
        except Exception:
            pass

    dpg.set_primary_window("main_win", True)
    dpg.show_viewport()

    while dpg.is_dearpygui_running():
        _drain()
        dpg.render_dearpygui_frame()

    dpg.destroy_context()


if __name__ == "__main__":
    run()

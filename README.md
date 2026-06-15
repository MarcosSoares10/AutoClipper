# AutoClipper — editor automático de vídeo com detecção de pontos quentes

Sistema que analisa um vídeo do YouTube (já gravado ou live), encontra os
**pontos quentes** automaticamente e exporta clipes prontos em **tamanho
original** ou em **9:16** (formato de story/Reels/Shorts), sempre usando o
**centro do vídeo** como ponto de referência no recorte.

---

## Como funciona a detecção de pontos quentes

O "grande desafio" — saber onde estão os momentos quentes — é resolvido sem
precisar treinar nenhum modelo, e há **três perfis** de análise (`--profile`):

**`energy` (padrão) — fala, reação, plateia:** usa a **energia do áudio**
(RMS). Risadas, gritos, reações e picos de fala viram picos de energia.

**`music` — música (refrão, drop, virada):** energia pura só enxerga "volume",
e em música o momento marcante muitas vezes **não é o mais alto**. Esse perfil
usa **features espectrais** (FFT) e combina três sinais:
- *novidade espectral (flux)* — dispara em transições (build → drop, troca de
  seção), não no volume;
- *salto de graves* — assinatura do drop/batida entrando;
- *energia sustentada* — refrão/drop são trechos de energia alta e contínua.

  Resultado: o sistema prioriza o drop/refrão em vez de, por exemplo, um efeito
  alto e curto que apenas tem o maior volume.

**`mixed` — conteúdo misto (vlog com trechos de música):** combina energia +
novidade espectral.

**Modo `--split` (sem detecção):** ignora os detectores e fatia o vídeo (ou a
gravação da live) inteiro em clipes do tamanho configurado, um atrás do outro.
Útil quando você quer cortar tudo e revisar depois.

### Pipeline (qualquer perfil)
1. Calcula a curva de **saliência** conforme o perfil escolhido.
2. Limiar dinâmico = média + sensibilidade × desvio-padrão.
3. Acha as regiões acima do limiar e, em cada uma, o **pico** (referência do clipe).
4. Monta o clipe **centrado no pico** e encaixa as bordas no **silêncio**
   próximo (corte limpo). Opcional: encaixe em troca de cena (`--scenes`).
5. Pontua e remove sobreposições, devolvendo os melhores.

---

## Instalação

Requer **Python 3.9+** e **ffmpeg/ffprobe** instalados no sistema.

```bash
# 1) ffmpeg (escolha o seu SO)
sudo apt install ffmpeg          # Ubuntu/Debian
# brew install ffmpeg            # macOS
# Windows: baixe em https://ffmpeg.org e adicione ao PATH

# 2) dependências Python
pip install -r requirements.txt
```

---

## Uso (linha de comando)

```bash
# Arquivo local -> clipes 9:16 (padrão)
python -m autoclipper clip --input video.mp4 -o saida

# A partir de uma URL do YouTube, gerando ORIGINAL e 9:16
python -m autoclipper clip --url "https://youtu.be/XXXX" --mode both -o saida

# Mais sensível (gera mais clipes), no máximo 5, de ~20s cada
python -m autoclipper clip --input video.mp4 \
    --sensitivity 0.7 --max-clips 5 --clip-length 20

# Conteúdo musical (prioriza refrão/drop, não o trecho mais alto)
python -m autoclipper clip --input show.mp4 --profile music --mode vertical

# SEM detecção: fatiar o vídeo INTEIRO em clipes de 30s (todos)
python -m autoclipper clip --input video.mp4 --split --clip-length 30 --mode both

# Split com sobreposição de 5s (stride 25s) e no máximo 8 clipes
python -m autoclipper clip --input video.mp4 --split \
    --clip-length 30 --stride 25 --max-clips 8

# Refinar cortes usando troca de cena (mais lento)
python -m autoclipper clip --input video.mp4 --scenes

# Duração do recorte escolhida pelo usuário:
#   (a) EXATA — todo clipe com 15s cravados
python -m autoclipper clip --input video.mp4 --clip-length 15 --exact
#   (b) VARIÁVEL — mira 20s, mas pode ir de 10s a 40s para cortar no silêncio
python -m autoclipper clip --input video.mp4 \
    --clip-length 20 --min-length 10 --max-length 40
```

### Principais opções

| Opção | Padrão | O que faz |
|-------|--------|-----------|
| `--input` / `--url` | — | Arquivo local **ou** URL do YouTube (use um) |
| `-o, --output` | `clipes_gerados` | Pasta de saída |
| `--mode` | `vertical` | `original`, `vertical` (9:16) ou `both` |
| `--vertical-size` | `1080x1920` | Resolução do 9:16 |
| `--profile` | `energy` | `energy` (fala/reação), `music` (refrão/drop/virada), `mixed` (misto) |
| `--sensitivity` | `1.0` | Menor = mais clipes (mais sensível) |
| `--clip-length` | `30` | Duração-alvo de cada clipe (s) |
| `--split` | desligado | **Não detecta**: fatia o vídeo inteiro em clipes de `--clip-length` |
| `--stride` | = clip-length | Passo entre clipes no `--split` (menor = sobreposição) |
| `--min-length` | `8` | Duração mínima (s) — ignorado com `--exact` |
| `--max-length` | `90` | Duração máxima (s) — ignorado com `--exact` |
| `--exact` | desligado | Todo clipe com **duração exata** de `--clip-length` |
| `--max-clips` | `0` | Máximo de clipes (0 = 10 na detecção; **todos** no `--split`) |
| `--scenes` | desligado | Encaixa cortes em trocas de cena |

---

## Uso como biblioteca

```python
from autoclipper import process, AppConfig
from autoclipper.config import ExportConfig, HighlightConfig

cfg = AppConfig(
    output_dir="saida",
    export=ExportConfig(mode="both", vertical_size=(1080, 1920)),
    highlight=HighlightConfig(max_clips=5, sensitivity=0.8,
                              target_clip_seconds=25),
)

clips = process(input_path="video.mp4", config=cfg, on_progress=print)
for c in clips:
    print(c.path, c.mode, c.start, c.end)
```

---

## Live (detecção por áudio — sem chat)

A live usa o **mesmo motor** do `clip`: detecção (com `--profile`) **ou**
`--split`, tudo igual ao offline. Há dois modos de gravação:

**1) Uma vez (`--duration` ou até Ctrl+C):** grava e processa **uma única vez**
no final.
```bash
# grava até a live acabar OU Ctrl+C, depois gera os clipes
python -m autoclipper live --url "https://youtube.com/watch?v=XXXX" --mode both

# grava só os próximos 600s (10 min) e processa uma vez
python -m autoclipper live --url "https://youtube.com/watch?v=XXXX" --duration 600
```
> Atenção: `--duration 600` grava 10 min, **para** e processa esse trecho uma
> vez. **Não** é uma janela deslizante.

**2) Em blocos contínuos (`--chunk`):** processa **durante** a live, a cada N
segundos gravados, sem esperar terminar. Bom para ir publicando ao vivo.
```bash
# a cada 10 min, processa o bloco novo (detecção, perfil music)
python -m autoclipper live --url "..." --chunk 600 --profile music --mode vertical

# a cada 10 min, FATIA o bloco em clipes de 30s (split)
python -m autoclipper live --url "..." --chunk 600 --split --clip-length 30

# margem de 30s entre blocos, pra não cortar momentos na fronteira
python -m autoclipper live --url "..." --chunk 600 --chunk-overlap 30
```

A gravação fica em `saida/_live/`. Todas as opções de
duração/sensibilidade/perfil/split/formato do `clip` valem aqui também. Use
`--input arquivo.mp4` no lugar de `--url` para reprocessar uma live já baixada
(inclusive em blocos, com `--chunk`).

> **Chat (opcional, não obrigatório):** existe um detector extra por ritmo de
> mensagens em `autoclipper/live.py` (`chat_rate_spikes`). É totalmente
> opcional — o padrão é só áudio. Ignore se não quiser usar.

---

## Estrutura

```
autoclipper/
├── __init__.py        API pública (process, configs)
├── __main__.py        CLI (python -m autoclipper)
├── config.py          configurações (highlight, export, app)
├── ffmpeg_utils.py    checagem de deps + ffprobe + runner
├── audio.py           curva de energia do áudio (streaming)
├── spectral.py        features espectrais p/ música (flux, graves, drop)
├── scenes.py          detecção de troca de cena (opcional)
├── highlights.py      NÚCLEO: detecção de pontos quentes
├── reframe.py         filtro de crop central 9:16 / original
├── exporter.py        corta e renderiza os clipes
├── downloader.py      download do YouTube (yt-dlp)
└── live.py            gravação + picos de chat da live
requirements.txt
```

---

## Notas e limites

- A detecção por áudio funciona melhor em conteúdo com reações sonoras (gameplay,
  podcast, reaction, esportes). Para conteúdo monótono, baixe `--sensitivity`.
- Para lives muito longas, deixe a detecção de cena (`--scenes`) **desligada**:
  ela decodifica todos os frames e é lenta.
- O download do YouTube depende do `yt-dlp` e dos termos de uso da plataforma;
  use apenas com conteúdo que você tem direito de processar.

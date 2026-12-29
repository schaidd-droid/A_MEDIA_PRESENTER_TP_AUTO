# A Media Presenter TP — Auto

Teleprompter sincronizado com **transcrição automática** (Whisper): envie só o MP3
(ou WAV, OGG, FLAC, M4A), o programa transcreve, agrupa em linhas e rola
sincronizado com a música — seta lateral, destaque de linha, karaoke palavra a
palavra, edição manual, offset, espelho, fonte, exportar SRT/VTT/TXT/JSON,
gerar MP4 e modo Telão (fullscreen).

## Exportar MP4

Botão **🎬 Gerar MP4 1080p**: cria vídeo **1920×1080, 30 fps, H.264 + AAC**
com o **áudio original** e a letra rolando sincronizada (linha atual destacada,
karaoke palavra a palavra, seta lateral e barra de progresso). Mostra o
progresso em % e, ao terminar, baixa o arquivo `nome-da-musica_tp.mp4`
automaticamente — pronto para usar como vídeo depois (telão, YouTube, etc.).

## Executável (Windows / Mac)

Baixe o build em **Actions → Artifacts** do repositório, extraia e abra o
executável. Ele sobe o servidor local e **abre o navegador automaticamente**
em `http://127.0.0.1:8765` (se a porta estiver ocupada, usa a próxima livre).
Feche a janela do programa para encerrar. O ffmpeg já vai embutido.

- Windows: se o SmartScreen avisar, **Mais informações → Executar assim mesmo**.
- Mac: primeira abertura com **botão direito → Abrir** (Gatekeeper).

A primeira transcrição baixa o modelo Whisper `small` (alguns minutos);
depois fica em cache e funciona offline.

## Rodar pelo código

```bash
pip install -r requirements.txt
python app.py
```

## Atalhos

- **Espaço** — Play / Pause · **← →** — ±2s · **F** — Telão · **Esc** — sair
- **+ / -** — fonte · **M** — espelho · **K** — karaoke · **E** — editar

## Configuração (em `app.py`)

| Variável | Padrão | Significado |
|----------|--------|-------------|
| `WHISPER_MODEL_SIZE` | `"small"` | `base` (rápido) → `small` → `medium` → `large-v3` |
| `WHISPER_DEVICE` | `"cpu"` | `"cuda"` com GPU NVIDIA |
| `WHISPER_COMPUTE` | `"int8"` | `int8` (CPU) ou `float16` (GPU) |
| `MAX_CHARS_PER_LINE` | `48` | Tamanho aproximado das linhas |
| `PAUSE_THRESHOLD_S` | `0.55` | Silêncio (s) que força nova linha |

## v0.4.1

- MP4 final exportado sem o nome do programa no canto superior esquerdo (UI e logo mantidos).

## v0.4 — transcrição de música corrigida
- Sem filtro de voz (VAD) na 1ª passada: ele é feito para fala e apagava o
  canto com instrumentos (sobrava 1 palavra). Parâmetros de música:
  `condition_on_previous_text=False`, temperaturas de fallback, filtro de
  alucinação em trecho instrumental.
- Se vierem poucas palavras para o tamanho da música, tenta de novo
  automaticamente (VAD frouxo; no idioma Auto, português e inglês) e fica
  com a melhor. Aviso na tela + botão **↻ Transcrever de novo** (escolha o
  idioma da música no seletor — melhora muito).
- Transcrição em segundo plano com etapa, % e palavras encontradas.
- Painel **Letra completa** (todas as linhas, clique para ir até ela),
  botões grandes **▶ Play** e **🎬 Gerar MP4 1080p**, passos 1-2-3 no topo.

## Novidades v0.4
- A-/A+ fonte (tela e telão)
- Telão: escolher saída HDMI externo, blackout, desligar telão, Esc; moderador no notebook
- PDF bonito da letra transcrita
- Botão Desenvolvedor e Encerrar; executável sem tela preta (log em Documentos/A_Media_Presenter_TP_Auto)

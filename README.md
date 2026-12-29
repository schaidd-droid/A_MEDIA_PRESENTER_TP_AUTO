# A Media Presenter TP — Auto

Teleprompter sincronizado com **transcrição automática** (Whisper): envie só o MP3
(ou WAV, OGG, FLAC, M4A), o programa transcreve, agrupa em linhas e rola
sincronizado com a música — seta lateral, destaque de linha, karaoke palavra a
palavra, edição manual, offset, espelho, fonte, exportar SRT/VTT/TXT/PDF,
gerar MP4 e modo Telão (fullscreen).

## Exportar MP4

Botão **🎬 Gerar MP4 1080p**: cria vídeo **1920×1080, 30 fps, H.264 + AAC**
com o **áudio original** e a letra rolando sincronizada (linha atual destacada,
karaoke palavra a palavra, seta lateral e barra de progresso). Mostra o
uma **faixa de progresso bem visível, com a porcentagem bem grande** (e o
quadro atual/total) e, ao terminar, baixa o arquivo `nome-da-musica_tp.mp4`
automaticamente — pronto para usar como vídeo depois (telão, YouTube, etc.).

## Executável (Windows / Mac)

Baixe o build em **Actions → Artifacts** do repositório, extraia e abra o
executável. Ele sobe o servidor local e **abre o navegador automaticamente**
em `http://127.0.0.1:8765` (se a porta estiver ocupada, usa a próxima livre).
Feche a janela do programa para encerrar. O ffmpeg já vai embutido.

- Windows: se o SmartScreen avisar, **Mais informações → Executar assim mesmo**.
- Mac: primeira abertura com **botão direito → Abrir** (Gatekeeper).

A primeira transcrição baixa o modelo Whisper escolhido (a tela mostra os
MB baixados); depois fica em cache e funciona offline. O padrão é
**Equilibrada** (`small`, ~500 MB na 1ª vez). **Qualidade alta** (`medium`,
~1,5 GB) acerta mais em português, mas demora bem mais; **Rápida** (`base`)
é a mais leve. O programa abre direto no navegador, sem janela preta de
CMD/terminal (Windows e Mac); feche pelo botão **⏻ Encerrar**.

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

## v0.5 — transcrição em português bem melhor

Nenhuma transcrição de música é 100% (voz + instrumentos confundem
qualquer programa), mas a v0.5 ataca os erros tipo *basoura/barrendo*:

- **Qualidade configurável**: seletor **Qualidade alta (medium)** — modelo
  maior, recomendado — ou **Rápida (small)**; beam maior no modo qualidade.
- **Português (forçar)** no seletor de idioma para música em português.
- **Palavras da música**: digite palavras que aparecem na letra
  (ex.: *vassoura, varrendo*) e o programa é guiado por esse vocabulário.
- **Correção automática por dicionário PT**: palavra de baixa confiança
  parecida com palavra do dicionário é corrigida (*basoura→vassoura*,
  *barrendo→varrendo*, *coracao→coração*); nome próprio e inglês não são
  mexidos, e a lista de correções aparece na tela para conferir.
- **Editor fácil**: duplo clique numa linha da letra abre a correção nela;
  **Trocar em toda a letra** substitui a palavra errada de uma vez;
  **Salvar e gerar MP4/PDF** regera já corrigido (karaoke acompanha).

## v0.4.2

- Faixa de progresso da confecção/geração do MP4 bem visível, com a
  porcentagem bem grande, barra grossa animada e quadro atual/total;
  fica verde em 100% quando o vídeo está pronto.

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

## v0.6 — auditoria: fluido, estável, sem tela preta

- **PDF corrigido**: música com acento no nome do arquivo fazia o download
  falhar em silêncio (erro 500). Agora baixa com o nome certo e qualquer
  erro aparece na tela.
- **Sem JSON**: exportações são SRT / VTT / TXT / PDF / MP4.
- **Sem tela preta**: subprocessos (ffmpeg) com `CREATE_NO_WINDOW` no
  Windows + executável `--windowed --noconsole` (Windows e Mac).
- **Mais rápido**: padrão Equilibrada (small) em vez de medium, modelo
  pré-carregado em segundo plano com progresso de download em MB, import
  preguiçoso (navegador abre rápido), threads de CPU, menos re-tentativas
  de transcrição, upload com % de envio, uma transcrição por vez.
- **Estável**: instância única (abrir de novo só mostra a janela que já
  está aberta), encerramento limpo pelo botão ⏻ Encerrar, erros visíveis,
  limite de 250 MB por arquivo, log em Documentos/A_Media_Presenter_TP_Auto.

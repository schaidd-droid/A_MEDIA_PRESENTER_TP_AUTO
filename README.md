# A Media Presenter TP — Auto

Teleprompter sincronizado com **transcrição automática** (Whisper): envie só o MP3
(ou WAV, OGG, FLAC, M4A), o programa transcreve, agrupa em linhas e rola
sincronizado com a música — seta lateral, destaque de linha, karaoke palavra a
palavra, edição manual, offset, espelho, fonte, exportar TXT/PDF,
gerar MP4 e modo Telão (fullscreen).

## Exportar MP4

Botão **🎬 Gerar MP4 1080p**: cria vídeo **1920×1080, 30 fps, H.264 + AAC**
com o **áudio original** e a letra rolando sincronizada (linha atual destacada,
karaoke palavra a palavra, seta lateral e barra de progresso). Mostra o
uma **faixa de progresso bem visível, com a porcentagem bem grande** (e o
quadro atual/total), **fixa no rodapé** junto da barra de Play. Ao terminar,
o arquivo `nome-da-musica_tp.mp4` fica salvo em
**Documentos/A_Media_Presenter_TP_Auto/Videos** — a tela mostra o caminho
completo, com botões **📂 Abrir pasta** e **▶ Abrir vídeo**.

## Executável (Windows / Mac)

Baixe o build em **Actions → Artifacts** do repositório, extraia e abra o
executável. É um **programa desktop offline, em janela própria maximizada**
(como os outros A Media) — **sem navegador e sem endereço/URL** para digitar.
Por dentro ele usa um servidor interno invisível em porta aleatória; nada
disso aparece na tela. Fechar a janela encerra o programa. O ffmpeg já vai
embutido. Como a janela usa Chromium embutido (para o telão HDMI funcionar
igual no Windows e no Mac), o executável é maior que o das versões
anteriores.

- Windows: se o SmartScreen avisar, **Mais informações → Executar assim mesmo**.
- Mac: primeira abertura com **botão direito → Abrir** (Gatekeeper).

A primeira transcrição baixa o modelo Whisper escolhido (a tela mostra os
MB baixados); depois fica em cache e funciona offline. O padrão é
**Equilibrada** (`small`, ~500 MB na 1ª vez). **Qualidade alta** (`medium`,
~1,5 GB) acerta mais em português, mas demora bem mais; **Rápida** (`base`)
é a mais leve. O programa abre na própria janela, sem tela preta de CMD/terminal
(Windows e Mac); feche a janela ou use o botão **⏻ Encerrar**.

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
- **Sem JSON**: exportações são TXT / PDF / MP4.
- **Sem tela preta**: subprocessos (ffmpeg) com `CREATE_NO_WINDOW` no
  Windows + executável `--windowed --noconsole` (Windows e Mac).
- **Mais rápido**: padrão Equilibrada (small) em vez de medium, modelo
  pré-carregado em segundo plano com progresso de download em MB, import
  preguiçoso (a janela abre rápido), threads de CPU, menos re-tentativas
  de transcrição, upload com % de envio, uma transcrição por vez.
- **Estável**: instância única (abrir de novo só mostra a janela que já
  está aberta), encerramento limpo pelo botão ⏻ Encerrar, erros visíveis,
  limite de 250 MB por arquivo, log em Documentos/A_Media_Presenter_TP_Auto.

## v0.7 — programa desktop offline, barras fixas, sem SRT/VTT

- **Janela própria (PySide6 + QWebEngine/Chromium embutido)**, maximizada,
  com logo/ícone, sem navegador e sem URL visível. Servidor interno
  invisível em porta aleatória; fechar a janela encerra tudo. Instância
  única: abrir de novo traz a janela existente para a frente. Ajustes
  (idioma, qualidade, vocabulário, fonte) salvos em arquivo local.
- **Telão HDMI nativo**: o programa enumera as telas (notebook/HDMI) sem
  pedir permissão de navegador e abre a janela do telão na tela escolhida,
  em fullscreen; moderador continua na janela principal. Blackout,
  Desligar telão e Esc continuam.
- **Barra de Play e barra de gerar MP4 fixas no rodapé**, sempre visíveis
  (desabilitadas até carregar a música); só o preview/letra se movimenta.
- **MP4 salvo em pasta clara**: Documentos/A_Media_Presenter_TP_Auto/Videos,
  com caminho completo na tela e botões Abrir pasta / Abrir vídeo.
- **SRT/VTT removidos** (botões, endpoints e manual): sem uso no fluxo do
  programa. Continuam TXT, PDF e MP4.
- Tecnologia embarcada auditada: Whisper local + ffmpeg embutido continuam;
  saiu o navegador externo. O executável cresce por embutir o Chromium —
  é o preço de telão/comportamento iguais no Windows e no Mac.


## v0.8 — rolagem mais suave e centro somente branco

Sugestões do Luiz Pedroni, aplicadas igual na janela principal, no telão
e no MP4 gerado:

- **Movimento mais suave**: a letra desliza continuamente até a próxima
  linha (curva sem tranco no início/fim), em vez de pular quando a linha
  troca. O telão acompanha quadro a quadro entre as sincronizações.
- **Sem cor de fundo no centro**: saiu o fundo verde atrás da linha
  atual. A linha do centro fica **somente branca** (maior e em negrito),
  as vizinhas em cinza claro e as já cantadas mais apagadas.
- **Karaoke legível só em branco**: palavra que vem apagada, já cantada
  branca suave e palavra ativa branca pura, em negrito e sublinhada.

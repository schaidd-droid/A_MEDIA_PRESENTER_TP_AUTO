#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
A Media Presenter TP — Auto (v0.8)
Teleprompter sincronizado com transcrição automática + ferramentas.

Funcionalidades:
  • Transcrição automática (Whisper) só com o MP3
  • Linhas de teleprompter agrupadas por ritmo/pausas
  • Rolagem sincronizada + seta lateral
  • Linha do centro somente branca, sem cor de fundo; karaoke legível
  • Rolagem contínua e suave (UI, telão e MP4)
  • Edição manual de texto e tempos
  • Offset global, velocidade de reprodução
  • Espelho, tamanho da fonte
  • Exportar TXT e PDF da letra (legendas removidas na v0.7: sem uso no fluxo)
  • Gerar vídeo MP4 1920x1080 (H.264/AAC) com áudio original e letra sincronizada
  • Seek, atalhos de teclado
  • Modo Telão (fullscreen)
"""

from __future__ import annotations

import difflib
import shutil
import re
import unicodedata
import os
import subprocess
import socket
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, UploadFile, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, FileResponse, Response, JSONResponse
from PIL import Image, ImageDraw, ImageFont
# numpy/faster_whisper são pesados: import preguiçoso p/ o navegador abrir
# rápido na inicialização (antes a tela demorava a aparecer).

def _setup_ffmpeg() -> str:
    """Usa ffmpeg embutido (imageio-ffmpeg) p/ áudio e MP4, sem instalar nada."""
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.exists(exe):
            os.environ["FFMPEG_BINARY"] = exe
            return exe
    except Exception:
        pass
    return "ffmpeg"

FFMPEG_EXE = _setup_ffmpeg()

def _no_window_kwargs() -> dict:
    """Windows: NUNCA abrir console (CMD/PowerShell preto) p/ subprocesso.
    Num exe --windowed, um filho console (ffmpeg) ganha janela própria se
    não passarmos CREATE_NO_WINDOW — era a tela preta que o Alan via."""
    if sys.platform.startswith("win"):
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}

def _content_disposition(filename: str) -> str:
    """Download com nome acentuado sem quebrar (RFC 5987).
    v0.5: filename="Música_letra.pdf" -> header inválido -> erro 500 e o
    PDF 'não era gerado' (silencioso na tela)."""
    from urllib.parse import quote
    ascii_name = unicodedata.normalize("NFKD", filename).encode(
        "ascii", "ignore").decode().replace('"', "").strip() or "letra.pdf"
    return (f'attachment; filename="{ascii_name}"; '
            f"filename*=UTF-8''{quote(filename)}")

def _resource(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / name

# ---------------------------------------------------------------------------
# Configuração
# ---------------------------------------------------------------------------
APP_NAME = "A Media Presenter TP — Auto"
VERSION = "0.8"

WHISPER_MODEL_SIZE = "small"  # padrão equilibrado (v0.6)
WHISPER_DEVICE = "cpu"
WHISPER_COMPUTE = "int8"
# v0.6: padrão EQUILIBRADO (small) — o medium como padrão deixava tudo
# lento (download ~1,5 GB + transcrição pesada no notebook). Qualidade
# alta (medium) continua disponível p/ quem quiser, sabendo que demora.
QUALITY_PROFILES = {
    "equilibrada": {"model": "small", "beam_size": 5, "best_of": 5,
                    "label": "Equilibrada (small)"},
    "qualidade": {"model": "medium", "beam_size": 5, "best_of": 5,
                  "label": "Qualidade alta (medium)"},
    "rapida": {"model": "base", "beam_size": 3, "best_of": 3,
               "label": "Rápida (base)"},
}
DEFAULT_QUALITY = "equilibrada"
_MODEL_MB = {"base": 150, "small": 500, "medium": 1500}
MAX_UPLOAD_BYTES = 250 * 1024 * 1024

def _quality_profile(quality):
    return QUALITY_PROFILES.get((quality or "").strip().lower(),
                                QUALITY_PROFILES[DEFAULT_QUALITY])

MAX_CHARS_PER_LINE = 48
PAUSE_THRESHOLD_S = 0.55
MIN_WORDS_PER_LINE = 2

UPLOAD_DIR = Path(tempfile.gettempdir()) / "tp_auto_uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
VIDEO_DIR = UPLOAD_DIR / "videos"
VIDEO_DIR.mkdir(parents=True, exist_ok=True)
# v0.7: MP4 final salvo em pasta clara e fixa (nada de download perdido):
# Documentos/A_Media_Presenter_TP_Auto/Videos — caminho mostrado na tela
OUTPUT_VIDEO_DIR = Path(os.environ.get("TP_AUTO_VIDEO_DIR") or
                        Path.home() / "Documents" / "A_Media_Presenter_TP_Auto" / "Videos")

app = FastAPI(title=APP_NAME, version=VERSION)
JOBS: dict[str, dict[str, Any]] = {}
VIDEO_JOBS: dict[str, dict[str, Any]] = {}
_video_lock = threading.Lock()
_models: dict = {}
_model_lock = threading.Lock()
_transcribe_lock = threading.Lock()  # 1 transcrição por vez (CPU não briga)
MODEL_STATUS = {"state": "idle", "model": None, "detail": "", "mb": 0}
# v0.7 desktop: ajustes salvos em arquivo (a porta interna é aleatória e
# invisível; o armazenamento do navegador mudaria a cada abertura e perderia idioma/fonte)
SETTINGS_FILE = Path.home() / "Documents" / "A_Media_Presenter_TP_Auto" / "settings.json"
_SETTINGS_KEYS = {"tpLang", "tpQualityV6", "tpVocab", "tpFontScale"}
def _load_settings() -> dict:
    try:
        d = __import__("json").loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return {k: d[k] for k in _SETTINGS_KEYS if k in d}
    except Exception:
        return {}
def _save_settings(patch: dict) -> dict:
    cur = _load_settings()
    for k, v in (patch or {}).items():
        if k in _SETTINGS_KEYS:
            cur[k] = v
    try:
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(__import__("json").dumps(cur, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return cur
# telas/telão nativos (preenchidos pela janela desktop Qt; None = navegador dev)
_DESKTOP_SCREENS = None
_TELAO_CMD = {"action": None, "screen": None}
_TELAO_OPEN = {"open": False}

def _model_cache_mb(size: str) -> float:
    try:
        base = Path(os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface")
        d = base / "hub" / f"models--Systran--faster-whisper-{size}"
        return sum(f.stat().st_size for f in d.rglob("*") if f.is_file()) / 1e6
    except Exception:
        return 0.0

def get_model(model_size: str | None = None, progress_cb=None):
    size = model_size or WHISPER_MODEL_SIZE
    with _model_lock:
        if size not in _models:
            from faster_whisper import WhisperModel  # import preguiçoso
            total = _MODEL_MB.get(size, 500)
            cached = _model_cache_mb(size)
            downloading = cached < total * 0.8
            MODEL_STATUS.update(state="downloading" if downloading else "loading",
                                model=size, mb=round(cached))
            stop = threading.Event()
            def _watch():
                t0 = time.time()
                while not stop.wait(1.0):
                    mb = _model_cache_mb(size)
                    MODEL_STATUS.update(mb=round(mb))
                    if progress_cb:
                        if downloading:
                            pct = min(95, int(100 * mb / total)) if total else 0
                            progress_cb(f"Baixando o modelo de transcrição "
                                        f"({mb:.0f} de ~{total} MB — só na 1ª vez)…",
                                        max(1, pct // 4), 0)
                        else:
                            progress_cb(f"Carregando o modelo de transcrição… "
                                        f"({int(time.time()-t0)}s)", 2, 0)
            threading.Thread(target=_watch, daemon=True).start()
            try:
                threads = max(2, min(8, os.cpu_count() or 4))
                _models[size] = WhisperModel(
                    size, device=WHISPER_DEVICE, compute_type=WHISPER_COMPUTE,
                    cpu_threads=threads, num_workers=1)
            finally:
                stop.set()
            MODEL_STATUS.update(state="ready", model=size,
                                mb=round(_model_cache_mb(size)))
        return _models[size]

def preload_model():
    """Pré-carrega o modelo equilibrado em segundo plano ao abrir."""
    try:
        get_model(QUALITY_PROFILES[DEFAULT_QUALITY]["model"])
    except Exception as e:
        MODEL_STATUS.update(state="error", detail=str(e)[:200])


# ---------------------------------------------------------------------------
# Transcrição + agrupamento
# ---------------------------------------------------------------------------
def _load_audio_16k(path: str):
    """Decodifica p/ float32 mono 16 kHz com o ffmpeg embutido.

    NÃO usa faster_whisper.decode_audio (PyAV): faster-whisper 1.2.1 passa
    metadata_errors= ao av.open(), argumento removido no PyAV 19 — a
    transcrição quebrava com TypeError em build novo. Passando o array
    pronto ao transcribe(), o caminho PyAV nunca é acionado.
    """
    import numpy as np
    try:
        proc = subprocess.run(
            [FFMPEG_EXE, "-v", "error", "-i", path,
             "-f", "f32le", "-ac", "1", "-ar", "16000", "-"],
            capture_output=True, timeout=180, **_no_window_kwargs(),
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("O áudio demorou demais para ser lido (arquivo muito grande ou danificado?).")
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(
            "Não consegui decodificar o áudio: "
            + proc.stderr.decode("utf-8", "ignore")[-300:]
        )
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def _segment_words(seg):
    out=[]
    for w in (seg.words or []):
        word=(w.word or "").strip()
        if word:
            out.append({"word":word,"start":round(float(w.start),3),
                        "end":round(max(float(w.end),float(w.start)+0.05),3),
                        "prob":round(float(getattr(w,"probability",0) or 0),3)})
    return out


# ---------------------------------------------------------------------------
# v0.5: correção pós-transcrição por dicionário PT + vocabulário guiado
# ---------------------------------------------------------------------------
# Palavras comuns de letra de música em português (com acento). A correção
# só troca palavra de BAIXA confiança que não está no dicionário por uma
# palavra muito parecida (ex.: basoura->vassoura, barrendo->varrendo).
# Nome próprio (maiúscula no meio da frase) e inglês comum nunca são
# mexidos. Não é perfeito: a lista de correções aparece na tela p/ conferir.
_PT_WORDS = """
amor coração alma vida sonho sonhos noite dia manhã tarde céu terra mar rio
lua sol estrela estrelas vento chuva fogo água flor flores jardim caminho
estrada casa rua cidade campo praia onda ondas areia pedra pedras montanha
vassoura varrendo varrer vassouras limpeza poeira chão porta janela parede
quarto sala cozinha banheiro mesa cadeira cama roupa sapato chapéu vestido
cabelo olhos boca rosto mão mãos braço corpo sangue lágrima lágrimas sorriso
beijo abraço saudade lembrança memória tempo momento hora horas ano anos
mundo gente homem mulher menino menina criança mãe pai filho filha irmão
irmã amigo amiga amigos povo senhor senhora deus anjo santo igreja fé
esperança verdade mentira liberdade paz guerra luta força coragem medo dor
alegria tristeza felicidade paixão desejo vontade sorte destino história
canção música violão guitarra piano bateria tambor dança festa carnaval
samba forró sertanejo rock blues jazz festa noite balada bar cerveja vinho
café comida feijão arroz carne peixe fruta maçã banana laranja limão
cantar canta cantando cantou dançar dança dançando amar ama amando amou
querer quero querendo olhar olha olhando viu ver vendo ouvir ouve ouvindo
falar fala falando falou dizer diz dizendo disse pensar pensa pensando
sentir sente sentindo chorar chora chorando sorrir sorri sorrindo rir
andar anda andando correr corre correndo chegar chega chegando sair sai
saindo entrar entra entrando voltar volta voltando ficar fica ficando
passar passa passando levar leva levando trazer traz trazendo deixar deixa
pegando pegar pega dar dando deu fazer faz fazendo fez saber sabe sabendo
conhecer conhece conhecer viver vive vivendo morrer morre morrendo nascer
nasce crescer cresce trabalhar trabalha brincar brinca jogar joga estudar
dormir dorme dormindo acordar acorda sonhar sonha lembrar lembra esquecer
esquece esperar espera encontrar encontra procurar procura perder perde
ganhar ganha vencer vence lutar luta sofrer sofre doer dói curar cura
abrir abre abrindo fechar fecha fechando começar começa terminar termina
continuar continua parar para parando seguir segue seguindo subir sobe
descer desce cair cai caindo levantar levanta sentar senta deitar deita
beber bebe bebendo comer come comendo cozinhar lavar lava lavando limpar
limpa limpando arrumar arruma guardar guarda mostrar mostra esconder
esconde contar conta contando escrever escreve escrevendo ler lendo
bonito bonita lindo linda grande pequeno pequeno nova novo velho velha
jovem forte fraco alto alta baixo baixa longo longa curto curta cheio
vazia vazio quente frio fria doce amargo claro clara escuro escura
branco branca preto preta vermelho vermelha azul verde amarelo amarela
rosa roxo dourado prateado feliz triste sozinho sozinha junto junta longe
perto dentro fora cima baixo frente trás lado meio começo fim sempre
nunca jamais hoje ontem amanhã agora depois antes já ainda também muito
pouco mais menos bem mal assim aqui ali lá onde quando como porque por
que quem qual quanto quanta todos todas tudo nada alguém ninguém outro
outra outros outras mesmo mesma cada qualquer algum alguma nenhum nenhuma
meu minha seu sua nosso nossa dele dela deles delas comigo contigo
você vocês nós eles elas ele ela eu tu me te se nos lhe lhes isso isto
aquilo esse essa este esta aquele aquela esses essas estes estas
sou é são era eram foi foram seja sendo estou está estão estava estavam
tenho tem têm tinha tinham tive teve vou vai vão ia iam fui foram
posso pode podem podia quero quer querem queria faço faz fazem fazia
digo diz dizem dizia vejo vê veem via sei sabe sabem sabia
coraçãozinho amorzinho benzinho querida querido queridos saudadezinha
sertão caipira viola sanfona zabumba triângulo forrozeiro vaqueiro boiada
cavalo boi vaca galinha passarinho pássaro borboleta abelha formiga
cachorro gato peixe cobra leão tigre elefante macaco urso lobo raposa
árvore folha folhas galho raiz semente fruto frutos campo mato floresta
riozinho cachoeira lagoa poço ponte barco navio trem carro ônibus avião
bicicleta moto caminhão estrada trilho estação aeroporto porto
dinheiro trabalho emprego patrão salário conta banco loja mercado feira
preço barato caro comprar vende vender compra pagando pagar deve devendo
escola livro caderno lápis caneta papel prova aula professor aluno lição
número letra palavra frase texto história desenho pintura foto filme
telefone celular computador televisão rádio jornal revista carta mensagem
aniversário casamento batizado formatura natal ano novo páscoa festa
presente bolo vela velas balão balões música dançando cantando tocando
gente boa noite bom dia boa tarde obrigado obrigada desculpa por favor
tchau adeus olá oi ei ah oh eh hum la laia laiá refrão verso estrofe
"""
PT_DICTIONARY = sorted(set(_PT_WORDS.split()))
_PT_SET = set(PT_DICTIONARY)
# inglês comum: nunca "corrigir" para português
_EN_COMMON = set("""the and you your yours love heart night day baby girl boy
man woman world life time way home back down out over under again never
always forever together apart blackbird singing dead broken wings learn
fly eyes see waiting moment arise holy light dark sun moon star stars
river road town city blue red green white black good bad happy sad
free freedom dream dreams soul mind body hand hands face eyes smile
kiss hold feel feeling lonely tonight tomorrow yesterday morning
beautiful wonderful amazing little big small long short high low
come comes coming go goes going gone take takes taking get gets make
makes know knows think thinks want wants need needs look looks looking
say says said tell tells told sing sings singing song songs music dance
dancing play playing rock roll blues jazz king queen prince princess
angel devil heaven hell god lord jesus christ mary john paul george
ringo lennon mccartney beatles""".split())

def _norm_word(w):
    return unicodedata.normalize("NFKD", w.lower()).encode(
        "ascii", "ignore").decode()

_PT_NORM = {}
for _w in PT_DICTIONARY:
    _PT_NORM.setdefault(_norm_word(_w), _w)
_PT_NORM_LIST = sorted(_PT_NORM)

def correct_pt_words(words):
    """Corrige confusões de som (b/v, s/ss...) via dicionário PT.
    Devolve (palavras, correções[{de,para}]). Conservador de propósito."""
    corrections = []
    prev_end_punct = True  # início: maiúscula pode ser só começo de frase
    for w in words:
        raw = w["word"]
        core = raw.strip(".,!?;:…\"'()[]")
        low = core.lower()
        sentence_start = prev_end_punct
        prev_end_punct = raw.rstrip().endswith((".", "!", "?", "…"))
        if len(core) < 4 or not core.isalpha():
            continue
        if low in _PT_SET or low in _EN_COMMON:
            continue
        # nome próprio: maiúscula fora do começo da frase -> não mexe
        if core[:1].isupper() and not sentence_start:
            continue
        prob = w.get("prob")
        if prob and prob >= 0.85:   # modelo confiante: respeita
            continue
        norm = _norm_word(core)
        if norm in _PT_NORM:        # só faltava acento: coracao->coração
            fixed = _PT_NORM[norm]
        else:
            close = difflib.get_close_matches(norm, _PT_NORM_LIST, n=2,
                                              cutoff=0.78)
            if not close:
                continue
            best = close[0]
            ratio = difflib.SequenceMatcher(None, norm, best).ratio()
            # b/v e s/z são a confusão clássica do canto em PT
            phonetic = norm[:1] in "bv" and best[:1] in "bv" or \
                norm[:1] in "sz" and best[:1] in "sz"
            if ratio < 0.80 and not (phonetic and ratio >= 0.78):
                continue
            if len(close) > 1:      # empate: não arrisca
                r2 = difflib.SequenceMatcher(None, norm, close[1]).ratio()
                if ratio - r2 < 0.03:
                    continue
            fixed = _PT_NORM[best]
        if core[:1].isupper():
            fixed = fixed[:1].upper() + fixed[1:]
        if fixed != core:
            w["word"] = raw.replace(core, fixed, 1)
            corrections.append({"de": core, "para": fixed})
    return words, corrections

def build_initial_prompt(language, vocab=""):
    """Guia o Whisper: idioma + palavras que o Alan sabe que aparecem."""
    vocab = ", ".join(re.split(r"[,;\n]+", vocab or "")).strip(" ,")
    vocab = re.sub(r"\s+", " ", vocab)[:400]
    if language == "pt":
        base = ("Letra de música em português brasileiro, cantada com "
                "clareza e boa dicção.")
    elif language == "en":
        base = "Song lyrics in English, sung clearly."
    else:
        base = ""
    if vocab:
        base = (base + " Palavras da música: " + vocab + ".").strip()
    return base or None

def _run_whisper(model,audio,language,vad,progress_cb,stage,quality=None,vocab=""):
    """Uma passada do Whisper com parâmetros p/ MÚSICA (canto+instrumentos)."""
    prof=_quality_profile(quality)
    kw=dict(language=language,word_timestamps=True,
            beam_size=prof["beam_size"],best_of=prof["best_of"],
            initial_prompt=build_initial_prompt(language,vocab),
            temperature=[0.0,0.2,0.4],  # menos re-tentativas = mais rápido
            condition_on_previous_text=False,   # evita loop/alucinação em refrão
            compression_ratio_threshold=2.4,log_prob_threshold=-1.0,
            no_speech_threshold=0.6,hallucination_silence_threshold=2.0)
    if vad:
        kw.update(vad_filter=True,vad_parameters=dict(
            threshold=0.25,min_speech_duration_ms=100,
            min_silence_duration_ms=500,speech_pad_ms=400))
    else:
        kw.update(vad_filter=False)
    segments,info=model.transcribe(audio,**kw)
    words=[];parts=[];dur=float(info.duration or 0) or (len(audio)/16000.0)
    prev_text="";prev_end=-9.0
    for seg in segments:  # gerador: progresso real pelo tempo já processado
        text=(seg.text or "").strip()
        # descarta alucinação típica de trecho instrumental
        if text and float(getattr(seg,"no_speech_prob",0) or 0)>0.85 \
           and float(getattr(seg,"avg_logprob",0) or 0)<-0.8:
            continue
        if text and text.lower()==prev_text and float(seg.start)-prev_end<0.8:
            continue  # repetição colada = loop, não refrão
        sw=_segment_words(seg)
        if sw:
            words.extend(sw);parts.append(text)
            prev_text=text.lower();prev_end=float(seg.end)
        if progress_cb and dur>0:
            progress_cb(stage,min(99,int(100*float(seg.end)/dur)),len(words))
    return words," ".join(parts).strip(),info

def _quality(words,duration):
    if not words or not duration: return 0.0
    span=max(0.0,words[-1]["end"]-words[0]["start"])
    return len(words)/max(duration,1.0) + 0.5*(span/duration)

def transcribe_audio(path: str, language: str | None = None, progress_cb=None,
                     quality: str | None = None, vocab: str = "") -> dict:
    """Música primeiro SEM VAD: o VAD (feito p/ fala) apaga canto com
    instrumentos e sobra 1 palavra (caso real: só 'You' numa música de
    2:40). Se vier pouca palavra, tenta VAD frouxo e, no Auto, pt/en."""
    prof=_quality_profile(quality)
    if progress_cb: progress_cb(
        f"Preparando o modelo {prof['label']}…",0,0)
    model=get_model(prof["model"], progress_cb=progress_cb)
    if progress_cb: progress_cb("Preparando áudio…",2,0)
    audio=_load_audio_16k(path)
    peak=float(abs(audio).max()) if len(audio) else 0.0
    if 0.01<peak<0.9: audio=(audio*(0.95/peak)).astype("float32")  # voz baixa
    duration=len(audio)/16000.0
    attempts=[]
    def attempt(lang,vad,label):
        if progress_cb: progress_cb(label,3,0)
        w,t,info=_run_whisper(model,audio,lang,vad,progress_cb,label,quality=quality,vocab=vocab)
        attempts.append({"modo":label,"palavras":len(w),
                         "idioma":getattr(info,"language",lang)})
        return w,t,info
    words,text,info=attempt(language,False,"Transcrevendo a música…")
    # canto costuma ter >0,35 palavra/s; abaixo disso algo foi apagado
    poor=len(words)<max(15,duration*0.35)
    if poor:
        w2,t2,i2=attempt(language,True,"Poucas palavras — tentando de novo (filtro de voz frouxo)…")
        if _quality(w2,duration)>_quality(words,duration): words,text,info=w2,t2,i2
    if len(words)<max(15,duration*0.35) and not language:
        # no máximo UMA tentativa extra de idioma (antes eram até 4 passadas
        # completas = minutos a mais sem avisar)
        lang = "en" if getattr(info,"language",None)=="pt" else "pt"
        w2,t2,i2=attempt(lang,False,f"Poucas palavras — tentando em {'português' if lang=='pt' else 'inglês'}…")
        if _quality(w2,duration)>_quality(words,duration): words,text,info=w2,t2,i2
    # v0.5: correção por dicionário só em português (forçado ou detectado)
    corrections=[]
    eff_lang=language or getattr(info,"language",None)
    if eff_lang=="pt":
        words,corrections=correct_pt_words(words)
        if corrections:
            text=" ".join(w["word"] for w in words)
    lines=group_words_into_lines(words)
    warning=None
    if len(words)<15:
        warning=("⚠️ Pouquíssimas palavras reconhecidas. Escolha o idioma da "
                 "música no seletor (Português/English) e clique em "
                 "“Transcrever de novo”. Se a voz estiver muito baixa ou "
                 "só houver instrumental, o Whisper não tem o que transcrever.")
    elif len(words)<duration*0.35:
        warning=("⚠️ Poucas palavras para o tamanho da música — confira se o "
                 "idioma escolhido está certo ou transcreva de novo.")
    return {"text":text,"language":getattr(info,"language",language),
            "language_probability":round(float(getattr(info,"language_probability",0) or 0),3),
            "duration":round(duration,3),"words":words,"lines":lines,
            "warning":warning,"attempts":attempts,
            "corrections":corrections,"quality":quality or DEFAULT_QUALITY,
            "model":prof["model"]}


def group_words_into_lines(
    words: list[dict],
    max_chars: int = MAX_CHARS_PER_LINE,
    pause_s: float = PAUSE_THRESHOLD_S,
) -> list[dict]:
    if not words:
        return []

    lines: list[dict] = []
    current: list[dict] = []
    current_chars = 0

    def flush():
        nonlocal current, current_chars
        if not current:
            return
        text = " ".join(w["word"] for w in current).strip()
        text = " ".join(text.split())
        if text:
            lines.append({
                "text": text,
                "start": current[0]["start"],
                "end": current[-1]["end"],
                "words": list(current),
            })
        current = []
        current_chars = 0

    for w in words:
        word = w["word"]
        gap = (w["start"] - current[-1]["end"]) if current else 0.0

        if current and gap >= pause_s:
            flush()

        if current and (w["end"] - current[0]["start"]) > 7.0:
            flush()
        tentative = current_chars + 1 + len(word)
        if current and tentative > max_chars:
            flush()

        current.append(w)
        current_chars = sum(len(x["word"]) for x in current) + max(0, len(current) - 1)

        if word.endswith((".", "!", "?")) and len(current) >= MIN_WORDS_PER_LINE:
            flush()

    flush()

    if len(lines) > 1:
        merged: list[dict] = []
        for ln in lines:
            if (
                merged
                and len(ln["text"].split()) < MIN_WORDS_PER_LINE
                and (ln["start"] - merged[-1]["end"]) < 1.2
                and (len(merged[-1]["text"]) + 1 + len(ln["text"])) <= max_chars + 12
            ):
                prev = merged[-1]
                prev["text"] = prev["text"] + " " + ln["text"]
                prev["end"] = ln["end"]
                prev["words"] = prev.get("words", []) + ln.get("words", [])
            else:
                merged.append(ln)
        lines = merged

    return lines



# ---------------------------------------------------------------------------
# Rotas API
# ---------------------------------------------------------------------------
@app.get("/logo.png")
def logo():
    path = _resource("a_media_presenter_tp_logo.png")
    if not path.exists():
        raise HTTPException(404, "Logo não encontrado")
    return FileResponse(path, media_type="image/png")


@app.get("/", response_class=HTMLResponse)
def index():
    import json as _json
    return HTML_PAGE.replace("__TP_SETTINGS_JSON__",
                             _json.dumps(_load_settings(), ensure_ascii=False))

@app.post("/api/settings")
async def save_settings(payload: dict):
    return {"ok": True, "settings": _save_settings(payload)}

@app.get("/api/screens")
def screens():
    if _DESKTOP_SCREENS is None:
        return {"desktop": False, "screens": []}
    return {"desktop": True, "screens": _DESKTOP_SCREENS}

@app.post("/api/telao/open")
async def telao_open(payload: dict):
    _TELAO_CMD.update(action="open", screen=payload.get("screen"))
    return {"ok": True}

@app.post("/api/telao/close")
def telao_close():
    _TELAO_CMD.update(action="close", screen=None)
    return {"ok": True}

@app.get("/api/telao/state")
def telao_state():
    return {"open": bool(_TELAO_OPEN.get("open"))}

@app.get("/api/health")
def health():
    return {"ok": True, "app": APP_NAME, "version": VERSION}

@app.get("/api/model/status")
def model_status():
    return MODEL_STATUS

@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception):
    # erro sempre visível na tela (nada de falha silenciosa)
    import traceback; traceback.print_exc()
    return JSONResponse(status_code=500,
                        content={"detail": f"Erro interno: {exc}"})


def _transcribe_job(job_id: str, analyze_path: str, language, max_chars, pause_s, quality=None, vocab=""):
    job=JOBS[job_id]; t0=time.time()
    def cb(stage,pct,nwords):
        job.update(status="transcribing",stage=stage,progress=pct,
                   words_found=nwords,elapsed=round(time.time()-t0,1))
    try:
        if not _transcribe_lock.acquire(blocking=False):
            cb("Outra transcrição em andamento — aguardando a vez…",0,0)
            _transcribe_lock.acquire()
        try:
            result=transcribe_audio(analyze_path,language=language or None,progress_cb=cb,quality=quality,vocab=vocab)
        finally:
            _transcribe_lock.release()
        result["lines"]=group_words_into_lines(result["words"],max_chars=max_chars,pause_s=pause_s)
        job.update(result=result,status="done",stage="Pronto",progress=100,
                   elapsed=round(time.time()-t0,1))
    except Exception as e:
        job.update(status="error",stage="Erro na transcrição",error=str(e),
                   elapsed=round(time.time()-t0,1))

def _job_payload(job_id: str) -> dict:
    job=JOBS[job_id]; r=job.get("result") or {}
    return {"job_id":job_id,"filename":job["filename"],
            "status":job.get("status","done"),"stage":job.get("stage",""),
            "progress":job.get("progress",100 if r else 0),
            "words_found":job.get("words_found",len(r.get("words") or [])),
            "elapsed":job.get("elapsed"),"error":job.get("error"),
            "language":r.get("language"),
            "language_probability":r.get("language_probability"),
            "duration":r.get("duration"),
            "line_count":len(r.get("lines") or []),
            "word_count":len(r.get("words") or []),
            "lines":r.get("lines") or [],"words":r.get("words") or [],
            "text":r.get("text",""),"warning":r.get("warning"),
            "attempts":r.get("attempts") or [],
            "corrections":r.get("corrections") or [],
            "quality":r.get("quality") or job.get("quality"),
            "model":r.get("model")}

@app.post("/api/upload")
async def upload(
    file: UploadFile = File(...),
    language: str | None = Query(None),
    quality: str | None = Query(None),
    vocab: str = Query(""),
    max_chars: int = Query(48, ge=20, le=120),
    pause_s: float = Query(0.55, ge=0.15, le=2.0),
):
    if not file.filename:
        raise HTTPException(400, "Arquivo sem nome")
    ext = Path(file.filename).suffix.lower()
    if ext not in {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".webm"}:
        raise HTTPException(400, f"Formato não suportado: {ext}")
    job_id = str(uuid.uuid4())[:12]
    save_path = UPLOAD_DIR / f"{job_id}{ext}"
    total = 0
    try:
        with open(save_path, "wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "Arquivo grande demais (máx. 250 MB).")
                out.write(chunk)
    except HTTPException:
        save_path.unlink(missing_ok=True)
        raise
    if total < 1000:
        save_path.unlink(missing_ok=True)
        raise HTTPException(400, "Arquivo muito pequeno ou inválido")
    # limpa jobs antigos p/ não acumular memória/arquivos
    while len(JOBS) > 20:
        old_id, old = next(iter(JOBS.items()))
        Path(old.get("audio_path","")).unlink(missing_ok=True)
        JOBS.pop(old_id, None)
    JOBS[job_id] = {"audio_path": str(save_path), "audio_ext": ext,
                    "result": None, "filename": file.filename,
                    "max_chars": max_chars, "pause_s": pause_s,
                    "language": language, "quality": quality, "vocab": vocab,
                    "status": "transcribing", "stage": "Recebendo a música…",
                    "progress": 0, "words_found": 0, "error": None}
    # transcrição em segundo plano: a tela mostra etapa/%/tempo (antes a
    # requisição ficava bloqueada minutos e a tela parecia estática)
    threading.Thread(target=_transcribe_job,
                     args=(job_id, str(save_path), language, max_chars, pause_s, quality, vocab),
                     daemon=True).start()
    return _job_payload(job_id)

@app.get("/api/job/{job_id}/status")
def job_status(job_id: str):
    if job_id not in JOBS:
        raise HTTPException(404, "Job não encontrado")
    return _job_payload(job_id)

@app.post("/api/job/{job_id}/retranscribe")
async def retranscribe(job_id: str, payload: dict | None = None):
    job=JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Job não encontrado")
    if job.get("status")=="transcribing":
        return _job_payload(job_id)
    language=(payload or {}).get("language") or None
    quality=(payload or {}).get("quality") or job.get("quality")
    vocab=(payload or {}).get("vocab")
    if vocab is None: vocab=job.get("vocab","")
    job.update(language=language,quality=quality,vocab=vocab)
    job.update(status="transcribing",stage="Transcrevendo de novo…",
               progress=0,words_found=0,error=None)
    threading.Thread(target=_transcribe_job,
                     args=(job_id, job["audio_path"], language,
                           job.get("max_chars",48), job.get("pause_s",0.55),
                           quality, vocab),
                     daemon=True).start()
    return _job_payload(job_id)


def _ready_job(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Job não encontrado")
    if not job.get("result"):
        raise HTTPException(409, "A transcrição ainda não terminou — aguarde e tente de novo.")
    return job

@app.get("/api/audio/{job_id}")
def get_audio(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Job não encontrado")
    path = job["audio_path"]
    if not os.path.exists(path):
        raise HTTPException(404, "Áudio não encontrado")
    media = {
        ".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg",
        ".flac": "audio/flac", ".m4a": "audio/mp4", ".aac": "audio/aac",
        ".webm": "audio/webm",
    }.get(job["audio_ext"], "application/octet-stream")
    return FileResponse(path, media_type=media, filename=job["filename"])


@app.get("/api/job/{job_id}")
def get_job(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Job não encontrado")
    if not job.get("result"):
        return _job_payload(job_id)
    r = job["result"]
    return {
        "job_id": job_id,
        "filename": job["filename"],
        "language": r["language"],
        "duration": r["duration"],
        "lines": r["lines"],
        "words": r["words"],
        "text": r["text"],
    }


@app.put("/api/job/{job_id}/lines")
async def update_lines(job_id: str, payload: dict):
    job = _ready_job(job_id)
    lines = payload.get("lines")
    if not isinstance(lines, list):
        raise HTTPException(400, "lines deve ser uma lista")
    clean = []
    for ln in lines:
        if not isinstance(ln, dict) or "text" not in ln:
            continue
        text=str(ln["text"]).strip()
        start=round(float(ln.get("start", 0)), 3)
        end=round(float(ln.get("end", start + 1.5)), 3)
        if end<=start: end=start+1.5
        old_words=ln.get("words") or []
        if " ".join(w.get("word","") for w in old_words).strip()==text and old_words:
            words=old_words
        else:  # texto corrigido: redistribui os tempos pelas palavras novas
            parts=text.split(); step=(end-start)/max(len(parts),1)
            words=[{"word":w,"start":round(start+i*step,3),
                    "end":round(start+(i+1)*step,3)} for i,w in enumerate(parts)]
        clean.append({"text":text,"start":start,"end":end,"words":words})
    job["result"]["lines"] = clean
    job["result"]["text"] = " ".join(l["text"] for l in clean)
    return {"ok": True, "line_count": len(clean), "lines": clean}


@app.post("/api/job/{job_id}/regroup")
async def regroup(job_id: str, payload: dict | None = None):
    job = _ready_job(job_id)
    payload = payload or {}
    max_chars = int(payload.get("max_chars", job.get("max_chars", 48)))
    pause_s = float(payload.get("pause_s", job.get("pause_s", 0.55)))
    words = job["result"].get("words") or []
    lines = group_words_into_lines(words, max_chars=max_chars, pause_s=pause_s)
    job["result"]["lines"] = lines
    job["max_chars"] = max_chars
    job["pause_s"] = pause_s
    return {"ok": True, "lines": lines, "line_count": len(lines)}


@app.post("/api/job/{job_id}/offset")
async def apply_offset(job_id: str, payload: dict):
    job = _ready_job(job_id)
    delta = float(payload.get("delta", 0))
    for ln in job["result"]["lines"]:
        ln["start"] = max(0.0, round(ln["start"] + delta, 3))
        ln["end"] = max(ln["start"] + 0.1, round(ln.get("end", ln["start"] + 1) + delta, 3))
        for w in ln.get("words") or []:
            w["start"] = max(0.0, round(w["start"] + delta, 3))
            w["end"] = max(w["start"] + 0.05, round(w["end"] + delta, 3))
    for w in job["result"].get("words") or []:
        w["start"] = max(0.0, round(w["start"] + delta, 3))
        w["end"] = max(w["start"] + 0.05, round(w["end"] + delta, 3))
    return {"ok": True, "lines": job["result"]["lines"]}


@app.get("/api/export/{job_id}/txt")
def export_txt(job_id: str):
    job = _ready_job(job_id)
    text = job["result"].get("text") or "\n".join(l["text"] for l in job["result"]["lines"])
    return Response(
        content=text,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": _content_disposition(f"{Path(job['filename']).stem}.txt")},
    )



def _make_pdf(job) -> bytes:
    """PDF bonito da transcrição: capa azul-preta, faixa teal, letra+tempos."""
    from io import BytesIO
    W,H=595,842; pages=[]; r=job["result"]; lines=r.get("lines") or []
    def fonts():
        bold,reg=_video_fonts(1.0); return bold,reg
    bold,reg=fonts()
    def new_page(first=False):
        img=Image.new("RGB",(W,H),(10,13,19)); d=ImageDraw.Draw(img)
        d.rectangle([0,0,14,H],fill=(0,224,198)); d.rectangle([14,0,W,54],fill=(13,20,32))
        d.text((36,18),"SCHAID TECH",font=bold(20),fill=(0,224,198))
        d.text((W-36,20),"A Media Presenter TP — Auto",font=reg(15),fill=(201,209,217),anchor="ra")
        return img,d
    img,d=new_page(True); y=92
    try:
        logo=Image.open(_resource("a_media_presenter_tp_logo.png")).convert("RGBA")
        logo.thumbnail((300,150)); img.paste(logo,((W-logo.width)//2,y),logo); y+=logo.height+18
    except Exception: pass
    title=Path(job["filename"]).stem
    d.text((W//2,y),title,font=_fit_font(d,title,bold,34,W-90),fill=(255,255,255),anchor="ma"); y+=52
    d.text((W//2,y),"Letra transcrita automaticamente",font=reg(19),fill=(240,136,62),anchor="ma"); y+=34
    dur=r.get("duration") or 0
    meta=f"{len(lines)} linhas · idioma {r.get('language') or '?'} · {int(dur//60):02d}:{dur%60:04.1f}"
    d.text((W//2,y),meta,font=reg(16),fill=(139,148,158),anchor="ma"); y+=46
    d.rounded_rectangle([36,y,W-36,y+2],radius=1,fill=(0,224,198)); y+=26
    if not lines:
        d.text((W//2,y+20),"Nenhuma linha reconhecida nesta música.",font=reg(20),fill=(230,237,243),anchor="ma"); y+=60
    for ln in lines:
        # quebra texto
        words=str(ln["text"]).split(); rows=[]; cur=""
        for w in words:
            t=(cur+" "+w).strip()
            if d.textlength(t,font=reg(20))>W-170 and cur: rows.append(cur);cur=w
            else: cur=t
        if cur: rows.append(cur)
        need=max(30,len(rows)*27)+10
        if y+need>H-56:
            pages.append(img); img,d=new_page(); y=84
        st=float(ln.get("start",0)); ts=f"{int(st//60):02d}:{st%60:04.1f}"
        d.rounded_rectangle([36,y,112,y+26],radius=7,fill=(18,60,58))
        d.text((74,y+4),ts,font=bold(15),fill=(0,224,198),anchor="ma")
        for row in rows:
            d.text((128,y),row,font=reg(20),fill=(230,237,243)); y+=27
        y+=10
    d.text((W//2,H-38),"Alan Hércules Alves Ferreira · instagram.com/alan.coruja",font=reg(14),fill=(139,148,158),anchor="ma")
    pages.append(img)
    buf=BytesIO(); pages[0].save(buf,"PDF",save_all=True,append_images=pages[1:],resolution=150)
    return buf.getvalue()

@app.get("/api/export/{job_id}/pdf")
def export_pdf(job_id: str):
    job=_ready_job(job_id)
    try:
        data=_make_pdf(job)
    except Exception as e:
        raise HTTPException(500, f"Não consegui gerar o PDF: {e}")
    if not data.startswith(b"%PDF"):
        raise HTTPException(500, "Não consegui gerar o PDF (arquivo inválido).")
    return Response(content=data,media_type="application/pdf",
      headers={"Content-Disposition":_content_disposition(f"{Path(job['filename']).stem}_letra.pdf")})

@app.get("/telao",response_class=HTMLResponse)
def telao_page(): return TELA0_PAGE

_server = None
@app.post("/api/shutdown")
def shutdown():
    def _stop():
        if _server is not None:
            _server.should_exit = True
        threading.Timer(3.0, lambda: os._exit(0)).start()
    threading.Timer(0.3, _stop).start()
    return {"ok": True}

def _video_fonts(scale: float):
    paths=[("C:/Windows/Fonts/arialbd.ttf","C:/Windows/Fonts/arial.ttf"),
      ("/System/Library/Fonts/Supplemental/Arial Bold.ttf","/System/Library/Fonts/Supplemental/Arial.ttf"),
      ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf","/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")]
    for bold,reg in paths:
        try:
            ImageFont.truetype(bold,20); ImageFont.truetype(reg,20)
            return (lambda sz,b=bold: ImageFont.truetype(b,max(10,int(sz*scale))),
                    lambda sz,r=reg: ImageFont.truetype(r,max(10,int(sz*scale))))
        except Exception: continue
    return (lambda sz: ImageFont.load_default(), lambda sz: ImageFont.load_default())

def _fit_font(draw,text,maker,size,max_w):
    while size>20:
        f=maker(size); b=draw.textbbox((0,0),text,font=f)
        if b[2]-b[0]<=max_w: return f
        size-=4
    return maker(size)

def _smootherstep(x: float) -> float:
    """Curva 0→1 com velocidade zero nas pontas (sem tranco no início/fim)."""
    x = max(0.0, min(1.0, float(x)))
    return x * x * x * (x * (x * 6.0 - 15.0) + 10.0)

def _scroll_fraction(lines: list[dict], t: float) -> tuple[int, float]:
    """Posição fracionária da rolagem no instante t.

    A linha atual fica parada no centro no começo e desliza continuamente
    até a próxima, chegando exatamente quando ela começa. Em intervalos
    longos, o deslize é limitado aos últimos 1,4 s; em linhas curtas, usa
    a maior parte do intervalo. A mesma regra vale para UI, telão e MP4.
    """
    if not lines:
        return 0, 0.0
    cur = 0
    for i, ln in enumerate(lines):
        if float(ln.get("start", 0)) <= t:
            cur = i
        else:
            break
    if cur + 1 >= len(lines):
        return cur, float(cur)
    start = float(lines[cur].get("start", 0))
    nxt = float(lines[cur + 1].get("start", start))
    interval = max(0.05, nxt - start)
    glide = min(1.4, max(0.28, interval * 0.78))
    glide_start = nxt - glide
    if t <= glide_start:
        return cur, float(cur)
    return cur, cur + _smootherstep((t - glide_start) / glide)

def _render_video(job_id: str, width: int, height: int, fps: int) -> None:
    st=VIDEO_JOBS[job_id]
    try:
        job=JOBS[job_id]; r=job["result"]; lines=sorted(r["lines"],key=lambda x:float(x["start"]))
        duration=max(0.1,float(r.get("duration") or (lines[-1]["end"] if lines else 30)))
        out_path=VIDEO_DIR/f"{job_id}.mp4"; tmp_path=VIDEO_DIR/f"{job_id}.tmp.mp4"
        scale=height/1080.0; bold,reg=_video_fonts(scale)
        total=max(1,int(round(duration*fps)))
        cmd=[FFMPEG_EXE,"-v","error","-y","-f","rawvideo","-pix_fmt","rgb24","-s",f"{width}x{height}",
             "-r",str(fps),"-i","-","-i",job["audio_path"],
             "-map","0:v:0","-map","1:a:0","-c:v","libx264","-profile:v","high","-level","4.1",
             "-preset","veryfast","-crf","18","-pix_fmt","yuv420p","-r",str(fps),
             "-c:a","aac","-b:a","192k","-ar","48000","-ac","2",
             "-af","aresample=48000,apad","-t",f"{duration:.3f}",
             "-movflags","+faststart",str(tmp_path)]
        err_file=open(VIDEO_DIR/f"{job_id}.ffmpeg.log","wb")
        proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,
                              stderr=err_file,**_no_window_kwargs())
        spacing=int(118*scale); cx=width//2; cy=height//2
        for f in range(total):
            t=f/fps
            # v0.8: rolagem contínua (mesma curva da UI/telão), sem salto
            cur, frac = _scroll_fraction(lines, t)
            img=Image.new("RGB",(width,height),(10,12,18)); draw=ImageDraw.Draw(img)
            # MP4 final limpo: sem nome do programa no canto superior esquerdo
            # seta lateral
            ay=cy; draw.polygon([(int(38*scale),ay-int(24*scale)),(int(38*scale),ay+int(24*scale)),(int(82*scale),ay)],fill=(240,136,62))
            for i,ln in enumerate(lines):
                y=cy+(i-frac)*spacing
                if y<-spacing or y>height+spacing: continue
                text=str(ln["text"]); is_cur=(i==cur)
                # v0.8: centro somente branco, SEM retângulo/cor de fundo.
                # Tamanho e brilho variam continuamente com a distância do
                # centro, para não haver "pulo" quando a linha troca.
                proximity=max(0.0,1.0-abs(i-frac))
                size=int(round(44+20*proximity))
                shade=int(round(92+163*(proximity**0.72)))
                fnt=_fit_font(draw,text,bold if proximity>0.45 else reg,size,width-int(260*scale))
                words=ln.get("words") or []
                if is_cur and words:
                    widths=[]
                    for w in words:
                        b=draw.textbbox((0,0),str(w["word"])+" ",font=fnt); widths.append(b[2]-b[0])
                    x=cx-sum(widths)//2
                    for w,ww in zip(words,widths):
                        done=t>=float(w.get("start",0)); active=float(w.get("start",0))<=t<float(w.get("end",0))
                        # karaoke só em tons de branco: próxima apagada,
                        # já cantada branca suave, ativa branca pura sublinhada
                        col=(255,255,255) if active else ((232,232,232) if done else (150,150,150))
                        draw.text((x,y),str(w["word"]),font=fnt,fill=col,anchor="lm")
                        if active:
                            bbox=draw.textbbox((x,y),str(w["word"]),font=fnt,anchor="lm")
                            uy=min(height-8,bbox[3]+int(8*scale))
                            draw.line([(bbox[0],uy),(bbox[2],uy)],fill=(255,255,255),width=max(2,int(4*scale)))
                        x+=ww
                else:
                    draw.text((cx,y),text,font=fnt,fill=(shade,shade,shade),anchor="mm")
            bar_y=height-int(42*scale)
            draw.rounded_rectangle([int(60*scale),bar_y,width-int(60*scale),bar_y+int(12*scale)],radius=6,fill=(40,45,55))
            bw=int((t/duration)*(width-int(120*scale)))
            if bw>0: draw.rounded_rectangle([int(60*scale),bar_y,int(60*scale)+bw,bar_y+int(12*scale)],radius=6,fill=(46,160,67))
            try: proc.stdin.write(img.tobytes())
            except BrokenPipeError: break
            if f%max(1,fps//2)==0 or f==total-1:
                st.update(progress=round(100*(f+1)/total,1),frame=f+1,total_frames=total)
        try: proc.stdin.close()
        except Exception: pass
        try:
            rc=proc.wait(timeout=120)
        except subprocess.TimeoutExpired:
            proc.kill(); rc=-1
        err_file.close()
        err=(VIDEO_DIR/f"{job_id}.ffmpeg.log").read_text("utf-8","ignore")[-2000:]
        if rc!=0 or not tmp_path.exists() or tmp_path.stat().st_size==0:
            raise RuntimeError("ffmpeg: "+(err.strip().splitlines()[-1] if err.strip() else "falha desconhecida"))
        tmp_path.replace(out_path)
        filename=f"{Path(job['filename']).stem}_tp.mp4"
        OUTPUT_VIDEO_DIR.mkdir(parents=True,exist_ok=True)
        final_path=OUTPUT_VIDEO_DIR/filename
        shutil.copy2(out_path,final_path)
        st.update(status="done",progress=100.0,url=f"/api/video/{job_id}",
                  filename=filename,size=final_path.stat().st_size,
                  path=str(final_path),folder=str(OUTPUT_VIDEO_DIR))
    except Exception as e:
        st.update(status="error",error=str(e))

@app.post("/api/job/{job_id}/video")
async def generate_video(job_id: str, payload: dict | None = None):
    job=_ready_job(job_id)
    if not job["result"].get("lines"): raise HTTPException(400,"Sem linhas para renderizar")
    if not os.path.exists(job["audio_path"]): raise HTTPException(400,"Áudio original não encontrado")
    payload=payload or {}
    width=int(payload.get("width",1920)); height=int(payload.get("height",1080)); fps=int(payload.get("fps",30))
    width=max(320,min(3840,width//2*2)); height=max(240,min(2160,height//2*2)); fps=max(10,min(60,fps))
    with _video_lock:
        cur=VIDEO_JOBS.get(job_id)
        if cur and cur.get("status")=="rendering": return cur
        VIDEO_JOBS[job_id]={"status":"rendering","progress":0.0,"width":width,"height":height,"fps":fps,
                            "folder":str(OUTPUT_VIDEO_DIR)}
        threading.Thread(target=_render_video,args=(job_id,width,height,fps),daemon=True).start()
        return VIDEO_JOBS[job_id]

@app.get("/api/job/{job_id}/video/status")
def video_status(job_id: str):
    st=VIDEO_JOBS.get(job_id)
    if not st: raise HTTPException(404,"Vídeo ainda não solicitado")
    return st

def _open_path(path: Path):
    """Abre pasta/arquivo no gerenciador do sistema, sem console."""
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # noqa: S606 - caminho gerado pelo programa
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)], **_no_window_kwargs())
    else:
        subprocess.Popen(["xdg-open", str(path)], **_no_window_kwargs())

@app.post("/api/job/{job_id}/video/open-folder")
def video_open_folder(job_id: str):
    st = VIDEO_JOBS.get(job_id) or {}
    folder = Path(st.get("folder") or OUTPUT_VIDEO_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    _open_path(folder)
    return {"ok": True, "folder": str(folder)}

@app.post("/api/job/{job_id}/video/open-file")
def video_open_file(job_id: str):
    st = VIDEO_JOBS.get(job_id) or {}
    path = Path(st.get("path") or "")
    if st.get("status") != "done" or not path.exists():
        raise HTTPException(404, "Vídeo ainda não gerado")
    _open_path(path)
    return {"ok": True, "path": str(path)}

@app.get("/api/video/{job_id}")
def get_video(job_id: str):
    path=VIDEO_DIR/f"{job_id}.mp4"
    if not path.exists(): raise HTTPException(404,"Vídeo ainda não gerado")
    job=JOBS.get(job_id)
    name=f"{Path(job['filename']).stem}_tp.mp4" if job else f"{job_id}.mp4"
    return FileResponse(path,media_type="video/mp4",filename=name)


# ---------------------------------------------------------------------------
# Interface HTML
# ---------------------------------------------------------------------------
TELA0_PAGE = r"""<!DOCTYPE html><html lang="pt-BR"><head><meta charset="UTF-8"><title>Telão — A Media Presenter TP</title>
<style>:root{--font-scale:1}body{margin:0;background:#05070a;color:#8b949e;font-family:"Segoe UI",system-ui,sans-serif;overflow:hidden}
#wrap{height:100vh;display:flex;align-items:center}#arrow{width:70px;text-align:center;font-size:2.6rem;color:#f0883e}
#scroll{flex:1;overflow:hidden;height:100vh;mask-image:linear-gradient(to bottom,transparent,black 15%,black 85%,transparent)}
#content{padding:45vh 30px;will-change:transform}.line{font-size:calc(2.45rem*var(--font-scale));line-height:1.5;text-align:center;padding:8px;border-radius:8px;transition:color .35s ease,opacity .35s ease,transform .5s cubic-bezier(.22,.61,.36,1)}
.line.near{color:#c9d1d9}.line.current{color:#fff;background:transparent;font-weight:700;transform:scale(1.1)}
.line.past{color:#6e7681}.line.current .kw{color:rgba(255,255,255,.48);transition:color .18s ease}.line.current .kw.done{color:rgba(255,255,255,.9)}
.line.current .kw.on{color:#fff;font-weight:800;text-decoration:underline;text-underline-offset:.14em;text-decoration-thickness:.055em}
#black{position:fixed;inset:0;background:#000;display:none;z-index:9}
body.mirror .line{transform:scaleX(-1)}body.mirror .line.current{transform:scale(-1.1,1.1)}
#hint{position:fixed;bottom:14px;left:0;right:0;text-align:center;color:#484f58;font-size:.9rem}</style></head>
<body><div id="black"></div><div id="wrap"><div id="arrow">▶</div><div id="scroll"><div id="content"><div class="line current">Aguardando o moderador…</div></div></div></div>
<div id="hint">Clique aqui para tela cheia · Esc sai do fullscreen</div>
<script>
let lines=[],karaoke=false,playing=false,rate=1,baseTime=0,baseStamp=performance.now(),scrollY=null,lastFrame=performance.now(),mirror=false;
const bc=new BroadcastChannel("tp-auto-telao");
function esc(s){return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;")}
function smootherstep(x){x=Math.max(0,Math.min(1,x));return x*x*x*(x*(x*6-15)+10)}
function scrollFraction(t){if(!lines.length)return[0,0];let idx=0;lines.forEach((l,i)=>{if(l.start<=t)idx=i});
 if(idx+1>=lines.length)return[idx,idx];const start=lines[idx].start,nxt=lines[idx+1].start,interval=Math.max(.05,nxt-start);
 const glide=Math.min(1.4,Math.max(.28,interval*.78)),glideStart=nxt-glide;
 return[idx,t<=glideStart?idx:idx+smootherstep((t-glideStart)/glide)];}
function render(){const c=document.getElementById("content");c.innerHTML=lines.map(ln=>
 '<div class="line">'+(karaoke&&ln.words&&ln.words.length?ln.words.map(w=>'<span class="kw" data-ws="'+w.start+'" data-we="'+w.end+'">'+esc(w.word)+'</span>').join(" "):esc(ln.text))+'</div>').join("");scrollY=null;}
function show(t,now,snap){if(!lines.length)return;const pos=scrollFraction(t),idx=pos[0],frac=pos[1],els=document.querySelectorAll(".line");
 els.forEach((el,i)=>{el.className="line"+(i===idx?" current":Math.abs(i-idx)===1?" near":i<idx?" past":"");
  el.querySelectorAll(".kw").forEach(sp=>{const ws=+sp.dataset.ws,we=+sp.dataset.we;
   sp.classList.toggle("on",t>=ws&&t<we+.05);sp.classList.toggle("done",t>=we+.05);});});
 const a=els[idx],b=els[Math.min(idx+1,els.length-1)];if(!a||!b)return;
 const centerA=a.offsetTop+a.offsetHeight/2,centerB=b.offsetTop+b.offsetHeight/2;
 const target=centerA+(centerB-centerA)*(frac-idx)-innerHeight/2;
 const dt=Math.min(.05,Math.max(.001,(now-lastFrame)/1000));lastFrame=now;
 if(snap||scrollY===null||Math.abs(target-scrollY)>innerHeight*1.5)scrollY=target;
 else scrollY+=(target-scrollY)*(1-Math.exp(-dt/.09));
 document.body.classList.toggle("mirror",mirror);
 document.getElementById("content").style.transform=(mirror?"scaleX(-1) ":"")+"translateY("+(-scrollY)+"px)";}
function frame(now){const t=baseTime+(playing?(now-baseStamp)/1000*rate:0);show(t,now,!playing);requestAnimationFrame(frame)}
requestAnimationFrame(frame);
bc.onmessage=e=>{const d=e.data;if(!d||d.type!=="state")return;
 const changed=(d.lines!==undefined)||d.karaoke!==karaoke;
 if(d.lines!==undefined)lines=d.lines||[];karaoke=d.karaoke;playing=!!d.playing;rate=d.rate||1;mirror=!!d.mirror;
 baseTime=d.time||0;baseStamp=performance.now();document.documentElement.style.setProperty("--font-scale",d.fontScale||1);
 document.getElementById("black").style.display=d.blackout?"block":"none";
 if(changed)render();show(baseTime,performance.now(),!playing);};
bc.postMessage({type:"hello"});
document.body.addEventListener("click",()=>{if(!document.fullscreenElement)document.documentElement.requestFullscreen().catch(()=>{})});
document.addEventListener("keydown",e=>{if(e.code==="Escape"&&document.fullscreenElement)document.exitFullscreen();});
</script></body></html>"""

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>A Media Presenter TP — Auto</title>
<style>
  :root {
    --bg: #0d1117; --panel: #161b22; --border: #30363d; --text: #e6edf3;
    --dim: #8b949e; --accent: #238636; --accent2: #2ea043; --current: #3fb950;
    --highlight: #58a6ff; --arrow: #f0883e; --danger: #da3633; --word: #d2a8ff; --font-scale: 1;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
    background: var(--bg); color: var(--text); height: 100dvh; overflow: hidden;
    display: flex; flex-direction: column;
  }
  header {
    background: var(--panel); border-bottom: 1px solid var(--border);
    padding: 10px 18px; display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  }
  header h1 { font-size: 1.05rem; color: var(--highlight); font-weight: 700; }
  header .sub { color: var(--dim); font-size: 0.78rem; }
  .controls { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-left: auto; }
  button, .btn, label.btn {
    background: #21262d; color: var(--text); border: 1px solid var(--border);
    border-radius: 6px; padding: 6px 11px; font-size: 0.82rem; cursor: pointer;
    transition: background .12s, border-color .12s; white-space: nowrap;
  }
  button:hover, .btn:hover, label.btn:hover { background: #30363d; border-color: #8b949e; }
  button.primary, label.btn.primary { background: var(--accent); border-color: var(--accent); font-weight: 600; }
  button.primary:hover, label.btn.primary:hover { background: var(--accent2); }
  button:disabled { opacity: 0.4; cursor: not-allowed; }
  #fileInput { display: none; }
  select, input[type="number"] {
    background: var(--bg); color: var(--text); border: 1px solid var(--border);
    border-radius: 4px; padding: 4px 6px; font-size: 0.8rem;
  }
  .status {
    padding: 6px 18px; background: var(--panel); border-bottom: 1px solid var(--border);
    font-size: 0.8rem; color: var(--dim);
  }
  .status strong { color: var(--text); }
  main { flex: 1; min-height: 0; display: flex; flex-direction: column; position: relative; overflow: hidden; }
  .toolbar {
    background: var(--panel); border-bottom: 1px solid var(--border);
    padding: 8px 18px; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; flex-shrink: 0;
  }
  .toolbar.visible { display: flex; }
  .toolbar .group {
    display: flex; align-items: center; gap: 4px;
    padding-right: 10px; border-right: 1px solid var(--border);
  }
  .toolbar .group:last-child { border-right: none; }
  .toolbar label { font-size: 0.75rem; color: var(--dim); }
  .player {
    background: var(--panel); border-bottom: 1px solid var(--border);
    padding: 10px 18px; display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  }
  .player.visible { display: flex; }
  .player audio { display: none; }
  .time { font-family: Consolas, monospace; font-size: 0.9rem; min-width: 130px; }
  .seek { flex: 1; min-width: 100px; accent-color: var(--accent); }
  .speed-label { font-size: 0.75rem; color: var(--dim); }
  .tp-wrap {
    flex: 1; display: none; position: relative; overflow: hidden; background: #05070a;
  }
  .tp-wrap.visible { display: flex; }
  .arrow-col {
    width: 52px; display: flex; align-items: center; justify-content: center;
    flex-shrink: 0; z-index: 2;
    background: linear-gradient(90deg, #0a0e14, transparent);
  }
  .arrow {
    font-size: 1.8rem; color: var(--arrow); opacity: 0;
    transition: opacity .2s; text-shadow: 0 0 10px rgba(240,136,62,.45);
  }
  .arrow.visible { opacity: 1; }
  .tp-scroll {
    flex: 1; overflow: hidden; position: relative;
    mask-image: linear-gradient(to bottom, transparent 0%, black 15%, black 85%, transparent 100%);
    -webkit-mask-image: linear-gradient(to bottom, transparent 0%, black 15%, black 85%, transparent 100%);
  }
  .tp-content {
    position: absolute; left: 0; right: 24px; top: 0;
    padding: 42vh 16px; will-change: transform; /* v0.8: movimento interpolado no rAF, sem salto */
  }
  .line {
    font-size: calc(1.85rem * var(--font-scale)); line-height: 1.5; padding: 8px 14px; margin: 3px 0;
    border-radius: 8px; color: var(--dim); background: transparent;
    transition: color .35s ease, opacity .35s ease, transform .5s cubic-bezier(.22,.61,.36,1);
    text-align: center; cursor: default;
  }
  .line.near { color: #c9d1d9; }
  .line.current {
    /* v0.8 (sugestão do Luiz): centro somente branco, sem cor de fundo */
    color: #fff; background: transparent; font-weight: 700; transform: scale(1.1);
  }
  .line.past { color: #6e7681; }
  .line.current .kw { color: rgba(255,255,255,.48); transition: color .18s ease; }
  .line.current .kw.done { color: rgba(255,255,255,.9); }
  .line.current .kw.on {
    color: #fff; font-weight: 800; text-decoration: underline;
    text-underline-offset: .14em; text-decoration-thickness: .055em;
  }
  .edit-panel {
    display: none; width: 340px; background: var(--panel);
    border-left: 1px solid var(--border); flex-direction: column;
    overflow: hidden; flex-shrink: 0;
  }
  .edit-panel.visible { display: flex; }
  .edit-panel h3 {
    padding: 10px 14px; font-size: 0.9rem; border-bottom: 1px solid var(--border);
    color: var(--highlight);
  }
  .edit-list { flex: 1; overflow-y: auto; padding: 8px; }
  .edit-row {
    background: var(--bg); border: 1px solid var(--border); border-radius: 6px;
    padding: 8px; margin-bottom: 6px; font-size: 0.8rem;
  }
  .edit-row.active { border-color: var(--current); }
  .edit-row input[type="text"] {
    width: 100%; background: #0d1117; color: var(--text);
    border: 1px solid var(--border); border-radius: 4px; padding: 4px 6px; margin-top: 4px;
  }
  .edit-row .times { display: flex; gap: 6px; margin-top: 4px; align-items: center; }
  .edit-row .times input { width: 70px; }
  .edit-actions { padding: 8px; border-top: 1px solid var(--border); display: flex; gap: 6px; flex-wrap: wrap; }
  .empty {
    flex: 1; display: flex; flex-direction: column; align-items: center;
    justify-content: center; gap: 14px; color: var(--dim); padding: 40px; text-align: center;
  }
  .empty h2 { color: var(--text); font-weight: 600; }
  .spinner {
    width: 40px; height: 40px; border: 3px solid var(--border);
    border-top-color: var(--highlight); border-radius: 50%;
    animation: spin .8s linear infinite;
  }
  @keyframes spin { to { transform: rotate(360deg); } }
  .hint { font-size: 0.88rem; max-width: 460px; line-height: 1.5; }
  .features {
    text-align: left; font-size: 0.82rem; color: var(--dim);
    max-width: 480px; line-height: 1.6; margin-top: 8px;
  }
  .features li { margin: 2px 0; }
  body.fs header, body.fs .status, body.fs .toolbar, body.fs .dock, body.fs .edit-panel { display: none !important; }
  body.fs .line { font-size: calc(2.45rem * var(--font-scale)); }
  .modal-bg {
    display: none; position: fixed; inset: 0; background: rgba(0,0,0,.65);
    z-index: 100; align-items: center; justify-content: center;
  }
  .modal-bg.show { display: flex; }
  .modal {
    background: var(--panel); border: 1px solid var(--border); border-radius: 10px;
    padding: 20px; max-width: 420px; width: 90%;
  }
  .modal h3 { margin-bottom: 12px; color: var(--highlight); }
  .modal p { font-size: 0.88rem; color: var(--dim); margin-bottom: 12px; line-height: 1.45; }
  .modal .row { display: flex; gap: 8px; justify-content: flex-end; margin-top: 14px; }
  .steps { display:flex; gap:8px; padding:8px 18px; background:#0a0e14;
    border-bottom:1px solid var(--border); flex-wrap:wrap; font-size:.85rem; }
  .steps span { padding:5px 12px; border:1px solid var(--border); border-radius:999px; color:var(--dim); }
  .steps span.on { color:#fff; border-color:var(--accent2); background:rgba(46,160,67,.18); font-weight:700; }
  button.big { font-size:1rem; padding:10px 22px; border-radius:8px; font-weight:700; }
  button.mp4 { background:#9e6a03; border-color:#d29922; color:#fff; }
  button.mp4:hover { background:#bb8009; }
  .lyrics-panel { display:none; width:320px; background:var(--panel);
    border-left:1px solid var(--border); flex-direction:column; flex-shrink:0; }
  .lyrics-panel.visible { display:flex; }
  .lyrics-panel h3 { padding:10px 14px; font-size:.9rem; color:var(--highlight);
    border-bottom:1px solid var(--border); }
  .lyrics-list { flex:1; overflow-y:auto; padding:8px; }
  .lyric-row { padding:7px 9px; border-radius:6px; cursor:pointer; font-size:.92rem;
    color:var(--dim); display:flex; gap:8px; }
  .lyric-row:hover { background:#21262d; color:var(--text); }
  .lyric-row.current { background:transparent; color:#fff; font-weight:700; box-shadow:inset 3px 0 0 #fff; }
  .lyric-row .lt { font-family:Consolas,monospace; font-size:.75rem; padding-top:2px; flex-shrink:0; }
  .warn { background:rgba(210,153,34,.15); border:1px solid #d29922; color:#e3b341;
    padding:10px 18px; font-size:.88rem; display:none; }
  .prog { height:10px; background:#21262d; border-radius:6px; overflow:hidden; width:min(520px,90%); }
  .prog > div { height:100%; background:var(--accent2); width:0%; transition:width .4s; }
  .transcribe-opts { display:flex; gap:14px; align-items:center; flex-wrap:wrap;
    padding:8px 16px; background:#161b22; border-bottom:1px solid var(--border); font-size:.9rem; }
  .transcribe-opts label { display:flex; gap:6px; align-items:center; color:var(--dim); }
  .transcribe-opts .vocab-label { flex:1; min-width:260px; }
  .transcribe-opts input[type="text"] { flex:1; min-width:180px; }
  .opts-hint { color:var(--dim); font-size:.82rem; flex-basis:100%; }
  .corrections { display:none; padding:8px 16px; background:#12261a; color:#7ee2a0;
    border-bottom:1px solid var(--accent2); font-size:.9rem; }
  .edit-replace { display:flex; gap:6px; flex-wrap:wrap; padding:8px; border-bottom:1px solid var(--border); }
  .edit-replace input { flex:1; min-width:90px; }
  /* v0.4.2: faixa de progresso da geração do MP4 — bem visível, % grande */
  .mp4-progress { display:none; padding:16px 22px 18px; background:linear-gradient(180deg,#1c2128,#161b22);
    border-bottom:3px solid #d29922; box-shadow:0 6px 18px rgba(0,0,0,.45); }
  .mp4-progress.show { display:block; }
  .mp4-progress-head { display:flex; align-items:center; gap:18px; flex-wrap:wrap; margin-bottom:10px; }
  .mp4-progress-title { font-size:1.25rem; font-weight:800; color:#fff; }
  .mp4-progress-pct { font-size:3.2rem; line-height:1; font-weight:900; color:#e3b341;
    font-variant-numeric:tabular-nums; text-shadow:0 2px 10px rgba(210,153,34,.35); }
  .mp4-progress-detail { color:var(--dim); font-size:.95rem; }
  .mp4-progress-track { height:34px; background:#0d1117; border:2px solid #d29922;
    border-radius:999px; overflow:hidden; }
  .mp4-progress-bar { height:100%; width:0%; border-radius:999px;
    background:repeating-linear-gradient(45deg,#d29922 0 22px,#e3b341 22px 44px);
    background-size:62px 62px; animation:mp4stripes .8s linear infinite;
    transition:width .45s ease; }
  @keyframes mp4stripes { to { background-position:62px 0; } }
  .mp4-progress.done { border-bottom-color:var(--accent2); }
  .mp4-progress.done .mp4-progress-pct { color:var(--current); text-shadow:none; }
  .mp4-progress.done .mp4-progress-track { border-color:var(--accent2); }
  .mp4-progress.done .mp4-progress-bar { background:var(--accent2); animation:none; }
  .mp4-progress.error { border-bottom-color:var(--danger); }
  .mp4-progress.error .mp4-progress-pct { color:#f85149; text-shadow:none; }
  .mp4-progress.error .mp4-progress-track { border-color:var(--danger); }
  .mp4-progress.error .mp4-progress-bar { background:var(--danger); animation:none; }

  /* v0.6: quadrante superior de controles FIXO ao rolar — só a
     letra/preview se movimenta (offsets medidos no JS) */
  header { position:sticky; top:0; z-index:70; }
  .status { position:sticky; top:var(--sticky-status,0px); z-index:69; }
  .transcribe-opts { position:sticky; top:var(--sticky-opts,0px); z-index:68; }
  .steps { position:sticky; top:var(--sticky-steps,0px); z-index:67; }
  .toolbar { position:sticky; top:var(--sticky-toolbar,0px); z-index:66; }
  /* v0.7: barra de Play + barra de gerar MP4 FIXAS no rodapé, sempre
     visíveis — só o preview/letra se movimenta por cima delas */
  .dock { flex-shrink:0; background:var(--panel); border-top:2px solid var(--border);
    box-shadow:0 -6px 18px rgba(0,0,0,.45); z-index:64; }
  .dock .player { border-bottom:none; }
  .dock .mp4-progress { border-bottom:1px solid var(--border); }
</style>
</head>
<body>
<header>
  <img src="/logo.png" alt="A Media Presenter TP" style="height:44px;width:auto" />
  <div>
    <h1>A Media Presenter TP — Auto</h1>
    <div class="sub">MP3 → transcrição + teleprompter · v0.8 · programa offline</div>
  </div>
  <div class="controls">
    <label class="btn primary" for="fileInput">Carregar áudio</label>
    <input type="file" id="fileInput" accept="audio/*,.mp3,.wav,.ogg,.flac,.m4a,.aac" />
    <select id="langSelect" title="Idioma">
      <option value="">Idioma: Auto</option>
      <option value="pt">Português (forçar)</option>
      <option value="en">English</option>
      <option value="es">Español</option>
      <option value="fr">Français</option>
      <option value="it">Italiano</option>
      <option value="de">Deutsch</option>
    </select>
    <button id="btnPlay" disabled>Play</button>
    <button id="btnStop" disabled>Stop</button>
    <select id="screenSelect" title="Saída do telão (HDMI)"><option value="">Telão: tela atual</option></select><button id="btnFs" disabled title="Abrir telão">📺 Telão</button><button id="btnBlackout" disabled title="Blackout do telão">⬛ Blackout</button><button id="btnCloseTelao" disabled title="Desligar telão">⏻ Desligar telão</button>
    <button id="btnEdit" disabled title="Editar linhas">Editar</button>
    <button id="btnHelp" title="Atalhos">Ajuda</button><button id="btnDev" title="Desenvolvedor">👨‍💻 Desenvolvedor</button><button id="btnQuit" title="Encerrar programa">⏻ Encerrar</button>
  </div>
</header>

<div class="status" id="status">Pronto. Carregue um MP3 (ou WAV, OGG, FLAC…).</div>
<div class="transcribe-opts" id="transcribeOpts">
  <label>🎯 Qualidade da transcrição
    <select id="qualitySelect" title="Modelo de transcrição">
      <option value="equilibrada" selected>Equilibrada — small (recomendado)</option>
      <option value="qualidade">Qualidade alta — medium (acerta mais, demora bem mais)</option>
      <option value="rapida">Rápida — base (mais rápido, erra mais)</option>
    </select></label>
  <label class="vocab-label">Palavras da música (opcional)
    <input type="text" id="vocabInput" placeholder="ex.: vassoura, varrendo, nome da cidade…" title="Palavras que aparecem na letra ajudam o programa a acertar" /></label>
  <span class="opts-hint">Música em português? Escolha <strong>Português (forçar)</strong> no idioma, lá em cima. Nenhuma transcrição de música é 100% — confira a letra e corrija em <strong>Editar</strong> (dá para trocar uma palavra em toda a letra de uma vez).</span>
</div>
<div class="steps"><span id="step1" class="on">1 · Carregar a música</span><span id="step2">2 · Transcrição automática</span><span id="step3">3 · ▶ Play e 🎬 Gerar MP4</span></div>
<div class="warn" id="warnBox"></div>
<div class="corrections" id="correctionsBox"></div>
<div class="toolbar" id="toolbar">
  <div class="group">
    <label>Fonte</label>
    <button id="btnFontMinus" title="Diminuir fonte">A-</button>
    <button id="btnFontPlus" title="Aumentar fonte">A+</button>
  </div>
  <div class="group">
    <button id="btnMirror" title="Espelhar texto">Espelho</button>
    <button id="btnKaraoke" title="Destacar palavra a palavra">Karaoke</button>
  </div>
  <div class="group">
    <label>Offset</label>
    <button id="btnOffM05" title="-0.5s">-0.5s</button>
    <button id="btnOffM01" title="-0.1s">-0.1s</button>
    <button id="btnOffP01" title="+0.1s">+0.1s</button>
    <button id="btnOffP05" title="+0.5s">+0.5s</button>
  </div>
  <div class="group">
    <label>Linhas</label>
    <input type="number" id="maxChars" value="48" min="20" max="120" style="width:52px" title="Máx. caracteres" />
    <input type="number" id="pauseS" value="0.55" min="0.15" max="2" step="0.05" style="width:56px" title="Pausa (s)" />
    <button id="btnRegroup" title="Reagrupar linhas">Reagrupar</button>
  </div>
  <div class="group">
    <button id="btnExportTxt" disabled>TXT</button>
<button id="btnExportPdf" disabled>📄 PDF da letra</button>
    <button id="btnVideo" disabled title="Gerar vídeo MP4 1920x1080 com áudio e letra sincronizada">🎬 Gerar MP4 1080p</button>
  </div>
</div>

<main>

  <div style="flex:1;display:flex;overflow:hidden;position:relative">
    <div class="tp-wrap" id="tpWrap">
      <div class="arrow-col"><div class="arrow" id="arrow">&#9654;</div></div>
      <div class="tp-scroll" id="tpScroll">
        <div class="tp-content" id="tpContent"></div>
      </div>
    </div>

    <div class="lyrics-panel" id="lyricsPanel">
      <h3>Letra completa — clique numa linha para ir até ela</h3>
      <div class="lyrics-list" id="lyricsList"></div>
    </div>

    <div class="edit-panel" id="editPanel">
      <h3>Editar linhas — corrija e regere MP4/PDF</h3>
      <div class="edit-replace">
        <input type="text" id="replaceFrom" placeholder="palavra errada" />
        <span>→</span>
        <input type="text" id="replaceTo" placeholder="palavra certa" />
        <button id="btnReplaceAll" title="Trocar em toda a letra">Trocar em toda a letra</button>
      </div>
      <div class="edit-list" id="editList"></div>
      <div class="edit-actions">
        <button id="btnSaveEdit" class="primary">💾 Salvar correções</button>
        <button id="btnSaveMp4" title="Salvar e gerar o MP4 já corrigido">💾 Salvar e gerar MP4</button>
        <button id="btnSavePdf" title="Salvar e baixar o PDF já corrigido">💾 Salvar e PDF</button>
        <button id="btnCancelEdit">Fechar</button>
      </div>
    </div>
  </div>

  <div class="empty" id="emptyState">
    <h2>Teleprompter automático</h2>
    <p class="hint">
      Envie só o arquivo de áudio. O programa transcreve, organiza em linhas
      e sincroniza a rolagem com a música. A seta indica o trecho cantado.
    </p>
    <ul class="features">
      <li>Transcrição automática (Whisper)</li>
      <li>Seta lateral + destaque de linha</li>
      <li>Modo karaoke (palavra a palavra)</li>
      <li>Edição manual de texto e tempos</li>
      <li>Offset, velocidade, espelho, fonte</li>
      <li>Exportar TXT / PDF da letra</li>
      <li>Gerar vídeo MP4</li>
      <li>Modo Telão (fullscreen)</li>
    </ul>
  </div>

  <div class="empty" id="loadingState" style="display:none">
    <div class="spinner"></div>
    <h2 id="loadStage">Transcrevendo…</h2>
    <div class="prog"><div id="loadBar"></div></div>
    <p class="hint" id="loadInfo">Pode levar de 30s a alguns minutos. Não feche esta janela.</p>
  </div>
</main>

<div class="dock" id="dock">
<div class="mp4-progress" id="mp4Progress" aria-live="polite">
  <div class="mp4-progress-head">
    <span class="mp4-progress-title" id="mp4ProgressTitle">🎬 Gerando MP4 1080p…</span>
    <span class="mp4-progress-pct" id="mp4ProgressPct">0%</span>
    <span class="mp4-progress-detail" id="mp4ProgressDetail">Preparando a geração do vídeo — não feche esta janela.</span>
  </div>
  <div class="mp4-progress-track" role="progressbar" aria-label="Progresso da geração do MP4"
       aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" id="mp4ProgressTrack">
    <div class="mp4-progress-bar" id="mp4ProgressBar"></div>
  </div>
  <div class="mp4-actions" id="mp4Actions" style="display:none;margin-top:12px;gap:10px;flex-wrap:wrap;align-items:center">
    <span id="mp4Path" style="font-family:Consolas,monospace;font-size:.92rem;color:var(--text);word-break:break-all"></span>
    <button id="btnOpenMp4Folder" class="big">📂 Abrir pasta</button>
    <button id="btnOpenMp4File" class="big primary">▶ Abrir vídeo</button>
  </div>
</div>
<div class="player" id="playerBar">
    <audio id="audio"></audio>
    <button id="btnPlayBig" class="primary big" disabled title="Carregue uma música primeiro">▶ Play</button>
    <button id="btnVideoBig" class="mp4 big" disabled title="Carregue uma música primeiro">🎬 Gerar MP4 1080p</button>
    <button id="btnRetranscribe" disabled title="Transcrever de novo com o idioma selecionado acima">↻ Transcrever de novo</button>
    <span class="time" id="timeLabel">00:00.0 / 00:00.0</span>
    <input type="range" class="seek" id="seek" disabled min="0" max="1000" value="0" step="1" />
    <span class="speed-label">Vel.</span>
    <select id="speedSelect" title="Velocidade">
      <option value="0.5">0.5x</option>
      <option value="0.75">0.75x</option>
      <option value="1" selected>1x</option>
      <option value="1.25">1.25x</option>
      <option value="1.5">1.5x</option>
    </select>
  </div>
</div>

<div class="modal-bg" id="helpModal">
  <div class="modal">
    <h3>Atalhos e ferramentas</h3>
    <p>
      <strong>Espaço</strong> — Play / Pause<br/>
      <strong>Setas</strong> — -2s / +2s<br/>
      <strong>F</strong> — Telão<br/>
      <strong>Esc</strong> — Sair do telão<br/>
      <strong>+ / -</strong> — Fonte maior / menor<br/>
      <strong>M</strong> — Espelho<br/>
      <strong>K</strong> — Karaoke on/off<br/>
      <strong>E</strong> — Painel de edição
    </p>
    <p>
      <strong>Offset</strong> desloca todos os tempos.<br/>
      <strong>Reagrupar</strong> refaz as linhas com novos limites.<br/>
      <strong>TXT/PDF</strong> com a letra completa.<br/>
      <strong>🎬 Gerar MP4 1080p</strong> cria vídeo 1920×1080 com o áudio original e a letra rolando sincronizada, pronto para baixar e usar depois.
    </p>
    <div class="row"><button id="btnCloseHelp" class="primary">Fechar</button></div>
  </div>
</div>

<div class="modal-bg" id="devModal"><div class="modal" style="text-align:center">
<img src="/logo.png" style="height:90px" alt="logo"/><h3>Desenvolvedor</h3>
<p><strong style="color:#fff;font-size:1.05rem">Alan Hércules Alves Ferreira</strong><br/>SCHAID TECH · A Media Presenter TP — Auto v0.8</p>
<p>📸 <a style="color:var(--highlight)" target="_blank" href="https://instagram.com/alan.coruja">instagram.com/alan.coruja</a><br/>
🎵 <a style="color:var(--highlight)" target="_blank" href="https://tiktok.com/@alan.coruja">tiktok.com/@alan.coruja</a><br/>
▶️ <a style="color:var(--highlight)" target="_blank" href="https://youtube.com/@aitech9558">youtube.com/@aitech9558</a></p>
<div class="row"><button id="btnCloseDev" class="primary">Fechar</button></div></div></div>
<script>window.__TP_SETTINGS__ = __TP_SETTINGS_JSON__;</script>
<script>
(function () {
  const $ = (s) => document.querySelector(s);
  // ajustes persistentes do programa desktop (arquivo local, sem navegador)
  const _settings = window.__TP_SETTINGS__ || {};
  const tpStore = {
    get: (k) => (_settings[k] !== undefined ? String(_settings[k]) : null),
    set: (k, v) => { _settings[k] = v;
      fetch("/api/settings", {method:"POST", headers:{"Content-Type":"application/json"},
        body: JSON.stringify({[k]: v})}).catch(()=>{}); }
  };
  const fileInput = $("#fileInput");
  const statusEl = $("#status");
  const emptyState = $("#emptyState");
  const loadingState = $("#loadingState");
  const tpWrap = $("#tpWrap");
  const playerBar = $("#playerBar");
  const toolbar = $("#toolbar");
  const audio = $("#audio");
  const seek = $("#seek");
  const timeLabel = $("#timeLabel");
  const tpContent = $("#tpContent");
  const arrow = $("#arrow");
  const btnPlay = $("#btnPlay");
  const btnStop = $("#btnStop");
  const btnFs = $("#btnFs");
  const btnEdit = $("#btnEdit");
  const langSelect = $("#langSelect");
  const qualitySelect = $("#qualitySelect");
  const vocabInput = $("#vocabInput");
  try{
    if(tpStore.get("tpLang")) langSelect.value=tpStore.get("tpLang");
    if(tpStore.get("tpQualityV6")) qualitySelect.value=tpStore.get("tpQualityV6");
    if(tpStore.get("tpVocab")) vocabInput.value=tpStore.get("tpVocab");
  }catch(e){}
  langSelect.addEventListener("change",()=>{try{tpStore.set("tpLang",langSelect.value);}catch(e){}});
  qualitySelect.addEventListener("change",()=>{try{tpStore.set("tpQualityV6",qualitySelect.value);}catch(e){}});
  vocabInput.addEventListener("change",()=>{try{tpStore.set("tpVocab",vocabInput.value);}catch(e){}});
  const speedSelect = $("#speedSelect");
  const editPanel = $("#editPanel");
  const editList = $("#editList");

  let lines = [];
  let jobId = null;
  let duration = 0;
  let currentIdx = -1;
  let isSeeking = false;
  let karaoke = false;
  let mirror = false;
  let fontScale = Math.min(1.8, Math.max(0.6, parseFloat(tpStore.get('tpFontScale'))||1));
  let editMode = false;
  let animId = null; let telaoWin=null; let blackout=false;
  let scrollY = null; let lastScrollFrame = performance.now();
  const bc=("BroadcastChannel" in window)?new BroadcastChannel("tp-auto-telao"):null;
  let _linesSent="";
  function broadcastState(force){ if(!bc) return;
    const key=lines.length+"|"+(lines[0]?.text||"")+"|"+(lines[lines.length-1]?.text||"");
    const sendLines=force||key!==_linesSent; if(sendLines)_linesSent=key;
    bc.postMessage({type:"state",lines:sendLines?lines:undefined,time:audio.currentTime||0,playing:!audio.paused,rate:audio.playbackRate||1,fontScale:fontScale,karaoke:karaoke,mirror:mirror,blackout:blackout}); }
  setInterval(()=>broadcastState(false),250);
  if(bc) bc.onmessage=(e)=>{ if(e.data&&e.data.type==="hello") broadcastState(true); };

  function setStatus(msg, isError) {
    statusEl.innerHTML = msg;
    statusEl.style.color = isError ? "#f85149" : "";
  }
  function fmt(t) {
    if (!isFinite(t) || t < 0) return "00:00.0";
    const m = Math.floor(t / 60);
    const s = t % 60;
    return String(m).padStart(2, "0") + ":" + s.toFixed(1).padStart(4, "0");
  }
  function showLoading(show) {
    loadingState.style.display = show ? "flex" : "none";
    emptyState.style.display = show ? "none" : (jobId ? "none" : "flex");
    if (show) { tpWrap.classList.remove("visible"); }
  }
  function enableUI(on) {
    [btnPlay, btnStop, btnFs, btnEdit,$('#btnBlackout'),$('#btnCloseTelao'),
     $('#btnPlayBig'),$('#btnVideoBig'),$('#btnRetranscribe'),$('#btnVideo'),
     $('#btnExportTxt'),$('#btnExportPdf'),seek].forEach(b => { if(b) b.disabled = !on; });
  }

  (async()=>{ // avisa se o modelo ainda está baixando/carregando
    for(let i=0;i<120;i++){
      try{
        const st=await (await fetch("/api/model/status")).json();
        if(st.state==="downloading") setStatus("⬇ Baixando o modelo de transcrição ("+(st.mb||0)+" MB — só na 1ª vez). Pode carregar a música, ela entra na fila.");
        else if(st.state==="loading") setStatus("⏳ Carregando o modelo de transcrição…");
        else if(st.state==="ready"){ if(!jobId) setStatus("✅ Pronto. Carregue um MP3 (ou WAV, OGG, FLAC…)."); break; }
        else if(st.state==="error"){ setStatus("⚠️ Modelo: "+(st.detail||"erro ao carregar"),true); break; }
        else break;
      }catch(e){ break; }
      await new Promise(r=>setTimeout(r,2000));
    }
  })();

  function setStickyOffsets(){
    let top=0; const root=document.documentElement.style;
    const pin=(sel,name)=>{const el=$(sel); if(!el)return;
      root.setProperty(name, top+"px");
      if(getComputedStyle(el).display!=="none") top+=el.offsetHeight;};
    top=$("header")?$("header").offsetHeight:0;
    pin(".status","--sticky-status");
    pin(".transcribe-opts","--sticky-opts");
    pin(".steps","--sticky-steps");
    pin(".toolbar","--sticky-toolbar");
  }
  window.addEventListener("resize",setStickyOffsets);
  new MutationObserver(setStickyOffsets).observe(document.body,{attributes:true,subtree:true,attributeFilter:["class","style"]});
  setStickyOffsets();
  function setStep(n){[1,2,3].forEach(i=>$("#step"+i).classList.toggle("on",i===n));}
  async function pollJob(id){
    const t0=Date.now();
    while(true){
      if(Date.now()-t0>30*60*1000) throw new Error("A transcrição demorou demais (30 min). Tente a qualidade Equilibrada ou Rápida.");
      const res=await fetch("/api/job/"+id+"/status");
      if(!res.ok) throw new Error("Falha ao consultar a transcrição");
      const st=await res.json();
      if(st.status==="done") return st;
      if(st.status==="error") throw new Error(st.error||"Falha na transcrição");
      $("#loadStage").textContent=st.stage||"Transcrevendo…";
      $("#loadBar").style.width=(st.progress||0)+"%";
      $("#loadInfo").textContent=(st.progress||0)+"% · "+(st.words_found||0)+
        " palavras encontradas · "+Math.round(st.elapsed||0)+"s — não feche esta janela.";
      setStatus((st.stage||"Transcrevendo…")+" <strong>"+(st.progress||0)+"%</strong>");
      await new Promise(r=>setTimeout(r,700));
    }
  }
  function showResult(data){
      jobId=data.job_id; lines=data.lines||[]; duration=data.duration||0;
      audio.src="/api/audio/"+jobId; audio.load();
      seek.max=Math.max(1,Math.floor(duration*10)); seek.value=0;
      renderLines(); renderLyrics();
      showLoading(false);
      tpWrap.classList.add("visible"); playerBar.classList.add("visible");
      toolbar.classList.add("visible"); $("#lyricsPanel").classList.add("visible");
      emptyState.style.display="none"; enableUI(true); setStep(3);
      const wb=$("#warnBox");
      if(data.warning){wb.textContent=data.warning;wb.style.display="block";}
      else wb.style.display="none";
      const cb=$("#correctionsBox");
      const corr=data.corrections||[];
      if(corr.length){
        const seen={}; const parts=[];
        corr.forEach(c=>{const k=c.de+"→"+c.para; if(!seen[k]){seen[k]=1;parts.push(k);}});
        cb.textContent="✏️ Correções automáticas pelo dicionário ("+corr.length+"): "+
          parts.join(" · ")+" — confira; se alguma estiver errada, corrija em Editar.";
        cb.style.display="block";
      } else cb.style.display="none";
      setStatus("✅ Pronto — <strong>"+data.filename+"</strong> · "+
        lines.length+" linhas · "+(data.word_count||0)+" palavras · idioma: "+
        (data.language||"?")+" · "+fmt(duration)+
        " — clique em <strong>▶ Play</strong> ou em <strong>🎬 Gerar MP4 1080p</strong>.");
  }
  fileInput.addEventListener("change", async () => {
    const file=fileInput.files[0]; if(!file) return;
    showLoading(true); setStep(2); enableUI(false);
    $("#loadStage").textContent="Enviando a música…"; $("#loadBar").style.width="0%";
    setStatus("Enviando <strong>"+file.name+"</strong>…");
    const fd=new FormData(); fd.append("file",file);
    const lang=langSelect.value;
    let url="/api/upload?max_chars="+($("#maxChars").value||48)+"&pause_s="+($("#pauseS").value||0.55);
    if(lang) url+="&language="+encodeURIComponent(lang);
    url+="&quality="+encodeURIComponent(qualitySelect.value||"equilibrada");
    if(vocabInput.value.trim()) url+="&vocab="+encodeURIComponent(vocabInput.value.trim());
    try{
      const started=await new Promise((resolve,reject)=>{
        const xhr=new XMLHttpRequest();
        xhr.open("POST",url);
        xhr.upload.onprogress=(ev)=>{
          if(ev.lengthComputable){
            const pct=Math.round(100*ev.loaded/ev.total);
            $("#loadBar").style.width=pct+"%";
            $("#loadStage").textContent="Enviando a música… "+pct+"%";
          }
        };
        xhr.onload=()=>{
          let data={}; try{data=JSON.parse(xhr.responseText);}catch(e){}
          if(xhr.status>=200&&xhr.status<300) resolve(data);
          else reject(new Error(data.detail||("Erro "+xhr.status+" no envio")));
        };
        xhr.onerror=()=>reject(new Error("Falha de conexão com o programa. Ele ainda está aberto?"));
        xhr.send(fd);
      });
      showResult(await pollJob(started.job_id));
    }catch(e){
      showLoading(false); emptyState.style.display="flex"; setStep(1);
      setStatus("Erro: "+e.message,true);
    }finally{fileInput.value="";}
  });
  $("#btnRetranscribe").addEventListener("click",async()=>{
    if(!jobId) return;
    showLoading(true); setStep(2);
    try{
      const res=await fetch("/api/job/"+jobId+"/retranscribe",{method:"POST",
        headers:{"Content-Type":"application/json"},
        body:JSON.stringify({language:langSelect.value||null,quality:qualitySelect.value||null,vocab:vocabInput.value.trim()})});
      if(!res.ok) throw new Error("Falha ao retranscrever");
      showResult(await pollJob(jobId));
    }catch(e){showLoading(false);setStatus("Erro: "+e.message,true);}
  });
  function renderLyrics(){
    const list=$("#lyricsList"); list.innerHTML="";
    if(!lines.length){
      list.innerHTML='<div class="lyric-row">Nenhuma linha reconhecida — escolha o idioma acima e clique em ↻ Transcrever de novo.</div>';
      return;
    }
    lines.forEach((ln,i)=>{
      const row=document.createElement("div");
      row.className="lyric-row"; row.dataset.idx=i;
      row.innerHTML='<span class="lt">'+fmt(ln.start)+'</span><span>'+escapeHtml(ln.text)+'</span>';
      row.title="Clique: ir para esta linha e tocar · Duplo clique: corrigir esta linha";
      row.addEventListener("dblclick",()=>{
        if(!editMode){editMode=true;editPanel.classList.add("visible");}
        buildEditList();
        const inp=editList.querySelector('input[data-i="'+i+'"][data-f="text"]');
        if(inp){inp.scrollIntoView({block:"center"});inp.focus();inp.select();}
      });
      row.addEventListener("click",()=>{
        audio.currentTime=ln.start; updateHighlight(ln.start);
        audio.play(); btnPlay.textContent="Pause";$("#btnPlayBig").textContent="⏸ Pause";
        if(!animId) animId=requestAnimationFrame(tick);
      });
      list.appendChild(row);
    });
  }

  function renderLines() {
    tpContent.innerHTML = "";
    lines.forEach((ln, i) => {
      const div = document.createElement("div");
      div.className = "line";
      div.dataset.idx = i;
      if (karaoke && ln.words && ln.words.length) {
        div.innerHTML = ln.words.map((w) =>
          '<span class="kw" data-ws="' + w.start + '" data-we="' + w.end + '">' +
          escapeHtml(w.word) + "</span>"
        ).join(" ");
      } else {
        div.textContent = ln.text;
      }
      tpContent.appendChild(div);
    });
    applyFontScale();
    updateHighlight(audio.currentTime || 0);
  }
  function escapeHtml(s) {
    return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
  }
  function applyFontScale() {
    document.documentElement.style.setProperty("--font-scale",fontScale); tpStore.set("tpFontScale",fontScale); broadcastState(); updateHighlight(audio.currentTime||0);
  }

  function smootherstep(x) {
    x = Math.max(0, Math.min(1, x));
    return x*x*x*(x*(x*6-15)+10);
  }
  function scrollFraction(t) {
    if (!lines.length) return [0,0];
    let idx = 0;
    for (let i = 0; i < lines.length; i++) {
      if (lines[i].start <= t) idx = i; else break;
    }
    if (idx + 1 >= lines.length) return [idx, idx];
    const start = lines[idx].start, nxt = lines[idx+1].start;
    const interval = Math.max(.05, nxt-start);
    const glide = Math.min(1.4, Math.max(.28, interval*.78));
    const glideStart = nxt-glide;
    return [idx, t <= glideStart ? idx : idx + smootherstep((t-glideStart)/glide)];
  }

  function updateHighlight(t) {
    if (!lines.length) return;
    const pos = scrollFraction(t), idx = pos[0], frac = pos[1];
    const els = tpContent.querySelectorAll(".line");
    els.forEach((el, i) => {
      el.classList.remove("current", "near", "past");
      if (i === idx) el.classList.add("current");
      else if (Math.abs(i - idx) === 1) el.classList.add("near");
      else if (i < idx) el.classList.add("past");
      if (karaoke) {
        el.querySelectorAll(".kw").forEach(sp => {
          const ws = parseFloat(sp.dataset.ws), we = parseFloat(sp.dataset.we);
          sp.classList.toggle("on", t >= ws && t < we + 0.05);
          sp.classList.toggle("done", t >= we + 0.05);
        });
      }
    });
    arrow.classList.toggle("visible", lines.length > 0);
    const cur = els[idx], next = els[Math.min(idx+1, els.length-1)];
    if (cur && next) {
      const wrapH = $("#tpScroll").clientHeight;
      const centerA = cur.offsetTop + cur.offsetHeight/2;
      const centerB = next.offsetTop + next.offsetHeight/2;
      const targetY = centerA + (centerB-centerA)*(frac-idx) - wrapH/2;
      const now = performance.now();
      const dt = Math.min(.05, Math.max(.001, (now-lastScrollFrame)/1000));
      lastScrollFrame = now;
      // Tocando: amortecimento crítico sobre um alvo já contínuo.
      // Pausado/buscando/salto grande: encaixa direto, sem perseguir.
      if (scrollY === null || audio.paused || isSeeking ||
          Math.abs(targetY-scrollY) > wrapH*1.5) scrollY = targetY;
      else scrollY += (targetY-scrollY) * (1 - Math.exp(-dt/.09));
      if (mirror) {
        tpContent.style.transform = "scaleX(-1) translateY(" + (-scrollY) + "px)";
        tpContent.querySelectorAll(".line").forEach(l => {
          l.style.transform = l.classList.contains("current") ? "scale(-1.1,1.1)" : "scaleX(-1)";
        });
      } else {
        tpContent.style.transform = "translateY(" + (-scrollY) + "px)";
        tpContent.querySelectorAll(".line").forEach(l => { l.style.transform = ""; });
      }
    }
    if(idx!==currentIdx){
      document.querySelectorAll(".lyric-row").forEach((r,i)=>{
        r.classList.toggle("current",i===idx);
        if(i===idx) r.scrollIntoView({block:"nearest",behavior:"smooth"});
      });
    }
    currentIdx = idx;
  }

  function tick() {
    if (!audio || audio.paused) { animId = null; return; }
    const t = audio.currentTime;
    if (!isSeeking) seek.value = Math.floor(t * 10);
    timeLabel.textContent = fmt(t) + " / " + fmt(duration || audio.duration || 0);
    updateHighlight(t);
    animId = requestAnimationFrame(tick);
  }

  $("#btnPlayBig").addEventListener("click",()=>btnPlay.click());
  $("#btnVideoBig").addEventListener("click",()=>$("#btnVideo").click());
  btnPlay.addEventListener("click", () => {
    if (audio.paused) {
      audio.play();
      btnPlay.textContent="Pause";$("#btnPlayBig").textContent="⏸ Pause";
      if (!animId) animId = requestAnimationFrame(tick);
    } else {
      audio.pause();
      btnPlay.textContent="Play";$("#btnPlayBig").textContent="▶ Play";
    }
  });
  btnStop.addEventListener("click", () => {
    audio.pause();
    audio.currentTime = 0;
    btnPlay.textContent="Play";$("#btnPlayBig").textContent="▶ Play";
    seek.value = 0;
    timeLabel.textContent = "00:00.0 / " + fmt(duration);
    updateHighlight(0);
  });
  seek.addEventListener("input", () => {
    isSeeking = true;
    const t = seek.value / 10;
    timeLabel.textContent = fmt(t) + " / " + fmt(duration);
    updateHighlight(t);
  });
  seek.addEventListener("change", () => {
    audio.currentTime = seek.value / 10;
    isSeeking = false;
    if (!audio.paused && !animId) animId = requestAnimationFrame(tick);
  });
  speedSelect.addEventListener("change", () => {
    audio.playbackRate = parseFloat(speedSelect.value) || 1;
  });
  audio.addEventListener("ended", () => { btnPlay.textContent="Play";$("#btnPlayBig").textContent="▶ Play"; });

  async function listScreens(){
    const sel=$("#screenSelect");
    try{
      const desk=await (await fetch("/api/screens")).json().catch(()=>null);
      if(desk && desk.desktop){
        window._screens=desk.screens; window._desktopScreens=true;
        sel.innerHTML='<option value="">Telão: tela atual</option>';
        desk.screens.forEach((sc,i)=>{
          const o=document.createElement("option"); o.value=i;
          o.textContent=(sc.isPrimary?"🖥 Notebook: ":"📺 HDMI externo: ")+(sc.label||("Tela "+(i+1)))+" "+sc.width+"×"+sc.height;
          if(!sc.isPrimary) o.selected=true;
          sel.appendChild(o);
        });
        setStatus(desk.screens.length>1?"📺 "+desk.screens.length+" telas encontradas — escolha a saída do telão e clique em 📺 Telão.":"Só a tela do notebook foi encontrada. Conecte o HDMI e clique em 📺 Telão de novo.");
        return;
      }
      if(!window.getScreenDetails) throw new Error("sem API");
      const det=await window.getScreenDetails();
      sel.innerHTML='<option value="">Telão: tela atual</option>';
      det.screens.forEach((sc,i)=>{
        const o=document.createElement("option"); o.value=i;
        o.textContent=(sc.isPrimary?"🖥 Notebook: ":"📺 HDMI externo: ")+(sc.label||("Tela "+(i+1)))+" "+sc.width+"×"+sc.height;
        if(!sc.isPrimary) o.selected=true;
        sel.appendChild(o);
      });
      window._screens=det.screens;
      setStatus(det.screens.length>1?"📺 "+det.screens.length+" telas encontradas — escolha a saída do telão e clique em 📺 Telão.":"Só a tela do notebook foi encontrada. Conecte o HDMI e clique em 📺 Telão de novo.");
    }catch(e){ setStatus("Não consegui listar as telas. O telão abre na tela atual; arraste a janela para o HDMI e aperte F11/Esc."); }
  }
  $("#screenSelect").addEventListener("focus",listScreens);
  btnFs.addEventListener("click", toggleFs);
  async function toggleFs() {
    if(!window._screens) await listScreens();
    const sel=$("#screenSelect"); const sc=(window._screens||[])[parseInt(sel.value)];
    if(window._desktopScreens){
      // janela de telão nativa do programa, na tela escolhida (HDMI)
      const idx=(sel.value===""||isNaN(parseInt(sel.value)))?
        Math.max(0,(window._screens||[]).findIndex(x=>x.isPrimary)):parseInt(sel.value);
      await fetch("/api/telao/open",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({screen:idx})}).catch(()=>{});
      telaoWin={closed:false,focus(){},close(){
        fetch("/api/telao/close",{method:"POST"}).catch(()=>{}); this.closed=true; }};
      setTimeout(()=>broadcastState(true),700);
      setStatus("📺 Telão aberto"+(sc&&!sc.isPrimary?" no HDMI externo":"")+" — você controla daqui (moderador). Esc sai do fullscreen do telão.");
      return;
    }
    if(telaoWin && !telaoWin.closed){ telaoWin.focus(); return; }
    let feat="popup=yes,width=1280,height=720";
    if(sc) feat+=" ,left="+sc.availLeft+",top="+sc.availTop+",width="+sc.availWidth+",height="+sc.availHeight;
    telaoWin=window.open("/telao","tpTelao",feat);
    if(!telaoWin){ // fallback fullscreen nesta tela
      document.documentElement.requestFullscreen().catch(()=>{}); document.body.classList.add("fs"); return;
    }
    setTimeout(()=>{ try{ telaoWin.moveTo(sc?sc.availLeft:0,sc?sc.availTop:0); telaoWin.resizeTo(sc?sc.availWidth:1280,sc?sc.availHeight:720);}catch(e){} broadcastState(); },600);
    setStatus("📺 Telão aberto"+(sc&&!sc.isPrimary?" no HDMI externo":"")+" — você controla daqui (moderador). Esc fecha o fullscreen do telão.");
  }
  $("#btnBlackout").addEventListener("click",()=>{blackout=!blackout;$("#btnBlackout").textContent=blackout?"⬛ BLACKOUT ATIVO":"⬛ Blackout";$("#btnBlackout").style.background=blackout?"#da3633":"";broadcastState();});
  $("#btnCloseTelao").addEventListener("click",()=>{ if(telaoWin&&!telaoWin.closed)telaoWin.close(); telaoWin=null; if(document.fullscreenElement)document.exitFullscreen(); document.body.classList.remove("fs"); setStatus("Telão desligado."); });
  $("#btnDev").addEventListener("click",()=>$("#devModal").classList.add("show"));
  $("#btnCloseDev").addEventListener("click",()=>$("#devModal").classList.remove("show"));
  $("#btnQuit").addEventListener("click",async()=>{ if(confirm("Encerrar o A Media Presenter TP Auto?")){ await fetch("/api/shutdown",{method:"POST"}).catch(()=>{}); document.body.innerHTML="<div style='padding:60px;text-align:center;font-family:sans-serif'><h2>Programa encerrado.</h2></div>"; }});
  $("#btnExportPdf").addEventListener("click",(e)=>download("/api/export/"+jobId+"/pdf",e.currentTarget));
  document.addEventListener("fullscreenchange", () => {
    if (!document.fullscreenElement) document.body.classList.remove("fs");
  });

  $("#btnFontPlus").addEventListener("click", () => { fontScale = Math.min(1.8, fontScale + 0.1); applyFontScale(); });
  $("#btnFontMinus").addEventListener("click", () => { fontScale = Math.max(0.6, fontScale - 0.1); applyFontScale(); });
  $("#btnMirror").addEventListener("click", () => {
    mirror = !mirror;
    $("#btnMirror").style.borderColor = mirror ? "var(--arrow)" : "";
    updateHighlight(audio.currentTime || 0);
  });
  $("#btnKaraoke").addEventListener("click", () => {
    karaoke = !karaoke;
    $("#btnKaraoke").style.borderColor = karaoke ? "var(--word)" : "";
    renderLines();
  });

  async function applyOffset(delta) {
    if (!jobId) return;
    const res = await fetch("/api/job/" + jobId + "/offset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ delta }),
    });
    if (!res.ok) return;
    const data = await res.json();
    lines = data.lines;
    renderLines();
    setStatus("Offset " + (delta > 0 ? "+" : "") + delta + "s aplicado.");
  }
  $("#btnOffM05").addEventListener("click", () => applyOffset(-0.5));
  $("#btnOffM01").addEventListener("click", () => applyOffset(-0.1));
  $("#btnOffP01").addEventListener("click", () => applyOffset(0.1));
  $("#btnOffP05").addEventListener("click", () => applyOffset(0.5));

  $("#btnRegroup").addEventListener("click", async () => {
    if (!jobId) return;
    const max_chars = parseInt($("#maxChars").value) || 48;
    const pause_s = parseFloat($("#pauseS").value) || 0.55;
    setStatus("Reagrupando linhas…");
    const res = await fetch("/api/job/" + jobId + "/regroup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ max_chars, pause_s }),
    });
    if (!res.ok) { setStatus("Falha ao reagrupar", true); return; }
    const data = await res.json();
    lines = data.lines;
    renderLines(); renderLyrics();
    setStatus("Reagrupado: " + data.line_count + " linhas.");
  });

  async function download(url, btn) {
    if (!jobId) return;
    const old = btn ? btn.textContent : "";
    if (btn) { btn.disabled = true; btn.textContent = "Gerando…"; }
    try {
      const res = await fetch(url);
      if (!res.ok) {
        const e = await res.json().catch(() => ({}));
        throw new Error(e.detail || ("Erro " + res.status + " ao gerar o arquivo"));
      }
      const blob = await res.blob();
      let name = "letra";
      const cd = res.headers.get("Content-Disposition") || "";
      const m = cd.match(/filename\*=UTF-8''([^;]+)/) || cd.match(/filename="([^"]+)"/);
      if (m) name = decodeURIComponent(m[1]);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob); a.download = name; a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 4000);
      setStatus("✅ Arquivo gerado: <strong>" + name + "</strong>");
    } catch (e) {
      setStatus("❌ " + e.message, true);
      alert(e.message);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = old; }
    }
  }
  $("#btnExportTxt").addEventListener("click", (e) => download("/api/export/" + jobId + "/txt", e.currentTarget));

  function showMp4Progress(pct, detail, state) {
    const box=$("#mp4Progress");
    const value=Math.max(0,Math.min(100,Math.round(pct||0)));
    box.classList.add("show");
    box.classList.toggle("done", state==="done");
    box.classList.toggle("error", state==="error");
    $("#mp4ProgressTitle").textContent =
      state==="done" ? "✅ MP4 pronto!" :
      state==="error" ? "❌ Falha ao gerar o MP4" : "🎬 Gerando MP4 1080p…";
    $("#mp4ProgressPct").textContent=value+"%";
    if(detail) $("#mp4ProgressDetail").textContent=detail;
    $("#mp4ProgressBar").style.width=value+"%";
    $("#mp4ProgressTrack").setAttribute("aria-valuenow", value);
  }
  $("#btnVideo").addEventListener("click", async () => {
    if (!jobId) return;
    const btn=$("#btnVideo"), btnBig=$("#btnVideoBig");
    btn.disabled=true; btnBig.disabled=true;
    $("#mp4Actions").style.display="none";
    showMp4Progress(0, "Preparando a geração do vídeo — será salvo em Documentos/A_Media_Presenter_TP_Auto/Videos. Não feche esta janela.");
    try {
      let res=await fetch("/api/job/"+jobId+"/video",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({width:1920,height:1080,fps:30})});
      if(!res.ok){const e=await res.json().catch(()=>({}));throw new Error(e.detail||"Falha ao iniciar");}
      while(true){
        res=await fetch("/api/job/"+jobId+"/video/status");
        if(!res.ok) throw new Error("Falha ao consultar progresso");
        const st=await res.json();
        if(st.status==="done"){
          showMp4Progress(100, "Vídeo 1920×1080 gerado e salvo na pasta abaixo.", "done");
          $("#mp4Path").textContent="💾 "+(st.path||st.filename);
          $("#mp4Actions").style.display="flex";
          setStatus("✅ Vídeo MP4 pronto (1920×1080) — salvo em <strong>"+(st.path||st.folder||"")+"</strong>");
          break;
        }
        if(st.status==="error") throw new Error(st.error||"Falha ao gerar vídeo");
        const frames=(st.frame&&st.total_frames) ?
          "Quadro "+st.frame+" de "+st.total_frames+" · " : "";
        showMp4Progress(st.progress||0,
          frames+"confecção do vídeo em andamento — não feche esta janela.");
        setStatus("🎬 Gerando MP4 1080p… <strong>"+Math.round(st.progress||0)+"%</strong>");
        await new Promise(r=>setTimeout(r,600));
      }
    } catch(e){
      showMp4Progress($("#mp4ProgressTrack").getAttribute("aria-valuenow")||0,
        e.message, "error");
      setStatus("Erro no vídeo: "+e.message,true);
    }
    finally{ btn.disabled=false; btnBig.disabled=false; }
  });

  async function openMp4(kind){
    if(!jobId) return;
    try{
      const res=await fetch("/api/job/"+jobId+"/video/"+kind,{method:"POST"});
      if(!res.ok){const e=await res.json().catch(()=>({}));throw new Error(e.detail||"Não consegui abrir");}
    }catch(e){ setStatus("❌ "+e.message,true); }
  }
  $("#btnOpenMp4Folder").addEventListener("click",()=>openMp4("open-folder"));
  $("#btnOpenMp4File").addEventListener("click",()=>openMp4("open-file"));
  btnEdit.addEventListener("click", () => {
    editMode = !editMode;
    editPanel.classList.toggle("visible", editMode);
    if (editMode) buildEditList();
  });
  $("#btnCancelEdit").addEventListener("click", () => {
    editMode = false;
    editPanel.classList.remove("visible");
  });

  function buildEditList() {
    editList.innerHTML = "";
    lines.forEach((ln, i) => {
      const row = document.createElement("div");
      row.className = "edit-row" + (i === currentIdx ? " active" : "");
      row.innerHTML =
        "<div>#" + (i + 1) + "</div>" +
        '<input type="text" data-i="' + i + '" data-f="text" value="' + escapeAttr(ln.text) + '" />' +
        '<div class="times">' +
        '  <label>in</label><input type="number" step="0.1" data-i="' + i + '" data-f="start" value="' + ln.start + '" />' +
        '  <label>out</label><input type="number" step="0.1" data-i="' + i + '" data-f="end" value="' + (ln.end || "") + '" />' +
        "</div>";
      editList.appendChild(row);
    });
  }
  function escapeAttr(s) {
    return String(s).replace(/&/g,"&amp;").replace(/"/g,"&quot;").replace(/</g,"&lt;");
  }

  async function saveEdit(){
    if (!jobId) return false;
    const inputs = editList.querySelectorAll("input");
    const map = {};
    inputs.forEach(inp => {
      const i = parseInt(inp.dataset.i);
      const f = inp.dataset.f;
      if (!map[i]) map[i] = Object.assign({}, lines[i]);
      if (f === "text") map[i].text = inp.value;
      else map[i][f] = parseFloat(inp.value) || 0;
    });
    const newLines = Object.keys(map).sort((a,b)=>a-b).map(k => map[k]);
    const res = await fetch("/api/job/" + jobId + "/lines", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lines: newLines }),
    });
    if (!res.ok) { setStatus("Falha ao salvar edição", true); return false; }
    const data=await res.json().catch(()=>({}));
    lines = data.lines || newLines;
    renderLines(); renderLyrics(); broadcastState();
    setStatus("✅ Correções salvas (" + lines.length + " linhas) — telão atualizado. Gere o MP4/PDF de novo para sair corrigido.");
    return true;
  }
  $("#btnSaveEdit").addEventListener("click", saveEdit);
  $("#btnSaveMp4").addEventListener("click", async()=>{ if(await saveEdit()) $("#btnVideo").click(); });
  $("#btnSavePdf").addEventListener("click", async()=>{ if(await saveEdit()) $("#btnExportPdf").click(); });
  $("#btnReplaceAll").addEventListener("click",()=>{
    const from=$("#replaceFrom").value.trim(), to=$("#replaceTo").value.trim();
    if(!from||!to){setStatus("Digite a palavra errada e a certa para trocar em toda a letra.",true);return;}
    let n=0;
    const esc=from.replace(/[.*+?^${}()|[\]\\]/g,"\\$&");
    const rx=new RegExp("(?<![\\p{L}])"+esc+"(?![\\p{L}])","giu");
    editList.querySelectorAll('input[data-f="text"]').forEach(inp=>{
      const before=inp.value;
      inp.value=before.replace(rx,(m)=>{n++;return (m[0]===m[0].toUpperCase()&&m[0]!==m[0].toLowerCase())?to[0].toUpperCase()+to.slice(1):to;});
    });
    setStatus(n?("🔁 "+n+" troca(s) de \""+from+"\" → \""+to+"\" — clique em 💾 Salvar correções.")
               :("Não achei \""+from+"\" nas linhas."), !n);
  });

  $("#btnHelp").addEventListener("click", () => $("#helpModal").classList.add("show"));
  $("#btnCloseHelp").addEventListener("click", () => $("#helpModal").classList.remove("show"));
  $("#helpModal").addEventListener("click", (e) => {
    if (e.target.id === "helpModal") $("#helpModal").classList.remove("show");
  });

  document.addEventListener("keydown", (e) => {
    if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT" || e.target.tagName === "TEXTAREA") return;
    if (e.code === "Space") { e.preventDefault(); btnPlay.click(); }
    else if (e.code === "ArrowRight") { audio.currentTime = Math.min(duration || audio.duration || 0, audio.currentTime + 2); updateHighlight(audio.currentTime); }
    else if (e.code === "ArrowLeft") { audio.currentTime = Math.max(0, audio.currentTime - 2); updateHighlight(audio.currentTime); }
    else if (e.code === "Escape" && document.fullscreenElement) { document.exitFullscreen(); }
    else if (e.key === "f" || e.key === "F") { e.preventDefault(); toggleFs(); }
    else if (e.key === "+" || e.key === "=") { fontScale = Math.min(1.8, fontScale + 0.1); applyFontScale(); }
    else if (e.key === "-") { fontScale = Math.max(0.6, fontScale - 0.1); applyFontScale(); }
    else if (e.key === "m" || e.key === "M") { $("#btnMirror").click(); }
    else if (e.key === "k" || e.key === "K") { $("#btnKaraoke").click(); }
    else if (e.key === "e" || e.key === "E") { btnEdit.click(); }
  });
})();
</script>
</body>
</html>
"""



# ---------------------------------------------------------------------------
# v0.7: programa desktop offline (janela própria, sem navegador/URL visível)
# O servidor FastAPI continua existindo, mas só por dentro: porta aleatória
# em 127.0.0.1, invisível para o Alan. A janela é PySide6 + QWebEngineView
# (Chromium embutido): mesmo comportamento no Windows e no Mac — telão
# HDMI, BroadcastChannel moderador↔telão, downloads e fullscreen iguais.
# pywebview foi descartado: no Mac ele usa WKWebView (Safari), que não tem
# a API de telas e quebraria a escolha da saída HDMI. O preço do
# QWebEngine é tamanho: o executável cresce bastante (Chromium embutido).
# ---------------------------------------------------------------------------

def _random_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _setup_logging():
    """Executável limpo (--windowed/--noconsole, sem tela preta): log em arquivo."""
    try:
        logdir = Path.home() / "Documents" / "A_Media_Presenter_TP_Auto"
        logdir.mkdir(parents=True, exist_ok=True)
        logfile = logdir / "tp_auto.log"
        if logfile.exists() and logfile.stat().st_size > 2_000_000:
            logfile.write_text("", encoding="utf-8")
        lf = open(logfile, "a", encoding="utf-8", buffering=1)
        sys.stdout = lf
        sys.stderr = lf
    except Exception:
        pass


def _start_internal_server():
    """Sobe o servidor interno invisível e espera responder. Devolve a URL
    interna (nunca mostrada ao usuário)."""
    global _server
    import urllib.request
    import uvicorn
    port = _random_port()
    url = f"http://127.0.0.1:{port}"
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    _server = uvicorn.Server(config)
    threading.Thread(target=_server.run, daemon=True).start()
    for _ in range(100):
        try:
            with urllib.request.urlopen(url + "/api/health", timeout=0.5) as r:
                if r.status == 200:
                    return url
        except Exception:
            time.sleep(0.1)
    return url


def _run_desktop() -> int:
    from PySide6.QtCore import Qt, QTimer, QUrl, QStandardPaths
    from PySide6.QtGui import QIcon, QGuiApplication, QDesktopServices, QColor
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication, QMainWindow
    from PySide6.QtWebEngineCore import (QWebEnginePage, QWebEngineProfile,
                                         QWebEngineSettings)
    from PySide6.QtWebEngineWidgets import QWebEngineView

    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName(APP_NAME)
    qt_app.setApplicationDisplayName(APP_NAME)
    icon_path = _resource("a_media_presenter_tp_logo.png")
    if icon_path.exists():
        qt_app.setWindowIcon(QIcon(str(icon_path)))

    # instância única: abrir de novo só traz a janela existente para a frente
    single_name = "A_Media_Presenter_TP_Auto_single"
    probe = QLocalSocket()
    probe.connectToServer(single_name)
    if probe.waitForConnected(300):
        probe.write(b"show")
        probe.flush()
        probe.waitForBytesWritten(300)
        return 0
    QLocalServer.removeServer(single_name)
    single_server = QLocalServer()
    single_server.listen(single_name)

    url = _start_internal_server()
    threading.Thread(target=preload_model, daemon=True).start()

    profile = QWebEngineProfile("tp-auto", qt_app)
    base_dir = Path.home() / "Documents" / "A_Media_Presenter_TP_Auto" / "webprofile"
    try:
        base_dir.mkdir(parents=True, exist_ok=True)
        profile.setPersistentStoragePath(str(base_dir))
        profile.setCachePath(str(base_dir / "cache"))
    except Exception:
        pass
    profile.setPersistentCookiesPolicy(
        QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies)
    settings = profile.settings()
    settings.setAttribute(
        QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
    settings.setAttribute(
        QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
    settings.setAttribute(
        QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, True)

    downloads_dir = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.DownloadLocation) or str(Path.home() / "Downloads")

    def _on_download(item):
        try:
            item.setDownloadDirectory(downloads_dir)
            item.accept()
        except Exception:
            pass
    profile.downloadRequested.connect(_on_download)

    telao = {"window": None}

    class Page(QWebEnginePage):
        def acceptNavigationRequest(self, nav_url, nav_type, is_main_frame):
            # links externos (redes do desenvolvedor) abrem no navegador do
            # sistema; o programa em si nunca sai da janela
            host = nav_url.host()
            if nav_url.scheme() in ("http", "https") and host not in ("127.0.0.1", "localhost"):
                QDesktopServices.openUrl(nav_url)
                return False
            return super().acceptNavigationRequest(nav_url, nav_type, is_main_frame)

        def createWindow(self, win_type):
            # window.open interno (ex.: telão em modo dev) vira janela do programa
            win = QMainWindow()
            view = QWebEngineView(win)
            view.setPage(Page(profile, view))
            win.setCentralWidget(view)
            win.setWindowTitle(APP_NAME + " — Telão")
            if icon_path.exists():
                win.setWindowIcon(QIcon(str(icon_path)))
            _wire_fullscreen(win, view)
            win.resize(1280, 720)
            win.show()
            win._view = view  # mantém referência viva
            return view.page()

    def _wire_fullscreen(win, view):
        def _fs(req):
            try:
                req.accept()
                if req.toggleOn():
                    win.showFullScreen()
                else:
                    win.showNormal()
            except Exception:
                pass
        view.page().fullScreenRequested.connect(_fs)

    def _screens_data():
        screens = []
        primary = QGuiApplication.primaryScreen()
        for scr in QGuiApplication.screens():
            geo, avail = scr.geometry(), scr.availableGeometry()
            screens.append({
                "label": scr.name(), "width": geo.width(), "height": geo.height(),
                "availLeft": avail.x(), "availTop": avail.y(),
                "availWidth": avail.width(), "availHeight": avail.height(),
                "isPrimary": scr is primary,
            })
        return screens

    def _refresh_screens():
        global _DESKTOP_SCREENS
        _DESKTOP_SCREENS = _screens_data()

    _refresh_screens()
    qt_app.screenAdded.connect(lambda *_: _refresh_screens())
    qt_app.screenRemoved.connect(lambda *_: _refresh_screens())

    class MainWindow(QMainWindow):
        def closeEvent(self, event):
            # fechar a janela encerra o programa (servidor interno junto)
            try:
                if telao["window"] is not None:
                    telao["window"].close()
            except Exception:
                pass
            if _server is not None:
                _server.should_exit = True
            super().closeEvent(event)

    window = MainWindow()
    window.setWindowTitle(APP_NAME)
    if icon_path.exists():
        window.setWindowIcon(QIcon(str(icon_path)))
    view = QWebEngineView(window)
    view.setPage(Page(profile, view))
    view.page().setBackgroundColor(QColor("#0d1117"))
    _wire_fullscreen(window, view)
    window.setCentralWidget(view)
    window.resize(1440, 900)
    view.load(QUrl(url + "/"))
    window.showMaximized()

    def _raise_window():
        window.showMaximized()
        window.raise_()
        window.activateWindow()
    single_server.newConnection.connect(
        lambda: (single_server.nextPendingConnection(), _raise_window()))

    def _open_telao(screen_idx):
        screens = QGuiApplication.screens()
        if not screens:
            return
        idx = screen_idx if isinstance(screen_idx, int) and 0 <= screen_idx < len(screens) else 0
        scr = screens[idx]
        if telao["window"] is None:
            win = QMainWindow()
            tview = QWebEngineView(win)
            tview.setPage(Page(profile, tview))
            tview.page().setBackgroundColor(QColor("#05070a"))
            _wire_fullscreen(win, tview)
            win.setCentralWidget(tview)
            win.setWindowTitle(APP_NAME + " — Telão")
            if icon_path.exists():
                win.setWindowIcon(QIcon(str(icon_path)))
            win._view = tview
            orig_close = win.closeEvent
            def _close_event(event, _orig=orig_close):
                _TELAO_OPEN["open"] = False
                telao["window"] = None
                _orig(event)
            win.closeEvent = _close_event
            telao["window"] = win
            tview.load(QUrl(url + "/telao"))
        win = telao["window"]
        win.setGeometry(scr.geometry())
        win.showFullScreen()
        win.raise_()
        _TELAO_OPEN["open"] = True

    def _poll():
        # comandos do moderador (abrir/fechar telão) + botão Encerrar
        action = _TELAO_CMD.get("action")
        if action == "open":
            _TELAO_CMD["action"] = None
            _open_telao(_TELAO_CMD.get("screen"))
        elif action == "close":
            _TELAO_CMD["action"] = None
            if telao["window"] is not None:
                telao["window"].close()
        if _server is not None and _server.should_exit:
            qt_app.quit()

    timer = QTimer()
    timer.timeout.connect(_poll)
    timer.start(250)
    return qt_app.exec()


if __name__ == "__main__":
    _setup_logging()
    if "--browser" in sys.argv:
        # só para desenvolvimento/teste: o programa entregue é a janela desktop
        import webbrowser
        _url = _start_internal_server()
        threading.Thread(target=preload_model, daemon=True).start()
        print(f"\n{APP_NAME} v{VERSION} — {_url} (modo dev)", flush=True)
        webbrowser.open(_url)
        while _server is not None and not _server.should_exit:
            time.sleep(0.5)
    else:
        sys.exit(_run_desktop())

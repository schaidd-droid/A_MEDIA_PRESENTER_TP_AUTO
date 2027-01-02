"""Testes rápidos: import, endpoints, agrupamento, porta livre, ffmpeg."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app as tp
from fastapi.testclient import TestClient

c = TestClient(tp.app)
r = c.get("/"); assert r.status_code == 200 and "Teleprompter" in r.text, r.status_code
r = c.get("/logo.png"); assert r.status_code == 200 and len(r.content) > 1000
r = c.get("/api/job/inexistente"); assert r.status_code == 404
r = c.post("/api/upload", files={"file": ("x.txt", b"0" * 2000, "text/plain")})
assert r.status_code == 400, r.status_code
words = [{"word": w, "start": i * 0.4, "end": i * 0.4 + 0.3}
         for i, w in enumerate("ola mundo teste de linha do teleprompter".split())]
lines = tp.group_words_into_lines(words)
assert lines and "ola" in lines[0]["text"], lines
port = tp._random_port(); assert port > 0, port
assert tp.FFMPEG_EXE, "ffmpeg"
print("OK test_app: import, /, /logo.png, 404, upload inválido, linhas, porta aleatória", port, "ffmpeg", tp.FFMPEG_EXE)

# --- MP4 real curto: 1920x1080 H.264/AAC, áudio + letra sincronizada ---
import subprocess, time, pathlib
audio = pathlib.Path(tp.UPLOAD_DIR) / "teste_mp4.wav"
subprocess.run([tp.FFMPEG_EXE, "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                "-ar", "44100", "-ac", "2", str(audio)], check=True,
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
def _ln(text, start, end):
    ws = text.split(); step = (end - start) / len(ws)
    return {"text": text, "start": start, "end": end,
            "words": [{"word": w, "start": start + i * step, "end": start + (i + 1) * step}
                      for i, w in enumerate(ws)]}
tp.OUTPUT_VIDEO_DIR = pathlib.Path(tp.UPLOAD_DIR) / "videos_finais_teste"
tp.JOBS["teste_mp4"] = {"audio_path": str(audio), "audio_ext": ".wav", "filename": "teste.mp3",
    "result": {"duration": 3.0, "lines": [_ln("primeira linha da musica", 0.0, 1.5),
                                          _ln("segunda linha sincronizada", 1.5, 3.0)]}}
r = c.post("/api/job/teste_mp4/video", json={"width": 1920, "height": 1080, "fps": 30})
assert r.status_code == 200 and r.json()["status"] == "rendering", r.text
for _ in range(120):
    st = c.get("/api/job/teste_mp4/video/status").json()
    if st["status"] in ("done", "error"): break
    time.sleep(0.5)
assert st["status"] == "done" and st["progress"] == 100.0, st
assert st["path"].endswith("teste_tp.mp4") and pathlib.Path(st["path"]).exists(), st
assert st["folder"] == str(tp.OUTPUT_VIDEO_DIR), st
r = c.get("/api/video/teste_mp4"); assert r.status_code == 200 and len(r.content) > 10000
mp4 = pathlib.Path(tp.VIDEO_DIR) / "teste_mp4.mp4"
info = subprocess.run([tp.FFMPEG_EXE, "-i", str(mp4)], capture_output=True, text=True).stderr
assert "1920x1080" in info and "h264" in info and "aac" in info, info
print("OK MP4:", mp4.stat().st_size, "bytes", [l.strip() for l in info.splitlines() if "Stream" in l])
# v0.4.1: canto superior esquerdo do MP4 final limpo (sem nome do programa)
frame = pathlib.Path(tp.VIDEO_DIR) / "teste_mp4_frame.png"
subprocess.run([tp.FFMPEG_EXE, "-y", "-ss", "0.5", "-i", str(mp4), "-frames:v", "1", str(frame)],
               check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
from PIL import Image
corner = Image.open(frame).convert("RGB").crop((0, 0, 800, 110))
bright = sum(1 for px in corner.getdata() if max(px) > 60)
assert bright == 0, f"canto superior esquerdo com {bright} pixels claros (nome do programa?)"
print("OK v0.4.1 MP4 sem nome no canto superior esquerdo; UI/logo mantidos")

# --- Regressão metadata_errors: decodificação sem PyAV + pin av<19 ---
arr = tp._load_audio_16k(str(audio))
assert arr.dtype.name == "float32" and 47000 < len(arr) < 49000, (arr.dtype, len(arr))
req = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "requirements.txt")).read()
assert "av>=17.1,<19" in req and "faster-whisper==1.2.1" in req, req
print("OK regressão metadata_errors: _load_audio_16k", len(arr), "amostras; pin av<19 presente")

# --- v0.3: upload assíncrono c/ status, UI óbvia, fallback poucas palavras ---
html = c.get("/").text
for frag in ["Letra completa", "btnPlayBig", "Gerar MP4 1080p", "Transcrever de novo",
             "1 · Carregar a música", "loadBar"]:
    assert frag in html, frag
orig = tp.transcribe_audio
tp.transcribe_audio = lambda path, language=None, progress_cb=None, **kw: (
    progress_cb("Transcrevendo a música…", 50, 3) if progress_cb else None,
    {"text": "ola mundo de novo", "language": "pt", "language_probability": 0.9,
     "duration": 10.0, "warning": None, "attempts": [],
     "words": [{"word": w, "start": i, "end": i + 0.5}
               for i, w in enumerate("ola mundo de novo".split())],
     "lines": []})[1]
try:
    r = c.post("/api/upload", files={"file": ("musica.mp3", b"0" * 5000, "audio/mpeg")})
    assert r.status_code == 200 and r.json()["status"] in ("transcribing", "done"), r.text
    jid = r.json()["job_id"]
    for _ in range(50):
        st = c.get(f"/api/job/{jid}/status").json()
        if st["status"] == "done": break
        time.sleep(0.1)
    assert st["status"] == "done" and st["word_count"] == 4 and st["line_count"] >= 1, st
finally:
    tp.transcribe_audio = orig
# escada de fallback: 1ª passada só "You" -> tenta de novo e aproveita a melhor
calls = []
def fake_run(model, audio, lang, vad, cb, stage, **kw):
    calls.append((lang, vad))
    if len(calls) == 1:
        return ([{"word": "You", "start": 0, "end": 0.5}], "You",
                type("I", (), {"language": "en", "language_probability": 0.4, "duration": 160.0})())
    ws = [{"word": f"palavra{i}", "start": i * 2.0, "end": i * 2.0 + 0.5} for i in range(80)]
    return ws, " ".join(w["word"] for w in ws), \
        type("I", (), {"language": "en", "language_probability": 0.9, "duration": 160.0})()
orig_run, orig_model = tp._run_whisper, tp.get_model
tp._run_whisper, tp.get_model = fake_run, lambda *a, **kw: object()
try:
    r = tp.transcribe_audio(str(audio), language=None)
    assert len(calls) >= 2 and len(r["words"]) == 80 and r["warning"] is None, (calls, len(r["words"]))
finally:
    tp._run_whisper, tp.get_model = orig_run, orig_model
print("OK v0.3: status assíncrono, UI letra completa/Play/MP4, fallback pós-'You'", calls)

def test_v04():
    from fastapi.testclient import TestClient
    import app as A
    c=TestClient(A.app)
    html=c.get("/").text
    for needle in ["btnBlackout","Desligar telão","screenSelect","getScreenDetails","btnExportPdf","btnDev","Desenvolvedor","btnQuit","--font-scale","BroadcastChannel"]:
        assert needle in html, needle
    assert "calc(1.85rem * var(--font-scale))" in html
    assert c.get("/telao").status_code==200 and "BroadcastChannel" in c.get("/telao").text
    A.JOBS["pdfjob"]={"filename":"musica.mp3","audio_path":"x","audio_ext":".mp3","result":{"language":"pt","duration":65,"lines":[{"text":"linha um da letra","start":0,"end":2,"words":[]},{"text":"linha dois","start":3,"end":5,"words":[]}],"words":[],"text":"linha um linha dois"}}
    r=c.get("/api/export/pdfjob/pdf"); assert r.status_code==200 and r.content[:4]==b"%PDF", r.status_code
    print("v0.4 OK")
test_v04()

# --- v0.4.2: faixa de progresso do MP4 bem visível, % grande ---
assert tp.VERSION == "0.8", tp.VERSION
html = c.get("/").text
for frag in ['id="mp4Progress"', 'id="mp4ProgressPct"', 'id="mp4ProgressBar"',
             'id="mp4ProgressTrack"', 'role="progressbar"', "showMp4Progress",
             "font-size:3.2rem", "height:34px", "v0.8",
             "btnBig.disabled=true", "Quadro "]:
    assert frag in html, frag
print("OK v0.4.2: faixa de progresso MP4 visível, % grande (3.2rem), barra 34px")


# --- v0.5: qualidade medium/small, PT forçado, vocabulário, dicionário, editor ---
def _W(txt, prob=0.5):
    return [{"word": w, "start": i, "end": i + .5, "prob": prob}
            for i, w in enumerate(txt.split())]
ws, corr = tp.correct_pt_words(_W("peguei a basoura e fui barrendo o chão"))
assert " ".join(w["word"] for w in ws) == "peguei a vassoura e fui varrendo o chão", ws
assert {c["para"] for c in corr} == {"vassoura", "varrendo"}, corr
ws, corr = tp.correct_pt_words(_W("vasolra na mão meu coracao"))
assert [w["word"] for w in ws] == ["vassoura", "na", "mão", "meu", "coração"], ws
# nome próprio e inglês comum intocados; palavra confiante intocada
ws, corr = tp.correct_pt_words(_W("Alan e Renata cantando Blackbird love"))
assert corr == [] and ws[0]["word"] == "Alan", (ws, corr)
ws, corr = tp.correct_pt_words(_W("the blackbird singing tonight", prob=0.4))
assert corr == [], corr
ws, corr = tp.correct_pt_words(_W("basoura barrendo", prob=0.95))
assert corr == [], corr
assert tp._quality_profile("qualidade")["model"] == "medium"
assert tp._quality_profile("qualidade")["beam_size"] >= 5
assert tp._quality_profile("rapida")["model"] == "base"
assert tp._quality_profile("equilibrada")["model"] == "small"
assert tp._quality_profile(None)["model"] == "small", "padrao equilibrado"
prompt = tp.build_initial_prompt("pt", "vassoura, varrendo")
assert "português brasileiro" in prompt and "vassoura" in prompt, prompt
html = c.get("/").text
for frag in ['id="qualitySelect"', "Qualidade alta", "medium", 'id="vocabInput"',
             "Português (forçar)", 'id="correctionsBox"', "btnReplaceAll",
             "Trocar em toda a letra", "btnSaveMp4", "btnSavePdf",
             "Nenhuma transcrição de música é 100%", "dblclick"]:
    assert frag in html, frag
# editor: salvar linha corrigida redistribui palavras (karaoke/MP4 acompanham)
tp.JOBS["editjob"] = {"filename": "m.mp3", "audio_path": "x", "audio_ext": ".mp3",
    "result": {"language": "pt", "duration": 4, "words": [], "text": "",
               "lines": [{"text": "basoura barrendo", "start": 0, "end": 2,
                          "words": _W("basoura barrendo")}]}}
r = c.put("/api/job/editjob/lines", json={"lines": [
    {"text": "vassoura varrendo o chão", "start": 0, "end": 3,
     "words": _W("basoura barrendo")}]})
assert r.status_code == 200, r.text
ln = r.json()["lines"][0]
assert ln["text"] == "vassoura varrendo o chão"
assert [w["word"] for w in ln["words"]] == ["vassoura", "varrendo", "o", "chão"], ln
assert ln["words"][-1]["end"] == 3.0, ln
# upload repassa qualidade/vocabulário/idioma p/ a transcrição
seen = {}
orig2 = tp.transcribe_audio
def fake_tr(path, language=None, progress_cb=None, quality=None, vocab=""):
    seen.update(language=language, quality=quality, vocab=vocab)
    return {"text": "vassoura varrendo", "language": "pt",
            "language_probability": 0.9, "duration": 5.0, "warning": None,
            "attempts": [], "corrections": [{"de": "basoura", "para": "vassoura"}],
            "quality": quality, "model": "medium",
            "words": _W("vassoura varrendo"), "lines": []}
tp.transcribe_audio = fake_tr
try:
    r = c.post("/api/upload?language=pt&quality=qualidade&vocab=vassoura",
               files={"file": ("m.mp3", b"0" * 5000, "audio/mpeg")})
    jid = r.json()["job_id"]
    for _ in range(50):
        st = c.get(f"/api/job/{jid}/status").json()
        if st["status"] == "done": break
        time.sleep(0.1)
    assert st["status"] == "done" and st["corrections"], st
    assert seen == {"language": "pt", "quality": "qualidade", "vocab": "vassoura"}, seen
finally:
    tp.transcribe_audio = orig2
print("OK v0.5: medium/small, PT forçado, vocabulário, dicionário basoura->vassoura/barrendo->varrendo, editor+regenerar")

# --- v0.6: PDF acentuado, sem JSON, sem console, padrão equilibrado ---
html = c.get("/").text
assert "btnExportJson" not in html and ">JSON<" not in html
assert c.get("/api/export/pdfjob/json").status_code == 404
assert "Equilibrada" in html and "tpQualityV6" in html and "XMLHttpRequest" in html
tp.JOBS["pdfjob2"]={"filename":"Música da Vassoura (ao vivo).mp3","audio_path":"x","audio_ext":".mp3",
  "result":{"language":"pt","duration":180,"lines":[{"text":"varrendo com a vassoura coração","start":1.2,"end":3,"words":[]}],"words":[],"text":"x"}}
r=c.get("/api/export/pdfjob2/pdf")
assert r.status_code==200 and r.content[:4]==b"%PDF" and len(r.content)>5000, (r.status_code, r.text[:200])
assert "filename*=UTF-8''" in r.headers["content-disposition"], r.headers["content-disposition"]
r=c.get("/api/export/pdfjob2/txt"); assert r.status_code==200, r.status_code
for fmt in ["srt","vtt"]:
    assert c.get(f"/api/export/pdfjob2/{fmt}").status_code==404, fmt
# job nao pronto -> 409 visivel, nao 500
tp.JOBS["pending"]={"filename":"m.mp3","audio_path":"x","audio_ext":".mp3","result":None,"status":"transcribing"}
assert c.get("/api/export/pending/pdf").status_code==409
assert c.put("/api/job/pending/lines",json={"lines":[]}).status_code==409
# subprocess sem console no Windows
src=open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"app.py")).read()
assert src.count("_no_window_kwargs()")>=3 and "CREATE_NO_WINDOW" in src
assert "pydub" not in src
assert c.get("/api/health").json()["version"]=="0.8"
assert c.get("/api/model/status").status_code==200
for wf in ["build-windows.yml","build-macos.yml"]:
    w=open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"upload","workflows",wf)).read()
    assert "--windowed" in w and "--noconsole" in w, wf
print("OK v0.6: PDF com acento baixa, sem JSON, CREATE_NO_WINDOW, equilibrada padrao, 409 visivel")

assert "position:sticky" in html and "setStickyOffsets" in html and "--sticky-toolbar" in html
print("OK v0.6 sticky: controles superiores fixos ao rolar")


# --- v0.7: desktop offline, dock fixo Play/MP4, sem SRT/VTT, MP4 em pasta clara ---
html = c.get("/").text
for frag in ['id="dock"', 'id="mp4Actions"', 'id="mp4Path"', "Abrir pasta", "Abrir vídeo",
             "Documentos/A_Media_Presenter_TP_Auto/Videos", "programa offline"]:
    assert frag in html, frag
assert "btnExportSrt" not in html and "btnExportVtt" not in html
assert ">SRT<" not in html and ">VTT<" not in html and "localStorage" not in html
# dock depois do </main> (fixo no rodapé, fora da área que rola)
assert html.index('id="dock"') > html.index("</main>")
assert html.index('id="playerBar"') > html.index('id="dock"')
assert html.index('id="mp4Progress"') > html.index('id="dock"')
# ajustes persistentes em arquivo (porta aleatória não perde idioma/fonte)
import tempfile as _tf
tp.SETTINGS_FILE = pathlib.Path(_tf.mkdtemp()) / "settings.json"
r = c.post("/api/settings", json={"tpLang": "pt", "tpFontScale": 1.3, "lixo": 1})
assert r.status_code == 200 and r.json()["settings"] == {"tpLang": "pt", "tpFontScale": 1.3}, r.text
assert '"tpLang": "pt"' in c.get("/").text
# telas/telão nativos (sem Qt no teste: desktop=False, comandos registrados)
assert c.get("/api/screens").json() == {"desktop": False, "screens": []}
assert c.post("/api/telao/open", json={"screen": 1}).status_code == 200
assert tp._TELAO_CMD == {"action": "open", "screen": 1}
assert c.post("/api/telao/close").status_code == 200
assert tp._TELAO_CMD["action"] == "close"
# abrir pasta/vídeo do MP4 gerado (captura sem abrir de verdade)
opened = []
orig_open = tp._open_path
tp._open_path = lambda p: opened.append(str(p))
try:
    assert c.post("/api/job/teste_mp4/video/open-folder").status_code == 200
    assert c.post("/api/job/teste_mp4/video/open-file").status_code == 200
    assert opened[0] == str(tp.OUTPUT_VIDEO_DIR) and opened[1].endswith("teste_tp.mp4"), opened
    assert c.post("/api/job/inexistente/video/open-file").status_code == 404
finally:
    tp._open_path = orig_open
# janela desktop no código: QWebEngine, maximizada, porta aleatória, sem URL fixa
assert "QWebEngineView" in src and "showMaximized" in src and "_random_port" in src
assert "8765" not in src and "QLocalServer" in src and "downloadRequested" in src
assert "PySide6" in req
for wf in ["build-windows.yml", "build-macos.yml"]:
    w = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "upload", "workflows", wf)).read()
    assert "--collect-all PySide6" in w and "--windowed" in w and "--noconsole" in w, wf
print("OK v0.7: desktop QWebEngine maximizado, dock fixo Play/MP4, sem SRT/VTT, MP4 em", tp.OUTPUT_VIDEO_DIR)


# --- v0.8: rolagem suave + centro somente branco, sem fundo colorido ---
html = c.get("/").text
telao = c.get("/telao").text
for page in (html, telao):
    assert ".line.current" in page and "color: #fff" in page or "color:#fff" in page
    assert "background: transparent" in page or "background:transparent" in page
    assert "rgba(63,185,80,.12)" not in page
    assert "smootherstep" in page and "scrollFraction" in page
    assert "kw.done" in page and "text-decoration:underline" in page or "text-decoration: underline" in page
assert "requestAnimationFrame(frame)" in telao and "baseTime" in telao  # telão extrapola entre sincronizações
assert "Math.exp(-dt/.09)" in html and "Math.exp(-dt/.09)" in telao
assert "transition: transform 0.1s linear" not in html
assert "transition:transform .1s linear" not in telao
_lines = [{"start": 0}, {"start": 4}, {"start": 6}]
assert tp._scroll_fraction(_lines, 0) == (0, 0.0)
assert tp._scroll_fraction(_lines, 2.6) == (0, 0.0)
_mid = tp._scroll_fraction(_lines, 3.3)[1]
assert 0.49 < _mid < 0.51, _mid
assert tp._scroll_fraction(_lines, 4) == (1, 1.0)
assert tp._scroll_fraction(_lines, 6) == (2, 2.0)
# MP4: nenhum retângulo verde atrás da linha do centro no quadro gerado
_frame = Image.open(frame).convert("RGB")
_center_band = _frame.crop((300, 470, 1700, 610))
_green_bg = sum(1 for px in _center_band.getdata()
                if px[1] > 55 and px[1] > px[0] + 18 and px[1] > px[2] + 18)
assert _green_bg == 0, f"fundo verde no centro do MP4: {_green_bg} pixels"
_src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")).read()
assert "fill=(24,42,30)" not in _src and "(210,168,255)" not in _src
print("OK v0.8: rolagem contínua UI/telão/MP4, centro branco sem fundo, karaoke sublinhado")

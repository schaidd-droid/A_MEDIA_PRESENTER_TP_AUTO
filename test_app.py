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
assert "-->" in tp.lines_to_srt(lines, 10) and "WEBVTT" in tp.lines_to_vtt(lines, 10)
port = tp._free_port(8765); assert 8765 <= port < 8785, port
assert tp.FFMPEG_EXE, "ffmpeg"
print("OK test_app: import, /, /logo.png, 404, upload inválido, linhas, SRT/VTT, porta", port, "ffmpeg", tp.FFMPEG_EXE)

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
tp.transcribe_audio = lambda path, language=None, progress_cb=None: (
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
def fake_run(model, audio, lang, vad, cb, stage):
    calls.append((lang, vad))
    if len(calls) == 1:
        return ([{"word": "You", "start": 0, "end": 0.5}], "You",
                type("I", (), {"language": "en", "language_probability": 0.4, "duration": 160.0})())
    ws = [{"word": f"palavra{i}", "start": i * 2.0, "end": i * 2.0 + 0.5} for i in range(80)]
    return ws, " ".join(w["word"] for w in ws), \
        type("I", (), {"language": "en", "language_probability": 0.9, "duration": 160.0})()
orig_run, orig_model = tp._run_whisper, tp.get_model
tp._run_whisper, tp.get_model = fake_run, lambda: object()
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
    assert "calc(1.7rem * var(--font-scale))" in html
    assert c.get("/telao").status_code==200 and "BroadcastChannel" in c.get("/telao").text
    A.JOBS["pdfjob"]={"filename":"musica.mp3","audio_path":"x","audio_ext":".mp3","result":{"language":"pt","duration":65,"lines":[{"text":"linha um da letra","start":0,"end":2,"words":[]},{"text":"linha dois","start":3,"end":5,"words":[]}],"words":[],"text":"linha um linha dois"}}
    r=c.get("/api/export/pdfjob/pdf"); assert r.status_code==200 and r.content[:4]==b"%PDF", r.status_code
    print("v0.4 OK")
test_v04()

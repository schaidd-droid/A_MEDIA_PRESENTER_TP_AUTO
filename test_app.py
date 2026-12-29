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

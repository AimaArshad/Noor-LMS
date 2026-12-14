"""Run from the repo root: python apply_docker_fixes.py
Frontend image: Node 20 -> 22 (Vite needs 22.12+). Backend image: create the Whisper cache folder owned by 'app'."""
import pathlib
def edit(path, old, new):
    p = pathlib.Path(path); raw = p.read_bytes().decode("utf-8"); crlf = "\r\n" in raw
    s = raw.replace("\r\n", "\n")
    if new in s: print(path, "already fixed"); return
    if old not in s: print(path, "- pattern not found, edit by hand"); return
    s = s.replace(old, new)
    p.write_bytes((s.replace("\n", "\r\n") if crlf else s).encode("utf-8")); print(path, "patched")
edit("frontend/Dockerfile", "FROM node:20-alpine AS base", "FROM node:22-alpine AS base")
edit("backend/Dockerfile", "mkdir -p /app/storage/audiobooks /app/tts_cache &&", "mkdir -p /app/storage/audiobooks /app/tts_cache /app/whisper_cache &&")

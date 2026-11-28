"""Signed HTTP authorization boundary around the UNMODIFIED historical app.

Run uvicorn integrations.chatgpt.amvera:app. No game modules are monkey-patched.
Ownership and replay records are separate from engine state and snapshots.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from contextlib import contextmanager

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import FastAPI, Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Match

from app.main import app as engine
from app import storage

HERE = Path(__file__).resolve().parent
PUBLIC_KEY = os.getenv('ROMAN21_PUBLIC_KEY') or (HERE / 'public-key.txt').read_text().strip()
KEY = Ed25519PublicKey.from_public_bytes(base64.urlsafe_b64decode(PUBLIC_KEY + '==='))
FINGERPRINT = hashlib.sha256(base64.urlsafe_b64decode(PUBLIC_KEY + '===')).hexdigest()
app = FastAPI(title='Roman2.1AI transport', docs_url=None, redoc_url=None, openapi_url=None)


@contextmanager
def db():
    root = storage.DATA_DIR / 'roman21_transport'
    root.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(root / 'access.sqlite', timeout=30)
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('CREATE TABLE IF NOT EXISTS owners (kind TEXT, resource TEXT, subject TEXT NOT NULL, PRIMARY KEY(kind,resource))')
    conn.execute('CREATE TABLE IF NOT EXISTS nonces (nonce TEXT PRIMARY KEY, expires INTEGER NOT NULL)')
    try:
        with conn:
            yield conn
    finally:
        conn.close()


class Denied(Exception):
    def __init__(self, status: int, detail: str):
        self.status, self.detail = status, detail


def safe_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[\w.-]{1,128}', value, re.UNICODE) or '..' in value or value == '.':
        raise Denied(422, 'Unsafe resource identifier')
    return value


def owned(conn, kind, resource, subject):
    row = conn.execute('SELECT subject FROM owners WHERE kind=? AND resource=?', (kind, resource)).fetchone()
    if not row or row[0] != subject:
        raise Denied(404, 'Resource not found')


def reserve(conn, kind, resource, subject, existing=False):
    resource = safe_id(resource)
    # First caller must never claim an unowned historical resource by guessing ID.
    row = conn.execute('SELECT subject FROM owners WHERE kind=? AND resource=?', (kind, resource)).fetchone()
    if row:
        if row[0] != subject:
            raise Denied(404, 'Resource not found')
        return
    if existing:
        raise Denied(404, 'Resource not found')
    conn.execute('INSERT OR IGNORE INTO owners VALUES (?,?,?)', (kind, resource, subject))
    owned(conn, kind, resource, subject)


def verify(request, body):
    subject = request.headers.get('x-roman21-subject', '')
    timestamp = request.headers.get('x-roman21-timestamp', '')
    nonce = request.headers.get('x-roman21-nonce', '')
    signature = request.headers.get('x-roman21-signature', '')
    if not subject or len(subject) > 256 or re.search(r'[\x00-\x1f]', subject):
        raise Denied(401, 'Signed transport authentication required')
    if not re.fullmatch(r'\d{10,12}', timestamp) or abs(time.time() - int(timestamp)) > 60:
        raise Denied(401, 'Signature expired or invalid')
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,128}', nonce):
        raise Denied(401, 'Invalid request nonce')
    target = request.scope['raw_path'].decode('ascii')
    if request.scope['query_string']:
        target += '?' + request.scope['query_string'].decode('ascii')
    canonical = '\n'.join([request.method, target, timestamp, nonce, subject, hashlib.sha256(body).hexdigest()])
    try:
        KEY.verify(base64.b64decode(signature + '=' * (-len(signature) % 4), altchars=b'-_', validate=True), canonical.encode())
    except (InvalidSignature, ValueError):
        raise Denied(401, 'Invalid signature')
    with db() as conn:
        conn.execute('DELETE FROM nonces WHERE expires < ?', (int(time.time()),))
        try:
            conn.execute('INSERT INTO nonces VALUES (?,?)', (nonce, int(time.time()) + 180))
        except sqlite3.IntegrityError:
            raise Denied(401, 'Request replay rejected')
    return subject


def match_route(scope):
    for route in engine.routes:
        match, child = route.matches(scope)
        if match == Match.FULL:
            return getattr(route, 'operation_id', ''), child.get('path_params', {})
    raise Denied(404, 'Route not found')


def authorize(op, params, body, subject):
    data = {}
    if body:
        try:
            data = json.loads(body)
        except (ValueError, UnicodeError):
            raise Denied(422, 'Invalid JSON body')
        if not isinstance(data, dict):
            raise Denied(422, 'Expected object body')
    with db() as conn:
        for param, kind in [('session_id','session'),('draft_id','draft'),('novel_id','novel')]:
            if param in params:
                owned(conn, kind, safe_id(params[param]), subject)
        if op == 'getNovelReadChunk':
            owned(conn, 'read', safe_id(params['read_id']), subject)
        if op == 'createSession':
            owned(conn, 'novel', safe_id(data.get('novel_id')), subject)
        if op in {'createNovelDraft','saveNovel','saveNovelRaw'}:
            source = data
            if op == 'saveNovelRaw':
                try:
                    source = json.loads(data.get('template_json', ''))
                except (ValueError, TypeError):
                    raise Denied(422, 'Invalid template_json')
                if not isinstance(source, dict):
                    raise Denied(422, 'Expected template object')
            novel_id = safe_id(source.get('novel_id'))
            reserve(conn, 'novel', novel_id, subject, (storage.LIBRARY_DIR / f'{novel_id}.json').exists())
    return data


def register_resources(op, data, subject):
    with db() as conn:
        for key, kind in [('session_id','session'),('draft_id','draft')]:
            if key in data and op in {'createSession','createSessionFromDraft','createNovelDraft'}:
                reserve(conn, kind, data[key], subject)
        if op in {'prepareDraftRead','prepareNovelRead'} and 'read_id' in data:
            reserve(conn, 'read', data['read_id'], subject)


@app.middleware('http')
async def boundary(request: Request, call_next):
    path = request.url.path
    try:
        if path == '/__roman21__/status' and request.method == 'GET':
            response = JSONResponse({'transport_version':'1','key_fingerprint':FINGERPRINT,'engine':'preserved','ownership':'enforced'})
        elif path in {'/health','/openapi.json'} and request.method == 'GET':
            response = await call_next(request)
        else:
            body = await request.body()
            if len(body) > 8 * 1024 * 1024:
                raise Denied(413, 'Transport request limit exceeded')
            subject = verify(request, body)
            op, params = match_route(request.scope)
            authorize(op, params, body, subject)
            response = await call_next(request)
            # Buffer only the existing engine response, without changing its content.
            raw = b''.join([part async for part in response.body_iterator])
            if 200 <= response.status_code < 300:
                payload = json.loads(raw)
                register_resources(op, payload, subject)
                if op == 'listNovels':
                    with db() as conn:
                        allowed = {row[0] for row in conn.execute('SELECT resource FROM owners WHERE kind=? AND subject=?', ('novel',subject))}
                    payload['novels'] = [item for item in payload.get('novels', []) if item.get('novel_id') in allowed]
                    raw = json.dumps(payload, ensure_ascii=False).encode()
            headers = dict(response.headers)
            headers.pop('content-length', None)
            response = Response(raw, status_code=response.status_code, headers=headers, media_type=response.media_type)
    except Denied as error:
        response = JSONResponse({'detail':error.detail},status_code=error.status)
    response.headers['x-roman21-transport'] = '1'
    response.headers['cache-control'] = 'no-store'
    return response


app.mount('/', engine)

"""Build only the remote transport; never rewrite the preserved engine."""
import hashlib
import json
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
CHUNK_TOOLS = {'getRuntimeChunk', 'getNovelReadChunk', 'getTurnPacketChunk', 'getCharacterBundleChunk', 'getAuditSnapshotChunk'}
CHUNK_OUTPUT = {
    'type': 'object',
    'properties': {
        'content': {'type': 'string', 'minLength': 1, 'description': 'Complete original chunk text, without truncation or summarization.'},
        'chunk_index': {'type': 'integer', 'minimum': 0},
        'chunk_count': {'type': 'integer', 'minimum': 1},
        'all_chunks_read': {'type': 'boolean'},
        'session_id': {'type': 'string'}, 'character_id': {'type': 'string'},
        'read_id': {'type': 'string'}, 'packet_id': {'type': 'string'}, 'audit_id': {'type': 'string'},
        'source_type': {'type': ['string', 'null']}, 'source_id': {'type': ['string', 'null']},
        'next_chunk_index': {'type': ['integer', 'null']},
    },
    'required': ['content', 'chunk_index', 'chunk_count'],
    'additionalProperties': True,
}


def build():
    preservation = json.loads((HERE / 'preservation.json').read_text())
    for path, expected in preservation['sha256'].items():
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == expected, path
    schema = json.loads((HERE / 'openapi.snapshot.json').read_text())
    # Keep the historical Actions surface. Its deliberate exclusions prevent
    # oversized/batched reads from bypassing the original chunk-read protocol.
    action_ids = set(re.findall(r'operationId:\s*(\w+)', (ROOT / 'openapi.yaml').read_text()))
    action_ids.add('getSessionContextStats')

    def resolve(value):
        if isinstance(value, dict):
            if '$ref' in value:
                target = schema
                for part in value['$ref'].split('/')[1:]:
                    target = target[part]
                return resolve(target)
            return {k: resolve(v) for k, v in value.items()}
        if isinstance(value, list):
            return [resolve(v) for v in value]
        return value

    descriptions = {
        'prepareTurn': 'Prepare the next turn with the exact unmodified player input. Read ALL getTurnPacketChunk chunks individually before writing and committing the scene.',
        'commitTurn': 'Persist the scene and extracted memory, chronology, relationships and state. Send the same raw user_input used in prepareTurn. Show the scene only after success. Retry only the exact payload.',
        'getTurnPacketChunk': 'Read one lossless turn-packet chunk. Read every index individually, in order; no batch replacement.',
        'getAuditSnapshotChunk': 'Read one audit-snapshot chunk. Read all indices individually before commitAudit.',
        'getCharacterBundleChunk': 'Read one complete-dossier chunk for an offscreen character. Read all chunks before that character acts.',
        'getRuntimeChunk': 'Read one original runtime chunk. Read all indices before novel creation; do not summarize or truncate.',
        'rollbackLastTurn': 'Only after an explicit player request, undo the latest saved turn with exact expected_turn_number and confirm=true. Never guess or automatically roll back.',
        'createNovelDraft': 'Create the novel draft only after the player explicitly says подтверждаю, after reading the full runtime.',
        'saveDraftToLibrary': 'Publish a verified draft to the engine novel library only on the player’s explicit request.',
        'resumeSession': 'Resume this exact existing persistent session across chats. Never clone or create a replacement session.',
        'recoverSessionCurrent': 'Technical recovery of current state only when required; then resume the same session. Not a gameplay turn.',
    }
    operations = []
    for path, methods in schema['paths'].items():
        for method, op in methods.items():
            name = op['operationId']
            if name not in action_ids:
                continue
            properties, required = {}, []
            for p in op.get('parameters', []):
                properties[p['name']] = resolve(p['schema'])
                if p.get('required'):
                    required.append(p['name'])
            body = resolve(op.get('requestBody', {}).get('content', {}).get('application/json', {}).get('schema', {}))
            properties.update(body.get('properties', {}))
            required.extend(body.get('required', []))
            readonly = method == 'get' and name not in {'getTurnPacketChunk','getAuditSnapshotChunk','getNovelReadChunk','getCharacterBundleChunk','getAuditSnapshot'}
            operations.append({
                'name': name, 'path': path, 'method': method.upper(),
                'parameters': op.get('parameters', []), 'bodyKeys': list(body.get('properties', {})),
                'tool': {'name': name, 'description': descriptions.get(name, op.get('summary', name)) + ' Uses the preserved Roman2.1AI engine on Amvera.',
                         'inputSchema': {'type':'object','properties':properties,'required':list(dict.fromkeys(required)),'additionalProperties':False},
                         'annotations': {'readOnlyHint':readonly,'destructiveHint':name=='rollbackLastTurn','openWorldHint':False}},
            })
            if name in CHUNK_TOOLS:
                operations[-1]['tool']['outputSchema'] = CHUNK_OUTPUT
    out = ROOT / 'dist'
    if out.exists():
        shutil.rmtree(out)
    (out / 'server').mkdir(parents=True)
    (out / '.openai').mkdir()
    shutil.copyfile(ROOT / '.openai/hosting.json', out / '.openai/hosting.json')
    worker = (HERE / 'worker.mjs').read_text()
    (out / 'server/index.js').write_text('const OPERATIONS = ' + json.dumps(operations, ensure_ascii=False, separators=(',', ':')) + ';\n' + worker)
    (HERE / 'operations.json').write_text(json.dumps(operations, ensure_ascii=False, indent=2)+'\n')
    print(f'Built {len(operations)} original-protocol tools; preserved files verified.')


if __name__ == '__main__':
    build()

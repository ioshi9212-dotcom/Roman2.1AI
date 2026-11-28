# Roman2.1AI: cloud connection, version 1

## Preserved historical engine

Reference: `ioshi9212-dotcom/roman_ai`, commit
`1012321022475c20a6622b24f0e06c538fa7cbc3`.
All 92 tracked files in `app/`, `gpt/`, `runtime/`, `state_templates/`, and
`tests/` match that reference by Git Blob SHA. `preservation.json` records
the original blob IDs and SHA-256 of every protected file. `build.py` checks
all SHA-256 values and fails on a change. The original repository was read
only; nothing was pushed there.

No gameplay, prompts, Scene Builder, relationships, NPC autonomy, memory,
chronology, chunk sequence, turn commits, audit gates, recovery, or rollback
logic was changed. Pre-existing runtime compatibility replacements and
pre-existing differences between contracts remain exactly as in the reference.
Even references to Railway inside historical instructions remain untouched.
The reference commit is the provenance criterion; the new transport does not
claim to freeze the current ChatGPT model or reproduce historical model output.

## Technical changes only

* Added `integrations/chatgpt/`: authenticated remote MCP gateway, signed HTTP
  authorization wrapper, ownership records, protocol tests, and build tooling.
* Changed only the Amvera run target in `amvera.yml` from `app.main:app` to
  `integrations.chatgpt.amvera:app`. The latter mounts the original app.
* Added `cryptography>=46,<51` to root dependencies for Ed25519 verification.
* Added `.openai/hosting.json` for the private cloud MCP gateway. The engine
  and novel data continue running on the existing Amvera service at
  `https://roman21ai-yumikofv.mia0.amvera.tech`.
* Added `.gitignore` for builds, temporary tests, caches and private keys.

## Protocol mapping

`openapi.snapshot.json` is the complete live OpenAPI inspected before changes.
`operations.json` records the exact transport mapping. MCP exposes the 27
historical `openapi.yaml` Actions, `getSessionContextStats`, and the technical
read-only `connectionStatus`: 29 tools total. Bodies are forwarded with the
same fields and string values. Player input, scene text, JSON-in-string draft
sections, extracted memory and relationship fields are never edited.

The HTTP-only bulk/direct endpoints excluded from the historical Actions
schema remain excluded from the MCP catalog, including chunk batches and
oversized direct character reads. Their source routes were not removed.
Memory, chronology, relations and repairs use the original packet/commit
contracts, not newly invented stand-alone mechanics.

No gateway automatic retry or commit cache changes engine semantics. Exact
retries use the historical behavior: duplicate prepare reuses the packet;
duplicate commit can be rejected by the original engine without adding a turn.

## Authentication and isolation

1. The private Site authenticates ChatGPT users and authorizes access to the
   gateway. The gateway trusts only the platform-injected Site-scoped identity,
   never a tool argument containing a user identity.
2. Each upstream request is Ed25519-signed over the method, exact encoded
   request target, timestamp, nonce, subject and SHA-256 of the raw body.
3. The Amvera wrapper rejects missing, expired, tampered or replayed requests.
   Public routes are limited to GET health, OpenAPI schema and transport status.
4. A separate SQLite database in `/data/roman21_transport/access.sqlite`
   binds novels, drafts, sessions and global novel-read IDs to authenticated
   subjects. All session descendants inherit the session ownership check.
   Novel lists are filtered by ownership. Knowing another session ID grants no
   access. Novel-ID collisions cannot overwrite another user's data.
5. No gameplay request is sent unless the signed Amvera transport reports
   ready. Missing deployment fails closed; the old public API is never used
   as an unauthenticated fallback.

The private signing key is stored only as the gateway runtime secret
`ROMAN21_SIGNING_KEY`, PKCS#8 DER base64url. Source contains only the raw
Ed25519 public key in `public-key.txt`. Do not deploy `app.main:app` directly,
because doing so bypasses the authorization boundary. Keep Site access private.
Back up both the original data and the separate transport SQLite database.

## Existing sessions

Unowned legacy data is NOT claimable through ChatGPT merely by supplying an
ID. After verifying the actual owner, an Amvera administrator can assign it:

```sh
python -m integrations.chatgpt.assign_legacy --subject EXACT_SITE_SCOPED_USER_ID --kind session --id EXISTING_SESSION_ID
```

Use `connectionStatus` to obtain the signed-in caller's Site-scoped ID.
The command changes only access metadata and refuses to overwrite another
owner. Assign novel/draft separately if needed. It does not clone a session,
reset turns or modify narrative state. Do not expose this command as an MCP tool.

## Build, tests and deployment

```sh
python integrations/chatgpt/build.py
node --test integrations/chatgpt/test_worker.mjs
python -m pytest -q integrations/chatgpt/test_transport.py
python -m pytest -q tests --import-mode=importlib
```

Validated with the historical FastAPI 0.116.1 and Pydantic 2.11.7.
All 119 original tests passed. Five gateway tests and five signed-boundary
tests passed with temporary data. These cover draft creation, all chunks,
session creation, exact input preservation, incomplete packet rejection,
commit, duplicate refusal, rollback, runtime equality, signatures, replay,
cross-user reads/writes and denial of legacy ownership claims.

Deploy the updated Roman2.1AI source on the existing Amvera project and retain
the `/data` persistent mount. The updated `amvera.yml` selects the wrapper;
no secret needs to be entered into Amvera. Check GET `/__roman21__/status`
for `transport_version=1`, then anonymous GET `/novels` must return 401.
Publish the cloud gateway from its tracked Site source, preserving the same
private Site and provisioned plugin identity. Install its canonical plugin,
add the bundled original instructions, and verify `connectionStatus` from chat.

## Platform limits

The connection is remote HTTPS, with no stdio, localhost, tunnel, local
executor, desktop hooks or user computer dependency. The plugin contains no
restriction to Codex or Desktop. OpenAI documents plugin use in Chat and Work
on web and mobile, subject to account/workspace access. Custom MCP connection
setup is web-only in the Help Center documentation. Real iOS and Android
client runs require those clients and were not performed in this environment.

Sources checked during development:
https://learn.chatgpt.com/docs/plugins
https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt

MCP/tool approvals, current model behavior and platform content limits remain
controlled by ChatGPT. A plugin cannot guarantee identical historical text
generation or bypass platform restrictions. This does not justify changing
the preserved engine contracts.

## Publication result

The private personal plugin Roman2.1AI was provisioned by Sites, installed,
and updated to version 1.0.1 with the original instructions and all ten
runtime files. `PLUGIN_RELEASE.json` records its exact identity. Read-back
confirmed the skill and references are present in the saved release.

The Amvera auto-deployment picked up the signed wrapper. Anonymous `/novels`
returns 401. Signed runtime manifest and all six individual runtime chunks
were read from the live server and matched the preserved local engine payload.
Unknown/unowned session access returns 404. See `LIVE_VERIFICATION.json`.

The cloud publication succeeded with MCP provisioning. The gateway implements
29 tools (tested locally against its real build). A Site service token cannot
substitute for the user's MCP OAuth connection: direct service-token MCP
discovery returned 401, and this protection was retained. Newly installed
tools did not load into the authoring chat, so an actual authenticated
ChatGPT tool invocation and physical iOS/Android use remain unverified.
Start a new ChatGPT chat, select Roman2.1AI, complete Connect if offered, and
call `connectionStatus` before beginning a player novel.

## Transport compatibility correction: redirect handling

The first native ChatGPT calls to both `connectionStatus` and `health` failed
with `INVALID_ARGUMENT: Invalid redirect value`. The edge host accepts only
`follow` and `manual`; the initial gateway incorrectly used `error`, which
Node's native fetch accepts. The initial mocked local tests did not reproduce
that host restriction. This was a gateway compatibility bug, not evidence of
an engine or authentication failure.

Both upstream fetches now use `redirect: 'manual'`. Every response is checked
for HTTP 3xx immediately after fetch, before reading a body or checking the
signed-transport marker. Redirects return the explicit transport error
`UPSTREAM_REDIRECT_BLOCKED: HTTP <status>`; no redirect is followed and signed
headers and request bodies are never sent to the redirect destination.

Three regression tests reproduce the edge host's allowed redirect values,
exercise successful `connectionStatus` and signed `health`, and reject
301/302/303/307/308 for the status probe and signed GET/POST operations.
They failed against the old gateway and pass after this correction. All
eight gateway tests pass. Production checks use read-only tools only.

Only the gateway, its tests and this technical record changed. Historical
engine files, auth keys, permissions, tool schemas, original prompts, runtime
contracts, stored novels, sessions, memory and saves were not edited.


Post-deployment verification through the installed ChatGPT plugin succeeded:
`connectionStatus` returned `upstream.ready=true`, `health` returned `ok=true`,
and `getRuntime` returned the original 1.9.2 manifest. All six runtime chunks
were then read individually through the native plugin tools and matched the
preserved local engine byte-for-byte. This supersedes the earlier native-call
verification limitation above; physical iOS/Android testing remains unverified.
No production novel, draft, session, memory, turn or audit was created or changed.
The same private plugin identity and version 1.0.1 were retained.

## Chunk serialization compatibility

Ordinary ChatGPT was reported to show `{}` for valid runtime chunks while
preserving out-of-range errors. Work's native calls returned complete chunks,
so a universal server failure was not reproduced. The previous gateway had
only TextContent containing serialized JSON and no declared chunk output schema.
All five chunk readers now explicitly declare the full content string and
metadata in outputSchema, and return the identical original object as both
structuredContent and serialized TextContent (MCP backwards compatibility).
Additional fields are preserved. No chunk text, chunk boundary, read order,
engine file or game contract is changed. Empty/mismatched HTTP-success chunks
produce UPSTREAM_CHUNK_INVALID; real HTTP errors retain their original details.
Regression tests cover all five readers, large Cyrillic/emoji payloads, exact
round trips in both representations, empty chunks and the out-of-range error.
This addresses client serialization compatibility; it does not assert that
an undocumented client size limit was the root cause.

Published as plugin version 1.0.2 with unchanged identity. Native installed-plugin
checks returned all six chunks in BOTH TextContent and structuredContent,
identical to the preserved engine: 12000+12000+12000+12000+12000+4771 = 64771
Unicode characters. Index 6 still returns the original out-of-range error.
This verifies the tool chain in the authoring Work chat; a separate ordinary
ChatGPT client UI test is not claimed. The other four chunk readers were
covered by mocked transport tests without creating live gameplay data.

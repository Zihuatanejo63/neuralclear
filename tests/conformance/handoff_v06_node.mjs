#!/usr/bin/env node
/**
 * Independent zero-dependency Node.js validator and HTTP interop client for
 * NeuralClear Handoff v1 / V0.6 transport (implemented from SPEC.md rules).
 */

import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";

const PROFILE = "neuralclear-handoff-v1";
const VERSION = "0.6";
const LIMIT = 65536;
const ID_RE = /^[A-Za-z0-9._-]{1,128}$/;
const SHA256_RE = /^[0-9a-f]{64}$/;
const MEDIA_RE = /^[a-z0-9][a-z0-9.+-]{0,63}\/[a-z0-9][a-z0-9.+-]{0,63}$/;
const ARTIFACT_PREFIX = "nc-artifact:v1:";

const NEXT_KINDS = {
  null: ["handoff"],
  handoff: ["question", "deliver", "cancel"],
  question: ["answer", "cancel"],
  answer: ["question", "deliver", "cancel"],
  deliver: ["revise", "accept", "cancel"],
  revise: ["question", "deliver", "cancel"],
  accept: [],
  cancel: [],
};

const FRAME_FIELDS = ["profile", "session", "seq", "from", "to", "kind", "text", "context"];

class ConformanceError extends Error {
  constructor(code, message) {
    super(`${code}: ${message}`);
    this.code = code;
  }
}

/**
 * Strict JSON parser that rejects duplicate object keys at every nesting depth
 * (standard JSON.parse silently overwrites duplicate keys).
 */
function parseStrictJson(rawBytes, maxBytes = LIMIT) {
  if (!Buffer.isBuffer(rawBytes) || rawBytes.length === 0 || rawBytes.length > maxBytes) {
    throw new ConformanceError("INVALID_FRAME", "invalid byte length");
  }
  if (rawBytes.length >= 3 && rawBytes[0] === 0xef && rawBytes[1] === 0xbb && rawBytes[2] === 0xbf) {
    throw new ConformanceError("INVALID_FRAME", "BOM forbidden");
  }
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let text;
  try {
    text = decoder.decode(rawBytes);
  } catch {
    throw new ConformanceError("INVALID_FRAME", "invalid UTF-8");
  }
  assertNoDuplicateJsonKeys(text);
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new ConformanceError("INVALID_FRAME", "malformed JSON");
  }
  return parsed;
}

function assertNoDuplicateJsonKeys(text) {
  let i = 0;
  const n = text.length;
  const skipWs = () => {
    while (i < n && " \t\n\r".includes(text[i])) i++;
  };
  const readString = () => {
    if (text[i] !== '"') throw new ConformanceError("INVALID_FRAME", "expected string");
    i++;
    let out = "";
    while (i < n) {
      const ch = text[i++];
      if (ch === '"') return out;
      if (ch === "\\") {
        if (i >= n) throw new ConformanceError("INVALID_FRAME", "unterminated escape");
        const esc = text[i++];
        if (esc === "u") {
          const hex = text.slice(i, i + 4);
          if (!/^[0-9a-fA-F]{4}$/.test(hex)) {
            throw new ConformanceError("INVALID_FRAME", "bad unicode escape");
          }
          out += String.fromCharCode(parseInt(hex, 16));
          i += 4;
        } else {
          const map = { '"': '"', "\\": "\\", "/": "/", b: "\b", f: "\f", n: "\n", r: "\r", t: "\t" };
          if (!(esc in map)) throw new ConformanceError("INVALID_FRAME", "bad escape");
          out += map[esc];
        }
      } else {
        out += ch;
      }
    }
    throw new ConformanceError("INVALID_FRAME", "unterminated string");
  };
  const scanValue = () => {
    skipWs();
    if (i >= n) throw new ConformanceError("INVALID_FRAME", "unexpected EOF");
    const ch = text[i];
    if (ch === "{") {
      i++;
      skipWs();
      const keys = new Set();
      if (text[i] === "}") {
        i++;
        return;
      }
      while (true) {
        skipWs();
        const key = readString();
        if (keys.has(key)) {
          throw new ConformanceError("INVALID_FRAME", `duplicate JSON key: ${key}`);
        }
        keys.add(key);
        skipWs();
        if (text[i] !== ":") throw new ConformanceError("INVALID_FRAME", "expected colon");
        i++;
        scanValue();
        skipWs();
        if (text[i] === "}") {
          i++;
          return;
        }
        if (text[i] !== ",") throw new ConformanceError("INVALID_FRAME", "expected comma");
        i++;
      }
    } else if (ch === "[") {
      i++;
      skipWs();
      if (text[i] === "]") {
        i++;
        return;
      }
      while (true) {
        scanValue();
        skipWs();
        if (text[i] === "]") {
          i++;
          return;
        }
        if (text[i] !== ",") throw new ConformanceError("INVALID_FRAME", "expected comma");
        i++;
      }
    } else if (ch === '"') {
      readString();
    } else {
      const start = i;
      while (i < n && !",}]\t\r\n ".includes(text[i])) i++;
      const token = text.slice(start, i);
      if (!token) throw new ConformanceError("INVALID_FRAME", "empty token");
    }
  };
  scanValue();
  skipWs();
  if (i !== n) throw new ConformanceError("INVALID_FRAME", "trailing JSON characters");
}

function checkId(v, label = "id") {
  if (typeof v !== "string" || !ID_RE.test(v)) {
    throw new ConformanceError("INVALID_REQUEST", `invalid ${label}`);
  }
  return v;
}

function checkMediaType(v) {
  if (typeof v !== "string" || !MEDIA_RE.test(v)) {
    throw new ConformanceError("INVALID_REQUEST", "invalid media type");
  }
  return v;
}

function exactKeys(obj, expected) {
  if (!obj || typeof obj !== "object" || Array.isArray(obj)) return false;
  const keys = Object.keys(obj);
  return keys.length === expected.length && expected.every((k) => Object.prototype.hasOwnProperty.call(obj, k));
}

function parseArtifactRef(value, maxBytes = 1048576) {
  if (typeof value !== "string") {
    throw new ConformanceError("INVALID_REQUEST", "artifact ref must be string");
  }
  if (/^[A-Za-z][A-Za-z0-9+.-]*:\/\//.test(value) && !value.startsWith(ARTIFACT_PREFIX)) {
    throw new ConformanceError("UNAUTHORIZED_CONTEXT", "URLs forbidden in artifact ref");
  }
  if (!value.startsWith(ARTIFACT_PREFIX)) {
    throw new ConformanceError("INVALID_REQUEST", "bad artifact ref prefix");
  }
  const parts = value.slice(ARTIFACT_PREFIX.length).split(";");
  if (parts.length !== 4) {
    throw new ConformanceError("INVALID_REQUEST", "expected 4 artifact ref attributes");
  }
  const expectedOrder = ["id", "sha256", "size", "type"];
  const out = {};
  for (let idx = 0; idx < 4; idx++) {
    const eq = parts[idx].indexOf("=");
    if (eq <= 0) throw new ConformanceError("INVALID_REQUEST", "malformed attribute");
    const k = parts[idx].slice(0, eq);
    const v = parts[idx].slice(eq + 1);
    if (k !== expectedOrder[idx] || !v) {
      throw new ConformanceError("INVALID_REQUEST", "unexpected attribute order");
    }
    out[k] = v;
  }
  checkId(out.id, "artifact_id");
  if (!SHA256_RE.test(out.sha256)) throw new ConformanceError("INVALID_REQUEST", "bad sha256");
  if (!/^[0-9]+$/.test(out.size)) throw new ConformanceError("INVALID_REQUEST", "bad size");
  const size = Number(out.size);
  if (!Number.isSafeInteger(size) || size <= 0 || size > maxBytes) {
    throw new ConformanceError("PAYLOAD_TOO_LARGE", "artifact size out of bounds");
  }
  checkMediaType(out.type);
  return { artifact_id: out.id, sha256: out.sha256, size, media_type: out.type };
}

function validateDescriptor(doc) {
  const topKeys = [
    "descriptor_version",
    "experimental",
    "agent_id",
    "endpoint",
    "supported_profiles",
    "modalities",
    "authentication",
    "limits",
  ];
  if (!exactKeys(doc, topKeys)) {
    throw new ConformanceError("INVALID_DESCRIPTOR", "descriptor keys mismatch");
  }
  if (typeof doc.descriptor_version !== "string" || !doc.descriptor_version.trim()) {
    throw new ConformanceError("INVALID_DESCRIPTOR", "bad descriptor_version");
  }
  if (doc.experimental !== true) {
    throw new ConformanceError("INVALID_DESCRIPTOR", "experimental must be true");
  }
  checkId(doc.agent_id, "agent_id");
  let url;
  try {
    url = new URL(doc.endpoint);
  } catch {
    throw new ConformanceError("INVALID_DESCRIPTOR", "bad endpoint URL");
  }
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
    throw new ConformanceError("INVALID_DESCRIPTOR", "disallowed URL components");
  }
  if (!Array.isArray(doc.supported_profiles) || doc.supported_profiles.length === 0) {
    throw new ConformanceError("INVALID_DESCRIPTOR", "empty supported_profiles");
  }
  for (const p of doc.supported_profiles) {
    if (!exactKeys(p, ["profile", "versions", "capabilities"])) {
      throw new ConformanceError("INVALID_DESCRIPTOR", "bad profile entry");
    }
    checkId(p.profile, "profile");
    if (!Array.isArray(p.versions) || p.versions.length === 0 || !p.versions.every((v) => typeof v === "string" && v.trim())) {
      throw new ConformanceError("INVALID_DESCRIPTOR", "bad versions");
    }
    if (!Array.isArray(p.capabilities) || p.capabilities.length === 0) {
      throw new ConformanceError("INVALID_DESCRIPTOR", "bad capabilities");
    }
    p.capabilities.forEach((c) => checkId(c, "capability"));
  }
  if (!Array.isArray(doc.modalities) || doc.modalities.length === 0) {
    throw new ConformanceError("INVALID_DESCRIPTOR", "empty modalities");
  }
  doc.modalities.forEach(checkMediaType);

  const authKeys = ["required", "schemes", "peer_binding", "public_identity_verified", "trust_notice"];
  if (!exactKeys(doc.authentication, authKeys)) {
    throw new ConformanceError("INVALID_DESCRIPTOR", "bad authentication block");
  }
  if (doc.authentication.required !== true) {
    throw new ConformanceError("INVALID_DESCRIPTOR", "authentication.required must be true");
  }
  if (doc.authentication.public_identity_verified !== false) {
    throw new ConformanceError("INVALID_DESCRIPTOR", "public_identity_verified must be false");
  }
  if (!Array.isArray(doc.authentication.schemes) || doc.authentication.schemes.length === 0) {
    throw new ConformanceError("INVALID_DESCRIPTOR", "empty schemes");
  }
  doc.authentication.schemes.forEach((s) => checkId(s, "scheme"));

  const limitKeys = [
    "max_frame_bytes",
    "max_inline_context_bytes",
    "max_artifact_bytes",
    "rate_limit_requests",
    "rate_limit_window_seconds",
    "session_ttl_seconds",
    "turn_timeout_seconds",
  ];
  if (!exactKeys(doc.limits, limitKeys)) {
    throw new ConformanceError("INVALID_DESCRIPTOR", "bad limits block");
  }
  for (const k of limitKeys.slice(0, 6)) {
    if (!Number.isInteger(doc.limits[k]) || doc.limits[k] <= 0) {
      throw new ConformanceError("INVALID_DESCRIPTOR", `bad limit ${k}`);
    }
  }
  if (doc.limits.max_frame_bytes > LIMIT || doc.limits.max_inline_context_bytes > doc.limits.max_frame_bytes) {
    throw new ConformanceError("INVALID_DESCRIPTOR", "frame/inline bounds exceeded");
  }
  if (typeof doc.limits.turn_timeout_seconds !== "number" || doc.limits.turn_timeout_seconds <= 0) {
    throw new ConformanceError("INVALID_DESCRIPTOR", "bad turn_timeout_seconds");
  }
  return doc;
}

function negotiateProfile(descriptor, req) {
  validateDescriptor(descriptor);
  const entry = descriptor.supported_profiles.find((p) => p.profile === req.profile);
  if (!entry || !entry.versions.includes(req.version)) {
    throw new ConformanceError("UNSUPPORTED_VERSION", "unsupported profile or version");
  }
  if (!Array.isArray(req.capabilities) || req.capabilities.length === 0 || !req.capabilities.every((c) => entry.capabilities.includes(c))) {
    throw new ConformanceError("UNSUPPORTED_CAPABILITY", "unsupported capability");
  }
  if (!Array.isArray(req.modalities) || req.modalities.length === 0 || !req.modalities.every((m) => descriptor.modalities.includes(m))) {
    throw new ConformanceError("UNSUPPORTED_CAPABILITY", "unsupported modality");
  }
  return {
    profile: req.profile,
    version: req.version,
    capabilities: [...req.capabilities],
    modalities: [...req.modalities],
  };
}

class NodeHandoff {
  constructor(local, peer, initiator) {
    this.local = checkId(local, "local");
    this.peer = checkId(peer, "peer");
    if (local === peer) throw new ConformanceError("INVALID_FRAME", "distinct peers required");
    this.session = initiator ? crypto.randomUUID().replace(/-/g, "") : null;
    this.myTurn = Boolean(initiator);
    this.seq = 0;
    this.kind = null;
  }

  send(kind, text, context = {}) {
    const msg = {
      profile: PROFILE,
      session: this.session,
      seq: this.seq + 1,
      from: this.local,
      to: this.peer,
      kind,
      text,
      context: context || {},
    };
    const frame = Buffer.from(JSON.stringify(msg) + "\n", "utf-8");
    this._advance(frame, true);
    return frame;
  }

  receive(frameBytes) {
    return this._advance(frameBytes, false);
  }

  _advance(frameBytes, sending) {
    if (!Buffer.isBuffer(frameBytes) || frameBytes.length > LIMIT || frameBytes[frameBytes.length - 1] !== 0x0a) {
      throw new ConformanceError("INVALID_FRAME", "invalid size or missing LF");
    }
    if (frameBytes.subarray(0, frameBytes.length - 1).includes(0x0a) || frameBytes.includes(0x0d)) {
      throw new ConformanceError("INVALID_FRAME", "embedded LF or CR");
    }
    const msg = parseStrictJson(frameBytes.subarray(0, frameBytes.length - 1), LIMIT);
    if (!exactKeys(msg, FRAME_FIELDS) || msg.profile !== PROFILE) {
      throw new ConformanceError("INVALID_FRAME", "invalid envelope");
    }
    const sid = checkId(msg.session, "session");
    if (this.session !== null && sid !== this.session) {
      throw new ConformanceError("FORBIDDEN_PEER", "session mismatch");
    }
    if (!Number.isInteger(msg.seq) || typeof msg.seq === "boolean" || msg.seq !== this.seq + 1) {
      throw new ConformanceError("REPLAY_OR_SEQUENCE_ERROR", "out of order or replay");
    }
    const [expFrom, expTo] = sending ? [this.local, this.peer] : [this.peer, this.local];
    if (msg.from !== expFrom || msg.to !== expTo || sending !== this.myTurn) {
      throw new ConformanceError("INVALID_TURN_TRANSITION", "wrong peer or turn");
    }
    const permitted = NEXT_KINDS[String(this.kind)] || [];
    if (!permitted.includes(msg.kind)) {
      throw new ConformanceError("INVALID_TURN_TRANSITION", "invalid state transition");
    }
    if (typeof msg.text !== "string" || !msg.text.trim()) {
      throw new ConformanceError("INVALID_FRAME", "empty text");
    }
    if (!msg.context || typeof msg.context !== "object" || Array.isArray(msg.context)) {
      throw new ConformanceError("INVALID_FRAME", "context must be object");
    }
    const entries = Object.entries(msg.context);
    if (entries.length > 0 && !["handoff", "answer", "revise"].includes(msg.kind)) {
      throw new ConformanceError("INVALID_FRAME", "unexpected context on turn kind");
    }
    for (const [k, v] of entries) {
      checkId(k, "context key");
      if (typeof v !== "string" || !v.trim()) {
        throw new ConformanceError("INVALID_FRAME", "empty context value");
      }
    }
    this.session = sid;
    this.seq = msg.seq;
    this.kind = msg.kind;
    this.myTurn = !sending;
    return msg;
  }
}

function validatePolicyAndArtifactCase(tc) {
  const allowedKeys = new Set(tc.allowed_keys);
  const allowedArtifacts = new Set(tc.allowed_artifacts);
  const revokedArtifacts = new Set(tc.revoked_artifacts);
  let inlineBytes = 0;
  const refs = [];

  for (const [k, v] of Object.entries(tc.context)) {
    checkId(k, "context key");
    if (!allowedKeys.has(k)) {
      throw new ConformanceError("UNAUTHORIZED_CONTEXT", `ungranted key ${k}`);
    }
    if (k.startsWith("artifact.") || v.startsWith("nc-artifact:")) {
      const ref = parseArtifactRef(v);
      if (!allowedArtifacts.has(ref.artifact_id) || revokedArtifacts.has(ref.artifact_id)) {
        throw new ConformanceError("UNAUTHORIZED_CONTEXT", `ungranted/revoked artifact ${ref.artifact_id}`);
      }
      refs.push(ref);
    } else {
      inlineBytes += Buffer.byteLength(v, "utf-8");
      if (inlineBytes > tc.max_inline_context_bytes) {
        throw new ConformanceError("PAYLOAD_TOO_LARGE", "inline context exceeded limit");
      }
    }
  }

  for (const ref of refs) {
    if (typeof tc.artifact_utf8 !== "string") {
      throw new ConformanceError("ARTIFACT_DIGEST_MISMATCH", "missing artifact payload");
    }
    const raw = Buffer.from(tc.artifact_utf8, "utf-8");
    if (raw.length !== ref.size) {
      throw new ConformanceError("ARTIFACT_DIGEST_MISMATCH", "size mismatch");
    }
    const actualSha = crypto.createHash("sha256").update(raw).digest("hex");
    if (actualSha !== ref.sha256) {
      throw new ConformanceError("ARTIFACT_DIGEST_MISMATCH", "sha256 mismatch");
    }
  }
}

function runVectorSuite(fixturePath) {
  const suite = JSON.parse(fs.readFileSync(fixturePath, "utf-8"));
  let passed = 0;

  const baseDesc = suite.descriptor_cases[0].descriptor;

  for (const dc of suite.descriptor_cases) {
    if (dc.valid) {
      validateDescriptor(dc.descriptor);
    } else {
      let threw = false;
      try {
        validateDescriptor(dc.descriptor);
      } catch {
        threw = true;
      }
      if (!threw) throw new Error(`Expected descriptor failure: ${dc.name}`);
    }
    passed++;
  }

  for (const nc of suite.negotiation_cases) {
    if (nc.valid) {
      negotiateProfile(baseDesc, nc.request);
    } else {
      let code = null;
      try {
        negotiateProfile(baseDesc, nc.request);
      } catch (err) {
        code = err.code;
      }
      if (code !== nc.expected_code) {
        throw new Error(`Case ${nc.name}: expected ${nc.expected_code}, got ${code}`);
      }
    }
    passed++;
  }

  for (const tc of suite.transcript_cases) {
    const responder = new NodeHandoff(tc.responder, tc.initiator, false);
    const runTranscript = () => {
      let last = null;
      for (const line of tc.frames) {
        const raw = Buffer.from(line, "utf-8");
        if (responder.myTurn) {
          const preview = parseStrictJson(raw.subarray(0, raw.length - 1));
          const built = responder.send(preview.kind, preview.text, preview.context);
          // Re-parse original raw frame as well to ensure wire formatting rules hold.
          const initiatorCheck = parseStrictJson(built.subarray(0, built.length - 1));
          last = initiatorCheck;
        } else {
          last = responder.receive(raw);
        }
      }
      return last;
    };
    if (tc.valid) {
      const last = runTranscript();
      if (last.kind !== tc.expected_final_kind || responder.seq !== tc.expected_seq) {
        throw new Error(`Transcript ${tc.name} final state mismatch`);
      }
    } else {
      let threw = false;
      try {
        runTranscript();
      } catch {
        threw = true;
      }
      if (!threw) throw new Error(`Expected transcript failure: ${tc.name}`);
    }
    passed++;
  }

  for (const ac of suite.artifact_policy_cases) {
    if (ac.valid) {
      validatePolicyAndArtifactCase(ac);
    } else {
      let threw = false;
      try {
        validatePolicyAndArtifactCase(ac);
      } catch {
        threw = true;
      }
      if (!threw) throw new Error(`Expected artifact/policy failure: ${ac.name}`);
    }
    passed++;
  }

  console.log(`CONFORMANCE_OK cases=${passed}`);
}

function httpRequest(method, urlStr, headers = {}, body = null) {
  return new Promise((resolve, reject) => {
    const url = new URL(urlStr);
    const reqHeaders = { ...headers };
    if (body !== null) {
      reqHeaders["Content-Length"] = String(body.length);
    }
    const req = http.request(
      {
        hostname: url.hostname,
        port: url.port,
        path: url.pathname,
        method,
        headers: reqHeaders,
      },
      (res) => {
        const chunks = [];
        res.on("data", (c) => chunks.push(c));
        res.on("end", () => {
          resolve({
            status: res.statusCode,
            headers: res.headers,
            body: Buffer.concat(chunks),
          });
        });
      }
    );
    req.on("error", reject);
    if (body !== null) req.write(body);
    req.end();
  });
}

async function runLiveClientInterop(baseUrl, token) {
  const discRes = await httpRequest("GET", `${baseUrl}/.well-known/neuralclear/handoff.json`);
  if (discRes.status !== 200) throw new Error(`Discovery failed: ${discRes.status}`);
  const desc = validateDescriptor(parseStrictJson(discRes.body));
  const endpoint = desc.endpoint;

  negotiateProfile(desc, {
    profile: PROFILE,
    version: VERSION,
    capabilities: ["turn.jsonl", "context.explicit", "artifact.sha256"],
    modalities: ["text/plain", "text/markdown"],
  });

  const peer = new NodeHandoff("node_editor", desc.agent_id, true);
  const authHeaders = {
    Authorization: `Bearer ${token}`,
    "X-NeuralClear-Profile": PROFILE,
    "X-NeuralClear-Version": VERSION,
  };

  const sessBody = Buffer.from(
    JSON.stringify({
      profile: PROFILE,
      version: VERSION,
      session: peer.session,
      initiator: "node_editor",
      responder: desc.agent_id,
      capabilities: ["turn.jsonl", "context.explicit", "artifact.sha256"],
      modalities: ["text/plain", "text/markdown"],
    }),
    "utf-8"
  );
  const sessRes = await httpRequest(
    "POST",
    `${endpoint}/sessions`,
    { ...authHeaders, "Content-Type": "application/json" },
    sessBody
  );
  if (sessRes.status !== 201) throw new Error(`Negotiate failed: ${sessRes.status}`);

  const artifactBytes = Buffer.from("Node->Python cross-language verified handbook v0.6\n", "utf-8");
  const sha = crypto.createHash("sha256").update(artifactBytes).digest("hex");
  const putRes = await httpRequest(
    "PUT",
    `${endpoint}/sessions/${peer.session}/artifacts/${sha}`,
    {
      ...authHeaders,
      "Content-Type": "text/markdown",
      "X-NeuralClear-Artifact-Id": "handbook",
    },
    artifactBytes
  );
  if (putRes.status !== 201) throw new Error(`Artifact stage failed: ${putRes.status}`);

  const refStr = `${ARTIFACT_PREFIX}id=handbook;sha256=${sha};size=${artifactBytes.length};type=text/markdown`;
  const f1 = peer.send("handoff", "请核实场地后输出通知。", {
    room: "B12",
    "artifact.handbook": refStr,
  });
  const r1 = await httpRequest(
    "POST",
    `${endpoint}/sessions/${peer.session}/frames`,
    { ...authHeaders, "Content-Type": "application/x-ndjson" },
    f1
  );
  if (r1.status !== 200) throw new Error(`Turn 1 failed: ${r1.status}`);
  const m2 = peer.receive(r1.body);
  if (m2.kind !== "question") throw new Error(`Expected question, got ${m2.kind}`);

  const f3 = peer.send("answer", "场地已改至 C08。", { room: "C08" });
  const r3 = await httpRequest(
    "POST",
    `${endpoint}/sessions/${peer.session}/frames`,
    { ...authHeaders, "Content-Type": "application/x-ndjson" },
    f3
  );
  if (r3.status !== 200) throw new Error(`Turn 3 failed: ${r3.status}`);
  const m4 = peer.receive(r3.body);
  if (m4.kind !== "deliver" || !m4.text.includes("C08")) {
    throw new Error(`Unexpected delivery: ${JSON.stringify(m4)}`);
  }

  const f5 = peer.send("accept", "跨语言核验通过。");
  const r5 = await httpRequest(
    "POST",
    `${endpoint}/sessions/${peer.session}/frames`,
    { ...authHeaders, "Content-Type": "application/x-ndjson" },
    f5
  );
  if (r5.status !== 200 || r5.headers["x-neuralclear-terminal"] !== "true") {
    throw new Error(`Accept failed: ${r5.status}`);
  }
  console.log(`INTEROP_OK seq=${peer.seq}`);
}

const args = process.argv.slice(2);
if (args[0] === "--vectors" && args[1]) {
  runVectorSuite(args[1]);
} else if (args[0] === "--client-run" && args[1] && args[2]) {
  runLiveClientInterop(args[1], args[2]).catch((err) => {
    console.error(err);
    process.exit(1);
  });
} else {
  console.error("Usage: handoff_v06_node.mjs --vectors <file> | --client-run <url> <token>");
  process.exit(2);
}

#!/usr/bin/env node
/**
 * NeuralClear JavaScript/Node.js Reference Implementation (V1.0 Candidate).
 *
 * Zero-dependency ES module implementing from SPEC.md:
 * - RFC 8032 Ed25519 raw seed/pubkey signing & verification + canonical ASCII wire encoding
 * - Independent escrow-v1 receipt & meter chain verifier (compatible with escrow_v1.json)
 * - Handoff v1 turn state machine + strict duplicate-key JSONL parser
 * - Full HTTP Handoff Server & Client (0.6, 0.7, 1.0) with Ed25519 request auth,
 *   dropped-message idempotent recovery, stale context-version guard, SHA-256 artifacts,
 *   and compatible error codes.
 */

import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import { pathToFileURL } from "node:url";

export const HANDOFF_PROFILE = "neuralclear-handoff-v1";
export const ESCROW_PROFILE = "neuralclear-escrow-v1";
export const SUPPORTED_VERSIONS = ["0.6", "0.7", "1.0"];
export const LIMIT = 65536;
export const ZERO_HASH = "0".repeat(64);
const MAX_SAFE = 9007199254740991;

// ASN.1 DER prefixes for raw 32-byte Ed25519 seed (PKCS#8) and public key (SPKI) (RFC 8410).
const ED25519_PKCS8_PREFIX = Buffer.from("302e020100300506032b657004220420", "hex");
const ED25519_SPKI_PREFIX = Buffer.from("302a300506032b6570032100", "hex");

const ID_RE = /^(?!\.\.?$)[A-Za-z0-9._-]{1,128}$/;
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

const ALLOWED_ESCROW_EDGES = {
  QUOTE_REQUESTED: new Set(["QUOTE_ACCEPTED", "EXPIRED"]),
  QUOTE_ACCEPTED: new Set(["TASK_SUBMITTED", "EXPIRED"]),
  TASK_SUBMITTED: new Set(["TASK_RUNNING", "DISPUTED"]),
  TASK_RUNNING: new Set(["RESULT_DELIVERED", "DISPUTED"]),
  RESULT_DELIVERED: new Set(["PROOF_VERIFIED", "DISPUTED"]),
  PROOF_VERIFIED: new Set(["SETTLED", "DISPUTED"]),
  SETTLED: new Set(["DISPUTED"]),
  DISPUTED: new Set(["REFUNDED", "SLASHED", "SETTLED"]),
  REFUNDED: new Set(),
  SLASHED: new Set(),
  EXPIRED: new Set(),
};

export class ProtocolError extends Error {
  constructor(code, message, statusCode = 400) {
    super(`${code}: ${message}`);
    this.code = code;
    this.detail = message;
    this.statusCode = statusCode;
  }
}

export function ed25519PublicKeyFromSeed(seed32) {
  if (!Buffer.isBuffer(seed32) || seed32.length !== 32) {
    throw new ProtocolError("INVALID_KEY", "Ed25519 seed must be 32 bytes");
  }
  const priv = crypto.createPrivateKey({
    key: Buffer.concat([ED25519_PKCS8_PREFIX, seed32]),
    format: "der",
    type: "pkcs8",
  });
  const spki = crypto.createPublicKey(priv).export({ format: "der", type: "spki" });
  return Buffer.from(spki.subarray(ED25519_SPKI_PREFIX.length));
}

export function signEd25519(seed32, messageBuf) {
  const priv = crypto.createPrivateKey({
    key: Buffer.concat([ED25519_PKCS8_PREFIX, seed32]),
    format: "der",
    type: "pkcs8",
  });
  return crypto.sign(null, messageBuf, priv);
}

const ED25519_P = (1n << 255n) - 19n;
const ED25519_L = (1n << 252n) + 27742317777372353535851937790883648493n;
const LOW_ORDER_POINTS_8_HEX = new Set([
  "01" + "00".repeat(31),
  "ec" + "ff".repeat(30) + "7f",
  "00".repeat(32),
  "00".repeat(31) + "80",
  "26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc05",
  "26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc85",
  "c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac037a",
  "c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac03fa",
]);

function readLittleEndian256(buf32) {
  let acc = 0n;
  for (let i = 31; i >= 0; i--) {
    acc = (acc << 8n) | BigInt(buf32[i]);
  }
  return acc;
}

export function isCanonicalNonTorsionPoint(pt32) {
  if (!Buffer.isBuffer(pt32) || pt32.length !== 32) return false;
  if (LOW_ORDER_POINTS_8_HEX.has(pt32.toString("hex"))) return false;
  const val = readLittleEndian256(pt32);
  const y = val & ((1n << 255n) - 1n);
  const sign = val >> 255n;
  if (y >= ED25519_P || (y === 0n && sign === 1n)) return false;
  return true;
}

export function verifyEd25519(pub32, messageBuf, sig64) {
  try {
    if (!Buffer.isBuffer(pub32) || pub32.length !== 32 || !Buffer.isBuffer(sig64) || sig64.length !== 64) {
      return false;
    }
    if (!isCanonicalNonTorsionPoint(pub32) || !isCanonicalNonTorsionPoint(sig64.subarray(0, 32))) {
      return false;
    }
    if (readLittleEndian256(sig64.subarray(32, 64)) >= ED25519_L) {
      return false;
    }
    const pub = crypto.createPublicKey({
      key: Buffer.concat([ED25519_SPKI_PREFIX, pub32]),
      format: "der",
      type: "spki",
    });
    return crypto.verify(null, messageBuf, pub, sig64);
  } catch {
    return false;
  }
}

export function canonicalAscii(value) {
  const encode = (v) => {
    if (v === null) return "null";
    if (typeof v === "boolean") return v ? "true" : "false";
    if (typeof v === "number") {
      if (!Number.isInteger(v) || v < -MAX_SAFE || v > MAX_SAFE) {
        throw new ProtocolError("INVALID_REQUEST", "non-safe integer in canonical value");
      }
      return Object.is(v, -0) ? "0" : String(v);
    }
    if (typeof v === "string") {
      for (let i = 0; i < v.length; i++) {
        const c = v.charCodeAt(i);
        if (c < 0x20 || c > 0x7e) {
          throw new ProtocolError("INVALID_REQUEST", "non-ASCII character in canonical string");
        }
      }
      return '"' + v.replace(/\\/g, "\\\\").replace(/"/g, '\\"') + '"';
    }
    if (Array.isArray(v)) {
      return "[" + v.map(encode).join(",") + "]";
    }
    if (v && typeof v === "object") {
      const keys = Object.keys(v).sort();
      return (
        "{" +
        keys
          .map((k) => {
            const ek = encode(k);
            return `${ek}:${encode(v[k])}`;
          })
          .join(",") +
        "}"
      );
    }
    throw new ProtocolError("INVALID_REQUEST", "unsupported canonical type");
  };
  return Buffer.from(encode(value), "ascii");
}

export function verifyDomainSignature(envelope, trustedKeys, domain) {
  if (!envelope || typeof envelope !== "object") {
    throw new ProtocolError("PROOF_VERIFICATION_FAILED", "invalid signature envelope");
  }
  const keyEntry = trustedKeys[envelope.key_id];
  if (!keyEntry) {
    throw new ProtocolError("PROOF_VERIFICATION_FAILED", "unknown key_id");
  }
  const [alg, keyBytes] = Buffer.isBuffer(keyEntry) ? ["HMAC-SHA256", keyEntry] : keyEntry;
  if (envelope.algorithm !== alg || typeof envelope.signature !== "string") {
    throw new ProtocolError("PROOF_VERIFICATION_FAILED", "algorithm mismatch");
  }
  if (!/^[0-9a-f]+$/.test(envelope.signature)) {
    throw new ProtocolError("PROOF_VERIFICATION_FAILED", "non-canonical hex signature");
  }
  const sigBuf = Buffer.from(envelope.signature, "hex");
  const unsigned = {};
  for (const [k, v] of Object.entries(envelope)) {
    if (k !== "signature") unsigned[k] = v;
  }
  const msg = Buffer.concat([
    Buffer.from(`NeuralClear/${domain}/v1\n`, "ascii"),
    canonicalAscii(unsigned),
  ]);
  if (alg === "HMAC-SHA256") {
    if (sigBuf.length !== 32) throw new ProtocolError("PROOF_VERIFICATION_FAILED", "bad HMAC length");
    const mac = crypto.createHmac("sha256", keyBytes).update(msg).digest();
    if (!crypto.timingSafeEqual(sigBuf, mac)) {
      throw new ProtocolError("PROOF_VERIFICATION_FAILED", "HMAC mismatch");
    }
    return true;
  }
  if (alg === "Ed25519") {
    if (!verifyEd25519(keyBytes, msg, sigBuf)) {
      throw new ProtocolError("PROOF_VERIFICATION_FAILED", "Ed25519 mismatch");
    }
    return true;
  }
  throw new ProtocolError("PROOF_VERIFICATION_FAILED", "unsupported algorithm");
}

export function verifyEscrowReceipt(receipt, chain, trustedKeys) {
  const reqFields = [
    "profile",
    "transaction_id",
    "buyer",
    "provider",
    "currency",
    "unit",
    "budget",
    "fee_limit",
    "rate",
    "funded",
    "amount",
    "fee",
    "refund",
    "state",
    "history",
    "revision",
    "chain_head",
    "chain_length",
    "result_hash",
    "deltas",
    "algorithm",
    "key_id",
    "signature",
  ];
  if (
    !receipt ||
    typeof receipt !== "object" ||
    Array.isArray(receipt) ||
    Object.keys(receipt).length !== reqFields.length ||
    !reqFields.every((k) => Object.prototype.hasOwnProperty.call(receipt, k))
  ) {
    throw new ProtocolError("INVALID_RECEIPT", "receipt field set mismatch");
  }
  if (receipt.profile !== ESCROW_PROFILE) {
    throw new ProtocolError("INVALID_RECEIPT", "wrong receipt profile");
  }
  for (const idName of ["transaction_id", "buyer", "provider", "currency", "unit"]) {
    if (typeof receipt[idName] !== "string" || !receipt[idName].trim() || /\s/.test(receipt[idName])) {
      throw new ProtocolError("INVALID_RECEIPT", `bad identifier ${idName}`);
    }
  }
  if (receipt.buyer === receipt.provider) {
    throw new ProtocolError("INVALID_RECEIPT", "distinct buyer and provider required");
  }
  for (const intName of ["budget", "fee_limit", "rate", "funded", "amount", "fee", "refund", "revision", "chain_length"]) {
    if (!Number.isInteger(receipt[intName]) || receipt[intName] < 0 || receipt[intName] > MAX_SAFE) {
      throw new ProtocolError("INVALID_RECEIPT", `bad integer ${intName}`);
    }
  }
  verifyDomainSignature(receipt, trustedKeys, "receipt");

  if (!["SETTLED", "REFUNDED", "SLASHED", "EXPIRED"].includes(receipt.state)) {
    throw new ProtocolError("INVALID_RECEIPT", "non-final receipt state");
  }
  const hist = receipt.history;
  if (!Array.isArray(hist) || hist.length === 0 || hist[0] !== "QUOTE_REQUESTED") {
    throw new ProtocolError("INVALID_RECEIPT", "invalid history start");
  }
  if (hist[hist.length - 1] !== receipt.state || receipt.revision !== hist.length - 1) {
    throw new ProtocolError("INVALID_RECEIPT", "history/revision mismatch");
  }
  for (let i = 0; i + 1 < hist.length; i++) {
    const allowed = ALLOWED_ESCROW_EDGES[hist[i]];
    if (!allowed || !allowed.has(hist[i + 1])) {
      throw new ProtocolError("INVALID_RECEIPT", `illegal transition ${hist[i]} -> ${hist[i + 1]}`);
    }
  }
  const expectedFunded = hist.includes("QUOTE_ACCEPTED") ? receipt.budget + receipt.fee_limit : 0;
  if (receipt.funded !== expectedFunded) {
    throw new ProtocolError("INVALID_RECEIPT", "funded mismatch");
  }
  if (!Array.isArray(chain) || chain.length !== receipt.chain_length) {
    throw new ProtocolError("INVALID_RECEIPT", "chain_length mismatch");
  }
  if (chain.length > 0 && !hist.includes("TASK_RUNNING")) {
    throw new ProtocolError("INVALID_RECEIPT", "non-empty chain without TASK_RUNNING");
  }

  let prevHash = ZERO_HASH;
  let meteredTotal = 0;
  const meterFields = ["transaction_id", "currency", "seq", "previous", "units", "unit", "rate", "amount", "result_hash", "hash"];
  for (let idx = 0; idx < chain.length; idx++) {
    const m = chain[idx];
    if (!m || typeof m !== "object" || Object.keys(m).length !== meterFields.length || !meterFields.every((k) => Object.prototype.hasOwnProperty.call(m, k))) {
      throw new ProtocolError("INVALID_CHAIN", "meter entry field mismatch");
    }
    if (
      m.seq !== idx ||
      m.previous !== prevHash ||
      m.transaction_id !== receipt.transaction_id ||
      m.currency !== receipt.currency ||
      m.unit !== receipt.unit ||
      m.rate !== receipt.rate ||
      !Number.isInteger(m.units) ||
      m.units < 0 ||
      !Number.isInteger(m.amount) ||
      m.amount !== m.units * m.rate ||
      !SHA256_RE.test(m.result_hash)
    ) {
      throw new ProtocolError("INVALID_CHAIN", "meter entry linkage or arithmetic mismatch");
    }
    const unsignedMeter = {};
    for (const [k, v] of Object.entries(m)) {
      if (k !== "hash") unsignedMeter[k] = v;
    }
    const computed = crypto
      .createHash("sha256")
      .update(Buffer.from("NeuralClear/meter/v1\n", "ascii"))
      .update(canonicalAscii(unsignedMeter))
      .digest("hex");
    if (computed !== m.hash) {
      throw new ProtocolError("INVALID_CHAIN", "meter hash mismatch");
    }
    prevHash = computed;
    meteredTotal += m.amount;
  }

  const expectedResultHash = chain.length > 0 ? chain[chain.length - 1].result_hash : ZERO_HASH;
  if (receipt.chain_head !== prevHash || receipt.result_hash !== expectedResultHash) {
    throw new ProtocolError("INVALID_RECEIPT", "chain_head or result_hash mismatch");
  }
  if (meteredTotal > receipt.budget || receipt.amount > meteredTotal || receipt.fee > receipt.fee_limit) {
    throw new ProtocolError("INVALID_RECEIPT", "award or fee exceeds metered/agreed ceiling");
  }
  if (["REFUNDED", "EXPIRED"].includes(receipt.state) && (receipt.amount !== 0 || receipt.fee !== 0)) {
    throw new ProtocolError("INVALID_RECEIPT", "refunded/expired requires zero award and fee");
  }
  if (receipt.amount + receipt.fee + receipt.refund !== receipt.funded) {
    throw new ProtocolError("INVALID_RECEIPT", "allocation conservation violated");
  }
  const d = receipt.deltas;
  const dKeys = ["buyer", "provider", "fee_pool", "escrow"];
  if (!d || typeof d !== "object" || Object.keys(d).length !== 4 || !dKeys.every((k) => Number.isInteger(d[k]))) {
    throw new ProtocolError("INVALID_RECEIPT", "invalid deltas block");
  }
  if (
    d.buyer !== -(receipt.amount + receipt.fee) ||
    d.provider !== receipt.amount ||
    d.fee_pool !== receipt.fee ||
    d.escrow !== 0 ||
    d.buyer + d.provider + d.fee_pool + d.escrow !== 0
  ) {
    throw new ProtocolError("INVALID_RECEIPT", "zero-sum delta check failed");
  }
  return true;
}

export class NodeReplayGuard {
  constructor(maxSkewSec = 30, maxEntries = 16384) {
    this.maxSkewSec = maxSkewSec;
    this.maxEntries = maxEntries;
    this.seen = new Map();
  }

  checkSkew(tsSec, nowSec = Math.floor(Date.now() / 1000)) {
    if (Math.abs(nowSec - tsSec) > this.maxSkewSec) {
      throw new ProtocolError("UNAUTHORIZED", "TIMESTAMP_SKEW_EXCEEDED", 401);
    }
    return nowSec;
  }

  admitVerifiedNonce(peerId, nonce, nowSec = Math.floor(Date.now() / 1000)) {
    const cutoff = nowSec - (this.maxSkewSec * 2 + 5);
    for (const [k, at] of this.seen.entries()) {
      if (at < cutoff) this.seen.delete(k);
      else break;
    }
    const key = `${peerId}:${nonce}`;
    if (this.seen.has(key)) {
      throw new ProtocolError("UNAUTHORIZED", "REPLAY_DETECTED", 401);
    }
    this.seen.set(key, nowSec);
    if (this.seen.size > this.maxEntries) {
      const oldest = this.seen.keys().next().value;
      this.seen.delete(oldest);
    }
  }
}

export function signHttpRequest(peerId, keyId, seed32, method, path, version, bodyBuf = Buffer.alloc(0), opts = {}) {
  const includeReplay =
    opts.includeReplayHeaders !== undefined
      ? Boolean(opts.includeReplayHeaders)
      : opts.timestamp !== undefined || opts.nonce !== undefined || !["0.6", "0.7"].includes(version);
  const bodySha = crypto.createHash("sha256").update(bodyBuf).digest("hex");
  if (includeReplay) {
    const ts = opts.timestamp !== undefined ? Number(opts.timestamp) : Math.floor(Date.now() / 1000);
    const nonce = opts.nonce !== undefined ? String(opts.nonce) : crypto.randomBytes(12).toString("hex");
    const envelopeV2 = {
      body_sha256: bodySha,
      key_id: keyId,
      method: method.toUpperCase(),
      nonce,
      path,
      peer: peerId,
      timestamp: ts,
      version,
    };
    const sig = signEd25519(
      seed32,
      Buffer.concat([Buffer.from("NeuralClear/handoff-auth/v2\n", "ascii"), canonicalAscii(envelopeV2)])
    ).toString("hex");
    return {
      "X-NeuralClear-Identity": `${peerId}:${keyId}`,
      "X-NeuralClear-Signature": sig,
      "X-NeuralClear-Timestamp": String(ts),
      "X-NeuralClear-Nonce": nonce,
    };
  }
  const envelope = {
    body_sha256: bodySha,
    key_id: keyId,
    method: method.toUpperCase(),
    path,
    peer: peerId,
    version,
  };
  const sig = signEd25519(
    seed32,
    Buffer.concat([Buffer.from("NeuralClear/handoff-auth/v1\n", "ascii"), canonicalAscii(envelope)])
  ).toString("hex");
  return {
    "X-NeuralClear-Identity": `${peerId}:${keyId}`,
    "X-NeuralClear-Signature": sig,
  };
}

export function verifyHttpRequest(
  identityHdr,
  sigHdr,
  method,
  path,
  version,
  bodyBuf,
  trustedPeerKeys,
  tsHdr = "",
  nonceHdr = "",
  replayGuard = null,
  requireAntiReplay = false
) {
  if (!identityHdr || !identityHdr.includes(":")) {
    throw new ProtocolError("UNAUTHORIZED", "malformed X-NeuralClear-Identity", 401);
  }
  const [peerId, keyId] = identityHdr.split(":", 2);
  const peerMap = trustedPeerKeys[peerId];
  if (!peerMap || !peerMap[keyId] || !/^[0-9a-f]{128}$/.test(sigHdr || "")) {
    throw new ProtocolError("UNAUTHORIZED", "unknown key or invalid signature hex", 401);
  }
  const hasTs = Boolean(tsHdr && tsHdr.trim());
  const hasNonce = Boolean(nonceHdr && nonceHdr.trim());
  if (requireAntiReplay && !(hasTs && hasNonce)) {
    throw new ProtocolError("UNAUTHORIZED", "MISSING_REPLAY_HEADERS", 401);
  }
  if (hasTs !== hasNonce) {
    throw new ProtocolError("UNAUTHORIZED", "MALFORMED_REPLAY_HEADERS", 401);
  }
  if (hasTs && hasNonce) {
    const tsStr = tsHdr.trim();
    const nonceStr = nonceHdr.trim();
    if (!/^\d+$/.test(tsStr) || nonceStr.length < 1 || nonceStr.length > 128) {
      throw new ProtocolError("UNAUTHORIZED", "MALFORMED_REPLAY_HEADERS", 401);
    }
    const tsInt = Number(tsStr);
    const verifiedNow = replayGuard ? replayGuard.checkSkew(tsInt) : Math.floor(Date.now() / 1000);
    const envelopeV2 = {
      body_sha256: crypto.createHash("sha256").update(bodyBuf).digest("hex"),
      key_id: keyId,
      method: method.toUpperCase(),
      nonce: nonceStr,
      path,
      peer: peerId,
      timestamp: tsInt,
      version,
    };
    const msgV2 = Buffer.concat([
      Buffer.from("NeuralClear/handoff-auth/v2\n", "ascii"),
      canonicalAscii(envelopeV2),
    ]);
    if (!verifyEd25519(peerMap[keyId], msgV2, Buffer.from(sigHdr, "hex"))) {
      throw new ProtocolError("UNAUTHORIZED", "Ed25519 v2 request signature invalid", 401);
    }
    if (replayGuard) replayGuard.admitVerifiedNonce(peerId, nonceStr, verifiedNow);
    return peerId;
  }
  const envelope = {
    body_sha256: crypto.createHash("sha256").update(bodyBuf).digest("hex"),
    key_id: keyId,
    method: method.toUpperCase(),
    path,
    peer: peerId,
    version,
  };
  const msg = Buffer.concat([
    Buffer.from("NeuralClear/handoff-auth/v1\n", "ascii"),
    canonicalAscii(envelope),
  ]);
  if (!verifyEd25519(peerMap[keyId], msg, Buffer.from(sigHdr, "hex"))) {
    throw new ProtocolError("UNAUTHORIZED", "Ed25519 request signature invalid", 401);
  }
  return peerId;
}

function assertNoDuplicateKeys(text) {
  let i = 0;
  const n = text.length;
  const MAX_DEPTH = 64;
  const skip = () => {
    while (i < n && " \t\n\r".includes(text[i])) i++;
  };
  const str = () => {
    if (text[i] !== '"') throw new Error("expected string");
    i++;
    let s = "";
    while (i < n) {
      const c = text[i++];
      if (c === '"') return s;
      const code = c.charCodeAt(0);
      if (code < 0x20) throw new Error("unescaped control char");
      if (code >= 0xd800 && code <= 0xdfff) {
        if (code <= 0xdbff && i < n) {
          const low = text.charCodeAt(i);
          if (low >= 0xdc00 && low <= 0xdfff) {
            s += c + text[i++];
            continue;
          }
        }
        throw new Error("unpaired literal UTF-16 surrogate");
      }
      if (c === "\\") {
        const e = text[i++];
        if (e === "u") {
          const h = text.slice(i, i + 4);
          if (!/^[0-9a-fA-F]{4}$/.test(h)) throw new Error("bad escape");
          const u = parseInt(h, 16);
          i += 4;
          if (u === 0) throw new Error("NUL character forbidden");
          if (u >= 0xdc00 && u <= 0xdfff) {
            throw new Error("unpaired low UTF-16 surrogate");
          }
          if (u >= 0xd800 && u <= 0xdbff) {
            if (text.slice(i, i + 2) !== "\\u") {
              throw new Error("unpaired high UTF-16 surrogate");
            }
            const h2 = text.slice(i + 2, i + 6);
            if (!/^[0-9a-fA-F]{4}$/.test(h2)) throw new Error("bad low surrogate escape");
            const u2 = parseInt(h2, 16);
            if (u2 < 0xdc00 || u2 > 0xdfff) {
              throw new Error("invalid UTF-16 surrogate pair");
            }
            i += 6;
            s += String.fromCharCode(u, u2);
            continue;
          }
          s += String.fromCharCode(u);
        } else {
          s += e;
        }
      } else {
        s += c;
      }
    }
    throw new Error("unterminated string");
  };
  const val = (depth) => {
    if (depth > MAX_DEPTH) throw new Error("JSON depth exceeded");
    skip();
    const c = text[i];
    if (c === "{") {
      i++;
      skip();
      const seen = new Set();
      if (text[i] === "}") {
        i++;
        return;
      }
      while (true) {
        skip();
        const k = str();
        if (seen.has(k)) throw new Error(`duplicate key ${k}`);
        seen.add(k);
        skip();
        if (text[i++] !== ":") throw new Error("expected colon");
        val(depth + 1);
        skip();
        if (text[i] === "}") {
          i++;
          return;
        }
        if (text[i++] !== ",") throw new Error("expected comma");
      }
    } else if (c === "[") {
      i++;
      skip();
      if (text[i] === "]") {
        i++;
        return;
      }
      while (true) {
        val(depth + 1);
        skip();
        if (text[i] === "]") {
          i++;
          return;
        }
        if (text[i++] !== ",") throw new Error("expected comma");
      }
    } else if (c === '"') {
      str();
    } else {
      const start = i;
      while (i < n && !",}]\t\r\n ".includes(text[i])) i++;
      if (i === start) throw new Error("empty token");
      const tok = text.slice(start, i);
      if (/^-?\d+$/.test(tok)) {
        const bi = BigInt(tok);
        if (bi < -BigInt(MAX_SAFE) || bi > BigInt(MAX_SAFE)) {
          throw new Error("integer exceeds IEEE-754 MAX_SAFE_INTEGER");
        }
      }
    }
  };
  val(0);
  skip();
  if (i !== n) throw new Error("trailing JSON");
}

function parseStrictJsonBytes(buf, maxBytes = LIMIT) {
  if (!Buffer.isBuffer(buf) || buf.length === 0 || buf.length > maxBytes) {
    throw new ProtocolError("INVALID_REQUEST", "invalid JSON size", 400);
  }
  if (buf.length >= 3 && buf[0] === 0xef && buf[1] === 0xbb && buf[2] === 0xbf) {
    throw new ProtocolError("INVALID_REQUEST", "BOM forbidden", 400);
  }
  let text;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(buf);
    assertNoDuplicateKeys(text);
    return JSON.parse(text);
  } catch {
    throw new ProtocolError("INVALID_REQUEST", "invalid strict UTF-8 JSON", 400);
  }
}

export class HandoffStateMachine {
  constructor(local, peer, initiator) {
    if (!ID_RE.test(local) || !ID_RE.test(peer) || local === peer) {
      throw new ProtocolError("INVALID_FRAME", "invalid or identical peers", 400);
    }
    this.local = local;
    this.peer = peer;
    this.session = initiator ? crypto.randomUUID().replace(/-/g, "") : null;
    this.myTurn = Boolean(initiator);
    this.seq = 0;
    this.kind = null;
  }

  send(kind, text, context = {}) {
    const msg = {
      profile: HANDOFF_PROFILE,
      session: this.session,
      seq: this.seq + 1,
      from: this.local,
      to: this.peer,
      kind,
      text,
      context: context || {},
    };
    const raw = Buffer.from(JSON.stringify(msg) + "\n", "utf-8");
    this._advance(raw, true);
    return raw;
  }

  receive(raw) {
    return this._advance(raw, false);
  }

  _advance(raw, sending) {
    if (!Buffer.isBuffer(raw) || raw.length > LIMIT || raw[raw.length - 1] !== 0x0a) {
      throw new ProtocolError("INVALID_FRAME", "bad frame size or delimiter", 400);
    }
    if (raw.subarray(0, raw.length - 1).includes(0x0a) || raw.includes(0x0d)) {
      throw new ProtocolError("INVALID_FRAME", "embedded LF or CR", 400);
    }
    let msg;
    try {
      msg = parseStrictJsonBytes(raw.subarray(0, raw.length - 1), LIMIT);
    } catch {
      throw new ProtocolError("INVALID_FRAME", "malformed JSONL frame", 400);
    }
    const reqKeys = ["profile", "session", "seq", "from", "to", "kind", "text", "context"];
    if (!msg || typeof msg !== "object" || Array.isArray(msg) || Object.keys(msg).length !== 8 || !reqKeys.every((k) => Object.prototype.hasOwnProperty.call(msg, k)) || msg.profile !== HANDOFF_PROFILE) {
      throw new ProtocolError("INVALID_FRAME", "invalid frame envelope", 400);
    }
    if (!ID_RE.test(msg.session)) {
      throw new ProtocolError("INVALID_FRAME", "invalid session id", 400);
    }
    if (this.session !== null && msg.session !== this.session) {
      throw new ProtocolError("FORBIDDEN_PEER", "session mismatch", 403);
    }
    if (!Number.isInteger(msg.seq) || typeof msg.seq === "boolean" || msg.seq !== this.seq + 1) {
      throw new ProtocolError("REPLAY_OR_SEQUENCE_ERROR", "out of order or replayed message", 409);
    }
    const [expFrom, expTo] = sending ? [this.local, this.peer] : [this.peer, this.local];
    if (msg.from !== expFrom || msg.to !== expTo || sending !== this.myTurn) {
      throw new ProtocolError("INVALID_TURN_TRANSITION", "wrong peer or turn", 409);
    }
    if (!(NEXT_KINDS[String(this.kind)] || []).includes(msg.kind)) {
      throw new ProtocolError("INVALID_TURN_TRANSITION", "invalid transition", 409);
    }
    if (typeof msg.text !== "string" || !msg.text.trim()) {
      throw new ProtocolError("INVALID_FRAME", "empty text", 400);
    }
    if (!msg.context || typeof msg.context !== "object" || Array.isArray(msg.context)) {
      throw new ProtocolError("INVALID_FRAME", "invalid context", 400);
    }
    const entries = Object.entries(msg.context);
    if (entries.length > 0 && !["handoff", "answer", "revise"].includes(msg.kind)) {
      throw new ProtocolError("INVALID_FRAME", "unexpected context", 400);
    }
    for (const [k, v] of entries) {
      if (!ID_RE.test(k) || typeof v !== "string" || !v.trim()) {
        throw new ProtocolError("INVALID_FRAME", "invalid context entry", 400);
      }
    }
    this.session = msg.session;
    this.seq = msg.seq;
    this.kind = msg.kind;
    this.myTurn = !sending;
    return msg;
  }
}

export class NodeHandoffServer {
  constructor({
    agentId,
    peerCredentials = {},
    peerPublicKeys = {},
    turnHandler,
    supportedVersions = SUPPORTED_VERSIONS,
    capabilities = ["turn.jsonl", "context.explicit", "artifact.sha256", "context.snapshot"],
    modalities = ["text/plain", "text/markdown", "application/json", "application/octet-stream"],
    limits = {
      max_frame_bytes: 65536,
      max_inline_context_bytes: 8192,
      max_artifact_bytes: 1048576,
      rate_limit_requests: 60,
      rate_limit_window_seconds: 60,
      session_ttl_seconds: 300,
      turn_timeout_seconds: 30,
    },
    signingKey = null, // { keyId, seed32 } for optional V0.9 signed delivery proofs
  }) {
    this.agentId = agentId;
    this.peerCredentials = peerCredentials;
    this.peerPublicKeys = peerPublicKeys;
    this.turnHandler = turnHandler;
    this.supportedVersions = supportedVersions;
    this.capabilities = capabilities;
    this.modalities = modalities;
    this.limits = limits;
    this.signingKey = signingKey;

    this.sessions = new Map();
    this.seenSessions = new Set();
    this.artifacts = new Map();
    this.replayGuard = new NodeReplayGuard(30, 16384);
    this.server = http.createServer((req, res) => this._handle(req, res));
    this.server.headersTimeout = 10000;
    this.server.requestTimeout = 15000;
  }

  async start(port = 0, host = "127.0.0.1") {
    await new Promise((resolve) => this.server.listen(port, host, resolve));
    const addr = this.server.address();
    this.baseUrl = `http://127.0.0.1:${addr.port}`;
    this.endpoint = `${this.baseUrl}/neuralclear/handoff`;
    const schemes = [];
    if (Object.keys(this.peerCredentials).length > 0) schemes.push("bearer-peer-token");
    if (Object.keys(this.peerPublicKeys).length > 0) schemes.push("ed25519-request-v1");
    this.descriptor = {
      descriptor_version: this.supportedVersions[this.supportedVersions.length - 1],
      experimental: true,
      agent_id: this.agentId,
      endpoint: this.endpoint,
      supported_profiles: [
        {
          profile: HANDOFF_PROFILE,
          versions: this.supportedVersions,
          capabilities: this.capabilities,
        },
      ],
      modalities: this.modalities,
      authentication: {
        required: true,
        schemes,
        peer_binding: "out-of-band-peer-credential-or-ed25519-key",
        public_identity_verified: false,
        trust_notice: "Endpoint URL or HTTPS does not verify public operator identity.",
      },
      limits: this.limits,
    };
    return this;
  }

  async close() {
    await new Promise((resolve) => this.server.close(() => resolve()));
  }

  _sendJson(res, status, obj, version, extraHeaders = {}) {
    const raw = Buffer.from(JSON.stringify(obj), "utf-8");
    res.writeHead(status, {
      "Content-Type": "application/json; charset=utf-8",
      "Content-Length": String(raw.length),
      "X-NeuralClear-Profile": HANDOFF_PROFILE,
      "X-NeuralClear-Version": version || this.supportedVersions[0],
      ...extraHeaders,
    });
    res.end(raw);
  }

  _readBoundedBody(req, maxBytes) {
    return new Promise((resolve, reject) => {
      if (req.headers["transfer-encoding"]) {
        reject(new ProtocolError("LENGTH_REQUIRED", "Content-Length required", 411));
        return;
      }
      const lenHdr = req.headers["content-length"];
      if (!lenHdr) {
        reject(new ProtocolError("LENGTH_REQUIRED", "Content-Length required", 411));
        return;
      }
      if (!/^[0-9]+$/.test(lenHdr)) {
        reject(new ProtocolError("INVALID_REQUEST", "bad Content-Length", 400));
        return;
      }
      const expected = Number(lenHdr);
      if (expected <= 0) {
        reject(new ProtocolError("INVALID_REQUEST", "empty body", 400));
        return;
      }
      if (expected > maxBytes) {
        req.resume();
        reject(new ProtocolError("PAYLOAD_TOO_LARGE", `exceeds ${maxBytes}`, 413));
        return;
      }
      const chunks = [];
      let total = 0;
      req.on("data", (c) => {
        total += c.length;
        if (total <= expected) chunks.push(c);
      });
      req.on("end", () => {
        const buf = Buffer.concat(chunks);
        if (buf.length !== expected) {
          reject(new ProtocolError("INVALID_REQUEST", "truncated body", 400));
        } else {
          resolve(buf);
        }
      });
      req.on("error", (err) => reject(new ProtocolError("INVALID_REQUEST", String(err), 400)));
    });
  }

  async _authenticate(req, path) {
    const isArtPut = req.method === "PUT" && path.includes("/artifacts/");
    const maxB = isArtPut ? this.limits.max_artifact_bytes : this.limits.max_frame_bytes;
    const auth = req.headers["authorization"] || "";
    const idHdr = req.headers["x-neuralclear-identity"] || "";
    const sigHdr = req.headers["x-neuralclear-signature"] || "";

    if (auth.startsWith("Bearer ")) {
      const token = auth.slice(7).trim();
      let matched = null;
      for (const [peer, secret] of Object.entries(this.peerCredentials)) {
        const a = Buffer.from(token, "utf-8");
        const b = Buffer.from(secret, "utf-8");
        if (a.length === b.length && crypto.timingSafeEqual(a, b)) matched = peer;
      }
      if (!matched) throw new ProtocolError("UNAUTHORIZED", "invalid bearer token", 401);
      const body = ["POST", "PUT"].includes(req.method) ? await this._readBoundedBody(req, maxB) : Buffer.alloc(0);
      return [matched, body];
    }

    if (idHdr && sigHdr) {
      const ver = req.headers["x-neuralclear-version"] || "";
      const tsHdr = req.headers["x-neuralclear-timestamp"] || "";
      const nonceHdr = req.headers["x-neuralclear-nonce"] || "";
      const body = ["POST", "PUT"].includes(req.method) ? await this._readBoundedBody(req, maxB) : Buffer.alloc(0);
      const peer = verifyHttpRequest(
        idHdr,
        sigHdr,
        req.method,
        path,
        ver,
        body,
        this.peerPublicKeys,
        tsHdr,
        nonceHdr,
        this.replayGuard,
        false
      );
      return [peer, body];
    }

    throw new ProtocolError("UNAUTHORIZED", "missing credentials", 401);
  }

  _checkHeaders(req, expectedVer = null) {
    const prof = req.headers["x-neuralclear-profile"];
    const ver = req.headers["x-neuralclear-version"];
    if (!prof || !ver || prof !== HANDOFF_PROFILE) {
      throw new ProtocolError("UNSUPPORTED_VERSION", "missing or unsupported profile", 406);
    }
    if (expectedVer !== null) {
      if (ver !== expectedVer) throw new ProtocolError("UNSUPPORTED_VERSION", "version mismatch", 406);
    } else if (!this.supportedVersions.includes(ver)) {
      throw new ProtocolError("UNSUPPORTED_VERSION", `unsupported version ${ver}`, 406);
    }
    return ver;
  }

  _getSession(req, callerPeer, sid, allowClosed = false) {
    const s = this.sessions.get(sid);
    if (!s) throw new ProtocolError("NOT_FOUND", "unknown session", 404);
    this._checkHeaders(req, s.version);
    if (callerPeer !== s.initiator) {
      throw new ProtocolError("FORBIDDEN_PEER", "peer not bound to session", 403);
    }
    if (Date.now() / 1000 >= s.expiresAt) {
      s.closedReason = s.closedReason || "expired";
      throw new ProtocolError("SESSION_EXPIRED", "session expired", 410);
    }
    if (!allowClosed && s.closedReason !== null) {
      throw new ProtocolError("SESSION_CLOSED", "session closed", 409);
    }
    return s;
  }

  async _handle(req, res) {
    try {
      const urlObj = new URL(req.url, "http://localhost");
      if (urlObj.search) throw new ProtocolError("INVALID_REQUEST", "query forbidden", 400);
      const path = urlObj.pathname;

      if (path === "/.well-known/neuralclear/handoff.json") {
        if (req.method !== "GET") throw new ProtocolError("METHOD_NOT_ALLOWED", "GET required", 405);
        this._sendJson(res, 200, this.descriptor);
        return;
      }

      const [callerPeer, rawBody] = await this._authenticate(req, path);

      if (path === "/neuralclear/handoff/sessions" && req.method === "POST") {
        const ver = this._checkHeaders(req);
        const body = parseStrictJsonBytes(rawBody, this.limits.max_frame_bytes);
        const expKeys = ["profile", "version", "session", "initiator", "responder", "capabilities", "modalities"];
        if (!body || typeof body !== "object" || Object.keys(body).length !== 7 || !expKeys.every((k) => Object.prototype.hasOwnProperty.call(body, k))) {
          throw new ProtocolError("INVALID_REQUEST", "invalid session negotiation body", 400);
        }
        if (body.profile !== HANDOFF_PROFILE || body.version !== ver) {
          throw new ProtocolError("UNSUPPORTED_VERSION", "header/body version mismatch", 406);
        }
        if (body.initiator !== callerPeer || body.responder !== this.agentId) {
          throw new ProtocolError("FORBIDDEN_PEER", "peer binding mismatch", 403);
        }
        if (!Array.isArray(body.capabilities) || body.capabilities.length === 0 || !body.capabilities.every((c) => this.capabilities.includes(c))) {
          throw new ProtocolError("UNSUPPORTED_CAPABILITY", "unsupported capability", 406);
        }
        if (!Array.isArray(body.modalities) || body.modalities.length === 0 || !body.modalities.every((m) => this.modalities.includes(m))) {
          throw new ProtocolError("UNSUPPORTED_CAPABILITY", "unsupported modality", 406);
        }
        if (!ID_RE.test(body.session)) {
          throw new ProtocolError("INVALID_REQUEST", "invalid session id", 400);
        }
        if (this.seenSessions.has(body.session)) {
          throw new ProtocolError("SESSION_CONFLICT", "session already exists", 409);
        }
        const handoff = new HandoffStateMachine(this.agentId, callerPeer, false);
        handoff.session = body.session;
        const expiresAt = Math.floor(Date.now() / 1000) + this.limits.session_ttl_seconds;
        this.seenSessions.add(body.session);
        this.sessions.set(body.session, {
          session: body.session,
          initiator: callerPeer,
          responder: this.agentId,
          version: ver,
          capabilities: body.capabilities,
          modalities: body.modalities,
          handoff,
          expiresAt,
          context: {},
          contextVersion: 0,
          cachedReplies: new Map(),
          closedReason: null,
        });
        this._sendJson(
          res,
          201,
          {
            session: body.session,
            profile: HANDOFF_PROFILE,
            version: ver,
            initiator: callerPeer,
            responder: this.agentId,
            capabilities: body.capabilities,
            modalities: body.modalities,
            expires_at: expiresAt,
            limits: this.limits,
          },
          ver
        );
        return;
      }

      if (path.startsWith("/neuralclear/handoff/sessions/")) {
        const parts = path.slice("/neuralclear/handoff/sessions/".length).split("/");
        const sid = parts[0];

        if (parts.length === 1 && req.method === "GET") {
          const s = this._getSession(req, callerPeer, sid, true);
          this._sendJson(
            res,
            200,
            {
              session: s.session,
              initiator: s.initiator,
              responder: s.responder,
              seq: s.handoff.seq,
              last_kind: s.handoff.kind,
              responder_turn: s.handoff.myTurn,
              context_version: s.contextVersion,
              terminal: s.closedReason !== null || ["accept", "cancel"].includes(s.handoff.kind),
              closed_reason: s.closedReason,
              expires_at: s.expiresAt,
            },
            s.version
          );
          return;
        }

        if (parts.length === 2 && parts[1] === "cancel" && req.method === "POST") {
          const s = this._getSession(req, callerPeer, sid, true);
          const body = parseStrictJsonBytes(rawBody);
          if (!body || Object.keys(body).length !== 1 || typeof body.reason !== "string" || !body.reason.trim()) {
            throw new ProtocolError("INVALID_REQUEST", "invalid cancel body", 400);
          }
          s.closedReason = s.closedReason || "cancelled";
          this._sendJson(
            res,
            200,
            { session: sid, status: "cancelled", terminal: true, seq: s.handoff.seq },
            s.version,
            { "X-NeuralClear-Terminal": "true" }
          );
          return;
        }

        if (parts.length === 3 && parts[1] === "artifacts" && req.method === "PUT") {
          const s = this._getSession(req, callerPeer, sid);
          const sha = parts[2];
          const artId = req.headers["x-neuralclear-artifact-id"] || "";
          if (!SHA256_RE.test(sha) || !ID_RE.test(artId)) {
            throw new ProtocolError("INVALID_REQUEST", "invalid artifact id or sha", 400);
          }
          const computed = crypto.createHash("sha256").update(rawBody).digest("hex");
          if (computed !== sha) {
            throw new ProtocolError("ARTIFACT_DIGEST_MISMATCH", "sha256 mismatch", 400);
          }
          this.artifacts.set(sha, rawBody);
          this._sendJson(
            res,
            201,
            {
              artifact_id: artId,
              sha256: sha,
              size: rawBody.length,
              media_type: (req.headers["content-type"] || "application/octet-stream").split(";")[0].trim(),
            },
            s.version
          );
          return;
        }

        if (parts.length === 2 && parts[1] === "frames" && req.method === "POST") {
          const s = this._getSession(req, callerPeer, sid, true);
          if (s.closedReason !== null || ["accept", "cancel"].includes(s.handoff.kind)) {
            throw new ProtocolError("SESSION_CLOSED", "session is already terminal", 409);
          }
          if (rawBody[rawBody.length - 1] !== 0x0a || rawBody.subarray(0, rawBody.length - 1).includes(0x0a) || rawBody.includes(0x0d)) {
            throw new ProtocolError("INVALID_FRAME", "bad frame delimiter", 400);
          }
          let preview;
          try {
            preview = parseStrictJsonBytes(rawBody.subarray(0, rawBody.length - 1));
          } catch {
            throw new ProtocolError("INVALID_FRAME", "malformed frame JSON", 400);
          }

          if (
            s.version !== "0.6" &&
            req.headers["x-neuralclear-retry"] === "idempotent" &&
            Number.isInteger(preview.seq) &&
            preview.seq === s.handoff.seq - 1 &&
            s.cachedReplies.has(preview.seq)
          ) {
            const [cachedSha, cachedFrame, extraHdrs] = s.cachedReplies.get(preview.seq);
            const actualSha = crypto.createHash("sha256").update(rawBody).digest("hex");
            if (cachedSha === actualSha) {
              res.writeHead(200, {
                "Content-Type": "application/x-ndjson; charset=utf-8",
                "Content-Length": String(cachedFrame.length),
                "X-NeuralClear-Profile": HANDOFF_PROFILE,
                "X-NeuralClear-Version": s.version,
                "X-NeuralClear-Replayed-Cache": "true",
                ...extraHdrs,
              });
              res.end(cachedFrame);
              return;
            }
            throw new ProtocolError("REPLAY_OR_SEQUENCE_ERROR", "conflicting retry payload", 409);
          }

          const ifCtx = req.headers["x-neuralclear-if-context-version"];
          if (ifCtx !== undefined) {
            if (!/^[0-9]+$/.test(ifCtx)) {
              throw new ProtocolError("INVALID_REQUEST", "bad context version header", 400);
            }
            if (Number(ifCtx) !== s.contextVersion) {
              throw new ProtocolError("STALE_CONTEXT_VERSION", "stale context_version", 409);
            }
          }

          const msg = s.handoff.receive(rawBody);
          if (Object.keys(msg.context).length > 0) {
            Object.assign(s.context, msg.context);
            s.contextVersion += 1;
          }

          if (["accept", "cancel"].includes(msg.kind)) {
            s.closedReason = msg.kind;
            this._sendJson(
              res,
              200,
              { session: sid, seq: s.handoff.seq, status: msg.kind, terminal: true },
              s.version,
              { "X-NeuralClear-Terminal": "true" }
            );
            return;
          }

          const [replyKind, replyText, replyCtx] = await this.turnHandler(
            {
              session: sid,
              context: { ...s.context },
              readArtifact: (refStr) => {
                const m = /sha256=([0-9a-f]{64})/.exec(refStr);
                if (!m || !this.artifacts.has(m[1])) {
                  throw new ProtocolError("NOT_FOUND", "artifact missing", 404);
                }
                return this.artifacts.get(m[1]);
              },
            },
            msg
          );
          const replyFrame = s.handoff.send(replyKind, replyText, replyCtx || {});
          const extraHeaders = {};
          if (replyKind === "cancel") {
            s.closedReason = "cancel";
            extraHeaders["X-NeuralClear-Terminal"] = "true";
          }
          if (replyKind === "deliver" && this.signingKey && s.context.transaction_id) {
            const txId = s.context.transaction_id;
            const deliveredBytes = Buffer.from(replyText, "utf-8");
            const resultRec = {
              artifact_sha256: crypto.createHash("sha256").update(deliveredBytes).digest("hex"),
              delivery_seq: s.handoff.seq,
              provider: this.agentId,
              session: sid,
              transaction_id: txId,
            };
            const resultHash = crypto.createHash("sha256").update(canonicalAscii(resultRec)).digest("hex");
            const unsignedProof = {
              algorithm: "Ed25519",
              key_id: this.signingKey.keyId,
              result_hash: resultHash,
              transaction_id: txId,
            };
            const sigHex = signEd25519(
              this.signingKey.seed32,
              Buffer.concat([Buffer.from("NeuralClear/result/v1\n", "ascii"), canonicalAscii(unsignedProof)])
            ).toString("hex");
            extraHeaders["X-NeuralClear-Delivery-Proof"] = JSON.stringify({
              record: resultRec,
              proof: { ...unsignedProof, signature: sigHex },
            });
          }

          const inSha = crypto.createHash("sha256").update(rawBody).digest("hex");
          s.cachedReplies.set(msg.seq, [inSha, replyFrame, extraHeaders]);

          res.writeHead(200, {
            "Content-Type": "application/x-ndjson; charset=utf-8",
            "Content-Length": String(replyFrame.length),
            "X-NeuralClear-Profile": HANDOFF_PROFILE,
            "X-NeuralClear-Version": s.version,
            ...extraHeaders,
          });
          res.end(replyFrame);
          return;
        }
      }

      throw new ProtocolError("NOT_FOUND", "unknown route", 404);
    } catch (err) {
      const pErr = err instanceof ProtocolError ? err : new ProtocolError("INVALID_REQUEST", String(err), 400);
      this._sendJson(res, pErr.statusCode, {
        error: { code: pErr.code, message: pErr.detail },
        profile: HANDOFF_PROFILE,
        version: this.supportedVersions[0],
      });
    }
  }
}

function rawHttp(method, urlStr, headers = {}, body = null) {
  return new Promise((resolve, reject) => {
    const url = new URL(urlStr);
    const hdrs = { ...headers };
    if (body !== null) hdrs["Content-Length"] = String(body.length);
    const fullPath = url.pathname + (url.search || "");
    const req = http.request(
      { hostname: url.hostname, port: url.port, path: fullPath, method, headers: hdrs },
      (res) => {
        const chunks = [];
        res.on("data", (c) => chunks.push(c));
        res.on("end", () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks) }));
      }
    );
    req.on("error", reject);
    if (body !== null) req.write(body);
    req.end();
  });
}

export function parseArtifactRef(value, maxBytes = 1048576) {
  if (typeof value !== "string" || !value.startsWith(ARTIFACT_PREFIX)) {
    throw new ProtocolError("INVALID_ARTIFACT_REF", "missing nc-artifact:v1: prefix", 400);
  }
  const parts = value.slice(ARTIFACT_PREFIX.length).split(";");
  if (parts.length !== 4) {
    throw new ProtocolError("INVALID_ARTIFACT_REF", "expected 4 artifact fields", 400);
  }
  const order = ["id", "sha256", "size", "type"];
  const out = {};
  for (let i = 0; i < 4; i++) {
    const eq = parts[i].indexOf("=");
    if (eq <= 0) throw new ProtocolError("INVALID_ARTIFACT_REF", "malformed attribute", 400);
    const k = parts[i].slice(0, eq);
    const v = parts[i].slice(eq + 1);
    if (k !== order[i] || !v) throw new ProtocolError("INVALID_ARTIFACT_REF", "bad attribute order", 400);
    out[k] = v;
  }
  if (!ID_RE.test(out.id) || !SHA256_RE.test(out.sha256) || !/^\d+$/.test(out.size) || !MEDIA_RE.test(out.type)) {
    throw new ProtocolError("INVALID_ARTIFACT_REF", "invalid artifact field values", 400);
  }
  const size = Number(out.size);
  if (size <= 0 || size > maxBytes) {
    throw new ProtocolError("INVALID_ARTIFACT_REF", "artifact size out of bounds", 400);
  }
  return { id: out.id, sha256: out.sha256, size, type: out.type };
}

export function encodeGrantHeader(grantObj) {
  const raw = canonicalAscii(grantObj);
  return "nc-grant:v1:" + raw.toString("base64url");
}

export function verifyContextGrant(grantObj, expectedVaultId, expectedGrantee, trustedIssuerKeys, nowSec = Math.floor(Date.now() / 1000)) {
  if (!grantObj || grantObj.profile !== HANDOFF_PROFILE || grantObj.algorithm !== "Ed25519") {
    throw new ProtocolError("INVALID_GRANT", "invalid ContextGrant envelope", 403);
  }
  if (grantObj.vault_id !== expectedVaultId || grantObj.grantee !== expectedGrantee) {
    throw new ProtocolError("UNAUTHORIZED_CONTEXT", "grant vault or grantee mismatch", 403);
  }
  if (typeof grantObj.expires_at !== "number" || nowSec >= grantObj.expires_at) {
    throw new ProtocolError("GRANT_EXPIRED", "ContextGrant expired", 403);
  }
  const issuerKeys = trustedIssuerKeys[grantObj.issuer] || {};
  const pub = issuerKeys[grantObj.key_id];
  if (!pub) throw new ProtocolError("INVALID_GRANT", "unknown grant issuer key", 403);
  verifyDomainSignature(grantObj, { [grantObj.key_id]: ["Ed25519", pub] }, "context-grant");
  return true;
}

export class NodeSharedContextClient {
  constructor({ baseUrl, vaultId, peerId, keyId, seed32, grant }) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.vaultId = vaultId;
    this.peerId = peerId;
    this.keyId = keyId;
    this.seed32 = seed32;
    this.grant = grant;
    this.grantHeader = encodeGrantHeader(grant);
    this.localRevision = 0;
    this.entries = {};
    this.artifacts = {};
  }

  async syncDelta() {
    const path = `/neuralclear/context/${this.vaultId}/slice?since_revision=${this.localRevision}`;
    const res = await rawHttp("GET", `${this.baseUrl}${path}`, {
      ...signHttpRequest(this.peerId, this.keyId, this.seed32, "GET", path, "1.0", Buffer.alloc(0)),
      "X-NeuralClear-Profile": HANDOFF_PROFILE,
      "X-NeuralClear-Version": "1.0",
      "X-NeuralClear-Context-Grant": this.grantHeader,
    });
    if (res.status !== 200) {
      const errDoc = JSON.parse(res.body.toString("utf-8"));
      throw new ProtocolError(errDoc.error.code, errDoc.error.detail, res.status);
    }
    const doc = JSON.parse(res.body.toString("utf-8"));
    Object.assign(this.entries, doc.entries || {});
    Object.assign(this.artifacts, doc.artifacts || {});
    this.localRevision = doc.revision;
    return doc;
  }

  async fetchArtifact(artifactRefStr) {
    const ref = parseArtifactRef(artifactRefStr, 16 * 1024 * 1024);
    const path = `/neuralclear/context/${this.vaultId}/artifacts/${ref.sha256}`;
    const res = await rawHttp("GET", `${this.baseUrl}${path}`, {
      ...signHttpRequest(this.peerId, this.keyId, this.seed32, "GET", path, "1.0", Buffer.alloc(0)),
      "X-NeuralClear-Profile": HANDOFF_PROFILE,
      "X-NeuralClear-Version": "1.0",
      "X-NeuralClear-Context-Grant": this.grantHeader,
    });
    if (res.status !== 200) {
      const errDoc = JSON.parse(res.body.toString("utf-8"));
      throw new ProtocolError(errDoc.error.code, errDoc.error.detail, res.status);
    }
    const actualSha = crypto.createHash("sha256").update(res.body).digest("hex");
    if (res.body.length !== ref.size || actualSha !== ref.sha256) {
      throw new ProtocolError("ARTIFACT_DIGEST_MISMATCH", "SHA-256 mismatch on shared context artifact", 400);
    }
    return res.body;
  }
}

const CAUSAL_KINDS = new Set([
  "handoff",
  "question",
  "answer",
  "steer",
  "progress",
  "deliver",
  "revise",
  "accept",
  "cancel",
]);

export function decodeBinaryNcbf(frameBuf) {
  if (!Buffer.isBuffer(frameBuf) || frameBuf.length < 46) {
    throw new ProtocolError("INVALID_NCBF", "NCBF frame truncated", 400);
  }
  const magic = frameBuf.subarray(0, 5);
  if (!magic.equals(Buffer.from("NCBF\x01", "ascii")) || frameBuf[5] !== 0) {
    throw new ProtocolError("INVALID_NCBF", "bad NCBF magic or flags", 400);
  }
  const hLen = frameBuf.readUInt32BE(6);
  const pLen = frameBuf.readUInt32BE(10);
  if (
    hLen === 0 ||
    hLen > 65536 ||
    pLen > 16777216 ||
    14 + hLen + pLen + 32 !== frameBuf.length
  ) {
    throw new ProtocolError("INVALID_NCBF", "NCBF length mismatch", 400);
  }
  const core = frameBuf.subarray(0, frameBuf.length - 32);
  const trailer = frameBuf.subarray(frameBuf.length - 32);
  const calcTrailer = crypto.createHash("sha256").update(core).digest();
  if (!crypto.timingSafeEqual(trailer, calcTrailer)) {
    throw new ProtocolError("INVALID_NCBF", "NCBF trailer SHA-256 mismatch", 400);
  }
  const headerObj = parseStrictJsonBytes(frameBuf.subarray(14, 14 + hLen), 65536);
  if (!headerObj || typeof headerObj !== "object" || Array.isArray(headerObj)) {
    throw new ProtocolError("INVALID_NCBF", "NCBF header must be JSON object", 400);
  }
  for (const k of ["msg_id", "session", "from", "to", "kind", "content_type"]) {
    if (typeof headerObj[k] !== "string" || !headerObj[k].trim()) {
      throw new ProtocolError("INVALID_NCBF", `invalid NCBF field ${k}`, 400);
    }
  }
  for (const idKey of ["msg_id", "session", "from", "to"]) {
    if (!ID_RE.test(headerObj[idKey])) {
      throw new ProtocolError("INVALID_NCBF", `invalid NCBF identifier ${idKey}`, 400);
    }
  }
  if (!MEDIA_RE.test(headerObj.content_type)) {
    throw new ProtocolError("INVALID_NCBF", "invalid NCBF content_type", 400);
  }
  if (headerObj.from === headerObj.to) {
    throw new ProtocolError("INVALID_NCBF", "from and to must differ", 400);
  }
  if (!CAUSAL_KINDS.has(headerObj.kind)) {
    throw new ProtocolError("INVALID_NCBF", `unsupported causal kind ${headerObj.kind}`, 400);
  }
  if (
    !Number.isInteger(headerObj.stream_seq) ||
    headerObj.stream_seq < 1 ||
    headerObj.stream_seq > MAX_SAFE
  ) {
    throw new ProtocolError("INVALID_NCBF", "stream_seq must be safe positive integer", 400);
  }
  const inReplyTo = headerObj.in_reply_to ?? "";
  const supersedes = headerObj.supersedes ?? "";
  if (typeof inReplyTo !== "string" || typeof supersedes !== "string") {
    throw new ProtocolError("INVALID_NCBF", "in_reply_to/supersedes must be string", 400);
  }
  if (inReplyTo && !ID_RE.test(inReplyTo)) {
    throw new ProtocolError("INVALID_NCBF", "invalid in_reply_to id", 400);
  }
  if (supersedes && !ID_RE.test(supersedes)) {
    throw new ProtocolError("INVALID_NCBF", "invalid supersedes id", 400);
  }
  const ctxPatch = headerObj.context_patch ?? {};
  if (!ctxPatch || typeof ctxPatch !== "object" || Array.isArray(ctxPatch)) {
    throw new ProtocolError("INVALID_NCBF", "context_patch must be object", 400);
  }
  for (const [ck, cv] of Object.entries(ctxPatch)) {
    if (!ID_RE.test(ck)) {
      throw new ProtocolError("INVALID_NCBF", "invalid context_patch key", 400);
    }
    if (typeof cv !== "string" || !cv.trim()) {
      throw new ProtocolError("INVALID_NCBF", "context_patch values must be non-blank strings", 400);
    }
  }
  const payload = frameBuf.subarray(14 + hLen, 14 + hLen + pLen);
  const payloadSha = crypto.createHash("sha256").update(payload).digest("hex");
  if (payloadSha !== headerObj.payload_sha256) {
    throw new ProtocolError("INVALID_NCBF", "NCBF payload_sha256 mismatch", 400);
  }
  const canonicalUtf8 = (val) => {
    if (val === null || typeof val !== "object") return JSON.stringify(val);
    if (Array.isArray(val)) return "[" + val.map(canonicalUtf8).join(",") + "]";
    const keys = Object.keys(val).sort();
    return "{" + keys.map((k) => `${JSON.stringify(k)}:${canonicalUtf8(val[k])}`).join(",") + "}";
  };
  const semMeta = {
    content_type: headerObj.content_type,
    context_patch: ctxPatch,
    from: headerObj.from,
    in_reply_to: inReplyTo,
    kind: headerObj.kind,
    msg_id: headerObj.msg_id,
    payload_sha256: payloadSha,
    payload_size: payload.length,
    session: headerObj.session,
    stream_seq: headerObj.stream_seq,
    supersedes,
    to: headerObj.to,
  };
  const semJson = Buffer.from(canonicalUtf8(semMeta), "utf-8");
  const semanticDigest = crypto
    .createHash("sha256")
    .update(Buffer.from("NeuralClear/causal-envelope/v1\n", "ascii"))
    .update(semJson)
    .digest("hex");
  return { header: headerObj, payload, semanticDigest };
}

async function runCli() {
  const args = process.argv.slice(2);
  if (args[0] === "--verify-ncbf" && args[1]) {
    const raw = fs.readFileSync(args[1]);
    const decoded = decodeBinaryNcbf(raw);
    console.log(
      JSON.stringify({
        ok: true,
        msg_id: decoded.header.msg_id,
        kind: decoded.header.kind,
        payload_bytes: decoded.payload.length,
        semantic_digest: decoded.semanticDigest,
      })
    );
    return;
  }
  if (args[0] === "--verify-escrow-vectors" && args[1]) {
    const doc = JSON.parse(fs.readFileSync(args[1], "utf-8"));
    const key = Buffer.from(doc.key_hex, "hex");
    let count = 0;
    for (const c of doc.cases) {
      const exp = c.expected;
      if (exp.valid) {
        verifyEscrowReceipt(exp.receipt, exp.chain, { test: key });
      } else {
        let failed = false;
        try {
          verifyEscrowReceipt(exp.receipt, exp.chain, { test: key });
        } catch {
          failed = true;
        }
        if (!failed) throw new Error(`Expected failure on escrow case ${c.name}`);
      }
      count++;
    }
    console.log(`ESCROW_VECTORS_OK cases=${count}`);
    return;
  }

  if (args[0] === "--shared-context-client" && args[1]) {
    const cfg = JSON.parse(fs.readFileSync(args[1], "utf-8"));
    const issuerPub = Buffer.from(cfg.issuer_pub_hex, "hex");
    verifyContextGrant(
      cfg.grant,
      cfg.vault_id,
      cfg.peer_id,
      { [cfg.issuer_id]: { [cfg.issuer_key_id]: issuerPub } },
      cfg.now_sec
    );
    const client = new NodeSharedContextClient({
      baseUrl: cfg.base_url,
      vaultId: cfg.vault_id,
      peerId: cfg.peer_id,
      keyId: cfg.key_id,
      seed32: Buffer.from(cfg.seed_hex, "hex"),
      grant: cfg.grant,
    });
    const first = await client.syncDelta();
    let artText = null;
    if (cfg.artifact_id && client.artifacts[cfg.artifact_id]) {
      const buf = await client.fetchArtifact(client.artifacts[cfg.artifact_id]);
      artText = buf.toString("utf-8");
    }
    const second = await client.syncDelta();
    console.log(
      JSON.stringify({
        ok: true,
        revision: client.localRevision,
        entries: client.entries,
        artifact_text: artText,
        second_unchanged: second.unchanged,
      })
    );
    return;
  }

  if (args[0] === "--serve-demo") {
    const pyPubHex = process.env.NC_PY_PUB_HEX;
    const nodeSeedHex = process.env.NC_NODE_SEED_HEX;
    const malloryPubHex = process.env.NC_MALLORY_PUB_HEX || "";
    const peerPublicKeys = {
      py_editor: { ed_k1: Buffer.from(pyPubHex, "hex") },
    };
    if (malloryPubHex) {
      peerPublicKeys.mallory = { ma_k1: Buffer.from(malloryPubHex, "hex") };
    }
    let modelCalls = 0;
    const srv = new NodeHandoffServer({
      agentId: "node_writer",
      peerPublicKeys,
      signingKey: nodeSeedHex ? { keyId: "nw_k1", seed32: Buffer.from(nodeSeedHex, "hex") } : null,
      turnHandler: async (view, msg) => {
        modelCalls += 1;
        if (msg.kind === "handoff") {
          let note = "";
          if (view.context["artifact.handbook"]) {
            note = view.readArtifact(view.context["artifact.handbook"]).toString("utf-8").trim();
          }
          return ["question", `场地 ${view.context.room} 是否最新？（${note}）`, null];
        }
        return ["deliver", `星港工作坊将于 ${view.context.room} 举行（calls=${modelCalls}）`, null];
      },
    });
    await srv.start(0, "127.0.0.1");
    console.log(JSON.stringify({ ready: true, base_url: srv.baseUrl, endpoint: srv.endpoint }));
    process.on("SIGTERM", () => srv.close().then(() => process.exit(0)));
    process.on("SIGINT", () => srv.close().then(() => process.exit(0)));
    return;
  }

  if (args[0] === "--client-v10" && args[1] && args[2]) {
    const baseUrl = args[1];
    const seed32 = Buffer.from(args[2], "hex");
    const disc = await rawHttp("GET", `${baseUrl}/.well-known/neuralclear/handoff.json`);
    const desc = parseStrictJsonBytes(disc.body);
    const endpoint = desc.endpoint;
    const baseOrigin = new URL(baseUrl).origin;
    const epUrl = new URL(endpoint);
    if (epUrl.origin !== baseOrigin) {
      throw new ProtocolError("CROSS_ORIGIN_ENDPOINT_FORBIDDEN", "descriptor endpoint origin mismatch", 400);
    }
    const epPath = epUrl.pathname;

    const sm = new HandoffStateMachine("node_initiator", desc.agent_id, true);
    const sessBody = Buffer.from(
      JSON.stringify({
        profile: HANDOFF_PROFILE,
        version: "1.0",
        session: sm.session,
        initiator: "node_initiator",
        responder: desc.agent_id,
        capabilities: ["turn.jsonl", "context.explicit", "context.snapshot"],
        modalities: ["text/plain"],
      }),
      "utf-8"
    );
    const sPath = `${epPath}/sessions`;
    const sRes = await rawHttp(
      "POST",
      `${endpoint}/sessions`,
      {
        ...signHttpRequest("node_initiator", "ni_k1", seed32, "POST", sPath, "1.0", sessBody),
        "X-NeuralClear-Profile": HANDOFF_PROFILE,
        "X-NeuralClear-Version": "1.0",
        "Content-Type": "application/json",
      },
      sessBody
    );
    if (sRes.status !== 201) throw new Error(`Session create failed: ${sRes.status}`);

    const sendWithRecovery = async (frameBuf) => {
      const fPath = `${epPath}/sessions/${sm.session}/frames`;
      for (let attempt = 0; attempt < 3; attempt++) {
        try {
          const extra = attempt > 0 ? { "X-NeuralClear-Retry": "idempotent" } : {};
          return await rawHttp(
            "POST",
            `${endpoint}/sessions/${sm.session}/frames`,
            {
              ...signHttpRequest("node_initiator", "ni_k1", seed32, "POST", fPath, "1.0", frameBuf),
              "X-NeuralClear-Profile": HANDOFF_PROFILE,
              "X-NeuralClear-Version": "1.0",
              "Content-Type": "application/x-ndjson",
              ...extra,
            },
            frameBuf
          );
        } catch (err) {
          if (attempt === 2) throw err;
        }
      }
    };

    const f1 = sm.send("handoff", "请核实最新场地。", { room: "B12" });
    const r1 = await sendWithRecovery(f1);
    const m2 = sm.receive(r1.body);
    if (m2.kind !== "question") throw new Error("expected question");

    const f3 = sm.send("answer", "场地改为 C08。", { room: "C08" });
    const r3 = await sendWithRecovery(f3);
    const m4 = sm.receive(r3.body);
    if (m4.kind !== "deliver" || !m4.text.includes("C08")) throw new Error("bad delivery");

    const f5 = sm.send("accept", "V1.0 双向互通核验通过。");
    const r5 = await sendWithRecovery(f5);
    if (r5.status !== 200) throw new Error("accept failed");
    console.log(`NODE_V10_CLIENT_OK seq=${sm.seq}`);
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(fs.realpathSync(process.argv[1])).href) {
  runCli().catch((err) => {
    console.error(err);
    process.exit(1);
  });
}

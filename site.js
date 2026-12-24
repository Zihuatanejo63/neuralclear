/* NeuralClear V5 — Apple Liquid Glass & Spring Physics Engine
 * Pure vanilla ES2022 · Zero external runtime dependencies.
 * All visual models illustrate protocol mechanics; no live financial transfers execute here.
 */
(function () {
  "use strict";

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  let LANG = "en";
  let focused = false;
  let springPos = 0; // 0 = Chaos, 1 = Focused Narrow Waist
  let springVel = 0;
  let activeVec = "torsion";
  let activeSnippet = 0;
  let prismPct = 52;
  let stagePointerX = 460;
  let stagePointerY = 170;

  /* ------------------------------------------------------------------
   * 1. COMPLETE BILINGUAL DICTIONARY (EN / ZH)
   * ------------------------------------------------------------------ */
  const COPY = {
    en: {
      navOverview: "Overview",
      navLayers: "L1–L5",
      navXray: "Wire Prism",
      navShield: "Trust Shield",
      navReceipt: "Proof",
      navStart: "Start",
      heroEyebrow: "Open Inter-Agent Protocol · MIT · Non-Custodial",
      h1Line1: "Collaboration,",
      h1Line2: "distilled to pure signal.",
      heroLead:
        "When autonomous agents delegate work across boundaries, raw point-to-point transcripts bloat context, leak private keys, and fracture trust. NeuralClear brings an open L1–L5 narrow waist—so intent flows effortlessly and every outcome carries verifiable proof.",
      stateChaos: "Unbounded O(N²) Transcript Copies",
      stateFocused: "Focused O(N) Narrow-Waist Conduit",
      btnFocus: "Focus through Narrow Waist",
      btnRelease: "Compare Unbounded O(N²)",
      m1Label: "Wire Transfer",
      m2Label: "Schema Prompt",
      m3Label: "Confidential Keys",
      m4Label: "Verified Suite",
      illCaption:
        "Interactive topology model anchored to the project's 9-task localhost loopback benchmark · Not live network traffic",
      portalKicker: "Five Modular Layers",
      portalTitle: "Engineered like a system.\nAdoptable one piece at a time.",
      lKicker: "L1 – L5 Architecture",
      lHeading: "A quiet narrow waist beneath every agent.",
      l1Title: "Connectivity & Narrow Waist",
      l1Body:
        "CausalEnvelope unites human-readable JSON-UTF8 and zero-Base64 binary NCBF-v1 under one canonical digest, bridging MCP and A2A with pinned-IP DNS guards.",
      l2Title: "Progressive Schema & Vault",
      l2Body:
        "On the project's localhost loopback benchmark, eliminates 99.55% of schema prompt bloat via Tier 0–2 ETag caching, while SharedContextVault stores multimodal assets once under revocable nc-grant:v1 tokens.",
      l3Title: "Full-Duplex Stream & Steer",
      l3Body:
        "One persistent HTTP/1.1 Keep-Alive SSE socket per specialist streams milestones with Last-Event-ID recovery and mid-flight steer updates without restarting work.",
      l4Title: "Cryptographic Authority & Saga",
      l4Body:
        "OpenSSL Ed25519 with 8-point torsion defense, self-certifying did:nc key rotation, TaintedValue isolation, and two-phase EffectCommitToken rollback.",
      l5Title: "Netted Settlement & Receipts",
      l5Body:
        "AcceptanceSpec validates deliverables before metering. Complementary to per-call HTTP x402: reconcile dozens of micro-actions into one verifiable receipt on any rail.",
      reelCaption: "Scroll gently to glide across all five independent layers",
      xKicker: "Dual-Format Wire Symmetry",
      xTitle1: "Slide the glass prism.",
      xTitle2: "One digest, zero bloat.",
      xSub:
        "Base64 encoding inflates 3D meshes, audio, and 48 KB SVG assets by 33%. Drag the frosted optical bar below to compare human-readable JSON-UTF8 on the left with raw NCBF-v1 binary frames on the right—both producing the exact same Ed25519 semantic digest.",
      digestTitle: "Invariant Semantic Digest",
      digestIdentical: "Identical Across Both Formats ✓",
      bKicker: "Loopback TCP Benchmark · 100 Tools + 48 KB SVG",
      bTitle: "Scale the workload, feel the quiet efficiency.",
      bScale: "Tasks / specialist",
      bNote:
        "Project localhost loopback benchmark: wire −94.35% (1,263,663 B to 71,365 B), schema −99.55% (822,213 B to 3,740 B), leaks 18 to 0.",
      bLink: "Benchmark report",
      sKicker: "Resilient by Construction · V1.3 Hardening",
      sTitle1: "Untrusted inputs,",
      sTitle2: "absorbed with grace.",
      sSub:
        "Peer outputs are never treated as trusted commands. Tap any real red-team vector tested in V1.3 to watch the optical boundary neutralize the anomaly before it touches your core runtime.",
      v1Name: "Edwards25519 Torsion Point",
      v2Name: "Peer Prompt-Rail Injection",
      v3Name: "DNS-Rebinding SSRF",
      v4Name: "2⁵³+1 Precision Drift",
      rKicker: "Verifiable Outcomes",
      rTitle1: "Crafted in code.",
      rTitle2: "Verified without trust.",
      rSub:
        "Glide the Liquid Glass optical loupe across the titanium settlement specimen below to inspect laser-engraved cryptographic proof metadata, backed by public CI logs and test-mode settlement reports.",
      tiSpecimen: "TEST-MODE SPECIMEN · NC-01",
      tiHeading: "Signed Net Receipt",
      ts1: "Test Settlement",
      ts2: "Substrate Commit",
      ts3: "Stripe Record",
      ts4: "Custody Model",
      ts4v: "Non-Custodial Credits",
      tiFoot: "Hover or tap to inspect with optical glass loupe · Visual representation, no live transfer runs here",
      d1Title: "V1.3.1 Dual-Stack CI — 100% Passing",
      d1Desc: "183 tests (0 failures) across pure-stdlib Python, OpenSSL Ed25519, and Node.js conformance.",
      d2Title: "Conformance & Adversarial Audit",
      d2Desc: "Torsion defense, did:nc rotation, pinned-IP DNS guard, I-JSON parity, and 2-phase Saga commit.",
      d3Title: "Strict escrow-v1 Offline Verification",
      d3Desc: "Stripe test collection → internal escrow → hash-chained metering → signed receipt verified VALID.",
      d4Title: "Test Transfer Created (JPY 73 Net)",
      d4Desc: "USD 0.50 → JPY 79 gross − JPY 6 fee = JPY 73 net test Transfer; payout follows balance availability.",
      fKicker: "Zero Dependencies · Ready in Three Minutes",
      fTitle1: "Build on the",
      fTitle2: "quiet foundation.",
      fSub:
        "Run the complete Python or Node.js reference substrate locally without cloud keys, or start a conversation to connect a real multi-agent workflow.",
      fCtaPartner: "Design Partner Inquiry",
      fCtaSpec: "Read Protocol Specification",
      copyBtn: "Copy",
      copiedBtn: "Copied ✓",
      boundaryNote:
        "Architectural & regulatory clarity: NeuralClear is an open inter-agent protocol and clearing-evidence prototype (MIT)—not a consumer super-app, proprietary agent OS, or licensed financial custodian. Cryptographic signatures and Merkle chains verify record integrity and authorization, not external physical truth. Internal escrow reserves credits; licensed partners provide real-world custody, KYC/AML compliance, and payouts. Never submit secrets or personal data in public GitHub issues.",
    },
    zh: {
      navOverview: "总览",
      navLayers: "五层架构",
      navXray: "光学棱镜",
      navShield: "信任护盾",
      navReceipt: "独立验真",
      navStart: "开始构建",
      heroEyebrow: "开放智能体底层协议 · MIT 许可 · 非持牌托管",
      h1Line1: "让跨智能体协作，",
      h1Line2: "凝练为纯粹的信号。",
      heroLead:
        "当智能体跨越边界彼此委托任务，传统的点对点全量对话拷贝会让上下文急剧膨胀、暴露私有密钥并割裂信任。NeuralClear 提供一套温润而严密的 L1–L5 开放窄腰基座，让意图轻盈流转，让每份结果自带密码学证明。",
      stateChaos: "未收敛的 O(N²) 全量上下文拷贝",
      stateFocused: "已收敛 · O(N) 液态光学窄腰通道",
      btnFocus: "通过窄腰透镜收敛",
      btnRelease: "对比传统 O(N²) 拷贝",
      m1Label: "网络传输体积",
      m2Label: "Schema 提示词",
      m3Label: "私有敏感密钥",
      m4Label: "双栈验证套件",
      illCaption: "基于本项目 9 任务 localhost loopback 实测建模 · 仅作拓扑示意，非实时网络流量",
      portalKicker: "五层解耦架构",
      portalTitle: "如精密系统般浑然一体，\n亦可逐层优雅接入。",
      lKicker: "L1 – L5 模块化基座",
      lHeading: "藏于每个智能体之下的安静窄腰。",
      l1Title: "连接层与窄腰信封",
      l1Body:
        "CausalEnvelope 将可读的 JSON-UTF8 与零 Base64 二进制 NCBF-v1 统一在同一份规范摘要下，内置固定 IP 防重绑定并无缝桥接 MCP 与 A2A。",
      l2Title: "渐进披露与共享保险库",
      l2Body:
        "本项目 localhost loopback 实测中，依托 Tier 0–2 与 ETag/304 缓存削减 99.55% 的 Schema 提示词体积；多模态资产在 SharedContextVault 仅存一份，凭可吊销的 nc-grant:v1 范围拉取。",
      l3Title: "全双工流式连接与纠偏",
      l3Body:
        "每位专家智能体仅复用 1 条 Keep-Alive SSE 长连接，支持 Last-Event-ID 断线续传，并可在执行中途无损注入 steer 调整指令。",
      l4Title: "密码学身份与两阶段门禁",
      l4Body:
        "恒定时间 OpenSSL 加速 Ed25519 并拦截 8 阶扭点，支持自证明 did:nc 双签轮换、污点数据隔离与两阶段 Saga 回滚。",
      l5Title: "净额清结算与可验证收据",
      l5Body:
        "AcceptanceSpec 在计量前校验交付物。与单次 HTTP x402 天然互补：将数十次微调用哈希链归并为一份跨任意支付轨道的签名净额收据。",
      reelCaption: "轻轻向下滚动，平缓滑过全部五层独立玻璃面板",
      xKicker: "文本与二进制双态同构",
      xTitle1: "滑动液态玻璃棱镜，",
      xTitle2: "同一摘要，零冗余膨胀。",
      xSub:
        "Base64 编码会让 3D 网格、音频与 48 KB 矢量包膨胀 33%。左右拖动下方磨砂光学滑条：左侧为人类可读的 JSON-UTF8，右侧直接透视原生 NCBF-v1 二进制帧，二者共享完全一致的 Ed25519 语义摘要。",
      digestTitle: "跨编码恒等语义摘要",
      digestIdentical: "双态摘要 100% 一致 ✓",
      bKicker: "本地 TCP 环回实测 · 100 项工具 + 48 KB 矢量包",
      bTitle: "拖动任务规模，感受安静的效率跃迁。",
      bScale: "每专家任务数",
      bNote:
        "本项目 localhost loopback 实测：网络传输从 1,263,663 B 降至 71,365 B（−94.35%），Schema 提示词从 822,213 B 降至 3,740 B（−99.55%），私有字段泄露从 18 次降至 0。",
      bLink: "查看完整基准报告",
      sKicker: "原生韧性设计 · V1.3 红队加固",
      sTitle1: "面对不可信输入，",
      sTitle2: "从容化解于边界之外。",
      sSub:
        "对端智能体的输出绝不会被当作可信指令。点击下方任一 V1.3 真实红队测试向量，观察光学信任边界如何在异常触及核心前将其优雅吸收。",
      v1Name: "Edwards25519 八阶扭点",
      v2Name: "对端输出提示词注入",
      v3Name: "DNS 重绑定内网穿透",
      v4Name: "2⁵³+1 跨语言整数漂移",
      rKicker: "可验证的协作成果",
      rTitle1: "精铸于代码，",
      rTitle2: "无需信任亦可验真。",
      rSub:
        "将鼠标或手指滑过下方的钛金属收据样本，透过液态玻璃光学放大镜检视激光微雕的密码学验真记录，每项数据均锚定公开 CI 与测试清分报告。",
      tiSpecimen: "测试模式样本 · NC-01",
      tiHeading: "签名净额清算收据",
      ts1: "测试结算链路",
      ts2: "底层基座提交",
      ts3: "Stripe 测试记录",
      ts4: "资金托管边界",
      ts4v: "非托管记账积分",
      tiFoot: "移动鼠标或轻触开启光学放大镜 · 本卡为防伪视觉样本，未在页面执行真实资金划转",
      d1Title: "V1.3.1 双栈 CI 矩阵 — 100% 全绿通过",
      d1Desc: "纯标准库 Python、OpenSSL 加速与零依赖 Node.js 共 183 项测试全过、0 失败。",
      d2Title: "协议一致性与红队安全审计",
      d2Desc: "完整覆盖扭点防御、did:nc 密钥轮换、固定 IP 防重绑定、I-JSON 一致性与两阶段 Saga。",
      d3Title: "严格 escrow-v1 离线独立验真",
      d3Desc: "Stripe 测试收款 → 内部托管预留 → 哈希链计量 → 签名收据独立验真返回 VALID。",
      d4Title: "跨币种测试划转记录（JPY 73 净额）",
      d4Desc: "USD 0.50 折算 JPY 79 毛额 − JPY 6 手续费 = JPY 73 净额；银行出金遵循可用周期。",
      fKicker: "零第三方依赖 · 三分钟本地启动",
      fTitle1: "在这一方安静基石上，",
      fTitle2: "构建下一代智能体协作。",
      fSub: "无需云端密钥即可在本地跑通完整 Python 或 Node.js 参考基座，或与我们联系，接入真实的多智能体业务流。",
      fCtaPartner: "发起设计伙伴对话",
      fCtaSpec: "阅读协议规范 SPEC.md",
      copyBtn: "复制",
      copiedBtn: "已复制 ✓",
      boundaryNote:
        "架构与合规透明声明：NeuralClear 是开放的底层智能体互通协议与清结算证据原型（MIT 许可）——并非面向消费者的超级应用、封闭操作系统或持牌金融托管机构。密码学签名与 Merkle 链仅证明记录完整性与授权链条，不代表外部物理世界事实。内部 escrow 仅预留记账积分；真实资金托管、KYC/AML 合规与法币清分由持牌金融合作方提供。公开 GitHub Issue 中请勿提交任何密钥或个人敏感信息。",
    },
  };

  const VECTORS = {
    torsion: {
      pill: { en: "NEUTRALIZED · RFC 8032", zh: "已拦截 · RFC 8032" },
      title: { en: "Edwards25519 8-Point Torsion Rejection", zh: "Edwards25519 八阶扭点前置剔除" },
      desc: {
        en: "Canonical scalar and small-order torsion points are rejected identically across OpenSSL Python and zero-dependency Node.js verifiers.",
        zh: "在验签入口统一拦截 8 个小阶扭点与非规范标量，确保 Python OpenSSL 与零依赖 Node.js 严格一致。",
      },
      code: "neuralclear/trust/crypto_accel.py · tests/test_foundation_v12.py",
    },
    taint: {
      pill: { en: "ISOLATED · 2-PHASE SAGA", zh: "已隔离 · 两阶段门禁" },
      title: { en: "TaintedValue Quarantine & EffectCommitToken", zh: "污点数据隔离与两阶段提交令牌" },
      desc: {
        en: "Peer outputs enter strictly as peer_untrusted_data; external side effects cannot execute without an explicit owner-signed EffectCommitToken.",
        zh: "对端返回自动封装为不可信数据，任何外部副作用未获所有者签发的 EffectCommitToken 均被静默阻断。",
      },
      code: "neuralclear/trust/taint_and_effects.py · tests/test_foundation_v12.py",
    },
    ssrf: {
      pill: { en: "PINNED · ZERO-TOCTOU", zh: "已锁定 · 零 TOCTOU" },
      title: { en: "Pinned-IP Anti-DNS-Rebinding Socket", zh: "固定 IP 零窗口防重绑定套接字" },
      desc: {
        en: "Resolves DNS once, blocks loopback, link-local, 169.254/16 metadata, and IPv4-mapped IPv6, then dials the verified IP directly without 3xx redirects.",
        zh: "单次解析后直接拨号已校验 IP，拦截 169.254 云元数据段、IPv4 映射 IPv6 及一切 3xx 重定向。",
      },
      code: "neuralclear/protocol/network_guard.py · tests/test_unexpected_angles_v13.py",
    },
    ijson: {
      pill: { en: "VERIFIED · RFC 7493", zh: "已对齐 · RFC 7493" },
      title: { en: "Cross-Language I-JSON 2⁵³ & Surrogate Parity", zh: "跨语言 RFC 7493 整数精度与代理符对齐" },
      desc: {
        en: "Enforces IEEE-754 safe integer bounds (±2⁵³−1), rejects lone UTF-16 surrogates and NUL bytes, and guarantees identical digests across runtimes.",
        zh: "强制校验 ±(2⁵³−1) 安全整数边界并拒绝孤立 UTF-16 代理符，彻底消除跨语言哈希分叉。",
      },
      code: "neuralclear/protocol/narrow_waist.py · sdk_js/neuralclear_v1.mjs",
    },
  };

  const SNIPPETS = [
    {
      label: "Quickstart CLI",
      code: `git clone https://github.com/Zihuatanejo63/neuralclear.git
cd neuralclear
git checkout v1.3.1

# Run 183 unit tests + bi-directional Python↔Node conformance
python3 -B -m unittest discover -s tests -v
node sdk_js/conformance_runner.mjs

# Reproduce the 4-way loopback TCP benchmark
python3 -B benchmarks/run_four_way_benchmark.py --tasks-per-specialist 3`,
    },
    {
      label: "SharedContextVault",
      code: `from neuralclear.protocol.shared_context import SharedContextVault

vault = SharedContextVault(storage_path="./vault.wal.jsonl")
vault.put("owner.private_margin_floor", {"min_pct": 42}, actor=owner_did)
vault.put_binary("assets/kit.svg", raw_svg_48kb, actor=owner_did)

# Scoped, revocable grant — confidential owner keys remain isolated
grant = vault.issue_grant(
    grantee_did="did:nc:agent_design",
    allow_prefixes=["assets/kit.svg"],
    ttl_seconds=300,
)
delta = vault.pull_authorized(grant, since_revision=0)`,
    },
    {
      label: "Node.js SSE + Steer",
      code: `import { NeuralClearSessionClient } from "./sdk_js/neuralclear_v1.mjs";

const session = new NeuralClearSessionClient({ baseUrl: peerUrl, did, privateKeyPem });

for await (const ev of session.startAndStream({ taskId: "t_9", capability: "eng.build" })) {
  if (ev.milestone === "draft_ready") {
    // Non-destructive mid-flight steer over the same Keep-Alive socket
    await session.steer("t_9", { targetBundleKb: 24, contrastTarget: "AAA" });
  }
}`,
    },
    {
      label: "StrictEscrow Netting",
      code: `curl -X POST "$GW/v1/channels/chan_8f58/settle"

# Reconciles 100 hash-chained micro-actions into one signed net receipt
→ {
    "tasks_metered": 100,
    "net_to_provider": 100,
    "refunded_to_buyer": 17,
    "protocol_fee": 3,
    "chain_head": "a90c44e2...",
    "signature": "ed25519:6f91c2a8..."
  }`,
    },
  ];

  /* ------------------------------------------------------------------
   * 2. ACT 01 · SPRING-DAMPED SILK FILAMENTS & LIQUID GLASS LENS
   * ------------------------------------------------------------------ */
  const SVG_NS = "http://www.w3.org/2000/svg";
  const silkGroup = document.getElementById("silk-threads");
  const FILAMENTS = 18;
  const silkPaths = [];
  const silkSeeds = [];

  for (let i = 0; i < FILAMENTS; i++) {
    const p = document.createElementNS(SVG_NS, "path");
    p.setAttribute("stroke-width", i % 4 === 0 ? "2" : "1.25");
    silkGroup.appendChild(p);
    silkPaths.push(p);
    silkSeeds.push({
      yStart: 36 + (i / (FILAMENTS - 1)) * 268,
      yEnd: 36 + (((i * 5 + 4) % FILAMENTS) / (FILAMENTS - 1)) * 268,
      spreadA: (i % 2 === 0 ? 1 : -1) * (82 + (i % 5) * 24),
      spreadB: (i % 3 === 0 ? -1 : 1) * (90 + (i % 4) * 22),
      phase: i * 0.55,
      privateKey: i % 6 === 0,
    });
  }

  function stepSilkPhysics(dt, time) {
    const target = focused ? 1 : 0;
    if (reducedMotion.matches) {
      springPos = target;
      springVel = 0;
    } else {
      // Authentic critically-damped Apple-feel spring
      const stiffness = 110;
      const damping = 16;
      const force = (target - springPos) * stiffness - springVel * damping;
      springVel += force * dt;
      springPos += springVel * dt;
    }

    const m = Math.max(0, Math.min(1.06, springPos));
    const inv = 1 - Math.min(1, m);
    const pxOff = (stagePointerX - 460) * 0.1 * inv;
    const pyOff = (stagePointerY - 170) * 0.14 * inv;

    for (let i = 0; i < FILAMENTS; i++) {
      const s = silkSeeds[i];
      const breathe = reducedMotion.matches ? 0 : Math.sin(time * 0.85 + s.phase) * 16 * inv;

      const y0 = s.yStart * inv + (98 + (i / (FILAMENTS - 1)) * 144) * m;
      const y1 = s.yEnd * inv + (98 + (i / (FILAMENTS - 1)) * 144) * m;
      const c1x = 260 * inv + 372 * m + pxOff;
      const c1y = (s.yStart + s.spreadA + breathe) * inv + 170 * m + pyOff;
      const c2x = 660 * inv + 548 * m - pxOff;
      const c2y = (s.yEnd + s.spreadB - breathe) * inv + 170 * m - pyOff;

      silkPaths[i].setAttribute(
        "d",
        `M 48 ${y0.toFixed(1)} C ${c1x.toFixed(1)} ${c1y.toFixed(1)}, ${c2x.toFixed(1)} ${c2y.toFixed(1)}, 872 ${y1.toFixed(1)}`
      );

      if (m > 0.5) {
        silkPaths[i].setAttribute("stroke", s.privateKey ? "rgba(0,113,227,0.14)" : "url(#grad-focused)");
        silkPaths[i].setAttribute("stroke-dasharray", s.privateKey ? "3 6" : "none");
      } else {
        silkPaths[i].setAttribute("stroke", "url(#grad-chaos)");
        silkPaths[i].setAttribute("stroke-dasharray", "none");
      }
    }

    const halo = document.getElementById("lens-halo");
    const jewel = document.getElementById("lens-jewel");
    const curves = document.getElementById("lens-curves");
    if (halo && !reducedMotion.matches) {
      halo.setAttribute("transform", `rotate(${((time * (10 + m * 28)) % 360).toFixed(1)})`);
    }
    if (jewel) jewel.setAttribute("fill", m > 0.5 ? "#0071E3" : "#D96B52");
    if (curves) curves.setAttribute("stroke", m > 0.5 ? "#0071E3" : "#1D1D1F");
  }

  function setFocusedState(next) {
    focused = Boolean(next);
    const btn = document.getElementById("waist-btn");
    const dot = document.getElementById("sc-dot");
    btn.classList.toggle("active", focused);
    btn.setAttribute("aria-pressed", String(focused));
    dot.classList.toggle("focused", focused);

    document.getElementById("waist-btn-txt").textContent = focused ? COPY[LANG].btnRelease : COPY[LANG].btnFocus;
    document.getElementById("sc-state").textContent = focused ? COPY[LANG].stateFocused : COPY[LANG].stateChaos;

    const wEl = document.getElementById("m-wire");
    const sEl = document.getElementById("m-schema");
    const lEl = document.getElementById("m-leaks");

    if (focused) {
      wEl.textContent = "71.4 KB (-94.35%)";
      sEl.textContent = "3.7 KB (-99.55%)";
      lEl.textContent = LANG === "zh" ? "0 泄露" : "0 Leaks";
      [wEl, sEl, lEl].forEach((el) => { el.className = "val-good"; });
    } else {
      wEl.textContent = "1.26 MB";
      sEl.textContent = "822 KB";
      lEl.textContent = LANG === "zh" ? "18 次暴露" : "18 Exposed";
      [wEl, sEl, lEl].forEach((el) => { el.className = "val-warn"; });
    }
  }

  document.getElementById("waist-btn").addEventListener("click", () => setFocusedState(!focused));
  const scStage = document.getElementById("sc-stage");
  scStage.addEventListener("click", () => setFocusedState(!focused));
  scStage.addEventListener("pointermove", (e) => {
    const r = scStage.getBoundingClientRect();
    stagePointerX = ((e.clientX - r.left) / Math.max(1, r.width)) * 920;
    stagePointerY = ((e.clientY - r.top) / Math.max(1, r.height)) * 340;
  });

  /* ------------------------------------------------------------------
   * 3. ACT 03 · BEVELED LIQUID GLASS PRISM LENS + BENCHMARK
   * ------------------------------------------------------------------ */
  const prismWin = document.getElementById("prism-window");
  const prismClip = document.getElementById("prism-clip");
  const prismBar = document.getElementById("prism-bar");
  let prismDragging = false;

  function setPrismSplit(pct) {
    prismPct = Math.max(10, Math.min(90, pct));
    prismClip.style.clipPath = `inset(0 ${(100 - prismPct).toFixed(2)}% 0 0)`;
    prismBar.style.left = `${prismPct.toFixed(2)}%`;
    prismBar.setAttribute("aria-valuenow", String(Math.round(prismPct)));
  }

  function movePrismTo(clientX) {
    const r = prismWin.getBoundingClientRect();
    setPrismSplit(((clientX - r.left) / Math.max(1, r.width)) * 100);
  }

  prismWin.addEventListener("pointerdown", (e) => {
    prismDragging = true;
    movePrismTo(e.clientX);
  });
  window.addEventListener("pointermove", (e) => {
    if (prismDragging) movePrismTo(e.clientX);
  });
  window.addEventListener("pointerup", () => (prismDragging = false));
  prismBar.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft") setPrismSplit(prismPct - 4);
    if (e.key === "ArrowRight") setPrismSplit(prismPct + 4);
  });
  setPrismSplit(52);

  function renderBenchmarkBars() {
    const k = Number(document.getElementById("bench-range").value) || 3;
    const n = k * 3;
    document.getElementById("bench-val").textContent = `${k}×3 = ${n}`;

    const m1 = Math.round((352350 / 9) * n);
    const m2 = Math.round((1263663 / 9) * n);
    const m3 = 147456 + 288 * n;
    const m4 = 52897 + 2052 * n;
    const topW = Math.max(m1, m2, m3, m4);
    const saved = ((1 - m4 / m2) * 100).toFixed(2);
    const fmt = (b) => (b >= 1e6 ? (b / 1e6).toFixed(2) + " MB" : (b / 1e3).toFixed(1) + " KB");

    const rows = [
      {
        win: false,
        title: LANG === "zh" ? "模式 1 · UI 屏幕轮询" : "Mode 1 · UI Screen Polling",
        meta: `${fmt(m1)} · 0 leaks`,
        w: (m1 / topW) * 100,
      },
      {
        win: false,
        title: LANG === "zh" ? "模式 2 · 无状态 100 工具全量 API" : "Mode 2 · Stateless Full-Schema API",
        meta: `${fmt(m2)} · ${2 * n} ${LANG === "zh" ? "次暴露" : "leaks"}`,
        w: (m2 / topW) * 100,
      },
      {
        win: false,
        title: LANG === "zh" ? "模式 3 · 普通点对点双边拷贝" : "Mode 3 · Plain Bilateral A2A",
        meta: `${fmt(m3)} · 6 ${LANG === "zh" ? "次暴露" : "leaks"}`,
        w: (m3 / topW) * 100,
      },
      {
        win: true,
        title: LANG === "zh" ? `模式 4 · NeuralClear V1.3（-${saved}%）` : `Mode 4 · NeuralClear V1.3 (-${saved}%)`,
        meta: `${fmt(m4)} · 0 ${LANG === "zh" ? "泄露" : "leaks"} · VALID ✓`,
        w: Math.max(2.8, (m4 / topW) * 100),
      },
    ];

    const box = document.getElementById("bg-bars");
    box.replaceChildren();
    rows.forEach((r) => {
      const wrap = document.createElement("div");
      wrap.className = "bb-row" + (r.win ? " win" : "");
      const meta = document.createElement("div");
      meta.className = "bb-meta";
      const s1 = document.createElement("span");
      s1.textContent = r.title;
      const s2 = document.createElement("span");
      s2.textContent = r.meta;
      meta.append(s1, s2);

      const track = document.createElement("div");
      track.className = "bb-track";
      const fill = document.createElement("div");
      fill.className = "bb-fill";
      fill.style.width = `${r.w.toFixed(1)}%`;
      track.appendChild(fill);

      wrap.append(meta, track);
      box.appendChild(wrap);
    });
  }
  document.getElementById("bench-range").addEventListener("input", renderBenchmarkBars);

  /* ------------------------------------------------------------------
   * 4. ACT 04 · RIPPLING LIQUID-GLASS OPTICAL TRUST SHIELD
   * ------------------------------------------------------------------ */
  let shieldRaf = 0;
  function updateShieldCopy(key) {
    const v = VECTORS[key] || VECTORS.torsion;
    document.getElementById("sr-pill").textContent = v.pill[LANG];
    document.getElementById("sr-title").textContent = v.title[LANG];
    document.getElementById("sr-desc").textContent = v.desc[LANG];
    document.getElementById("sr-code").textContent = v.code;
  }

  function triggerShieldPulse(key) {
    activeVec = key;
    document.querySelectorAll(".vp-card").forEach((c) => c.classList.toggle("active", c.dataset.vec === key));
    updateShieldCopy(key);

    cancelAnimationFrame(shieldRaf);
    if (reducedMotion.matches) return;

    const orb = document.getElementById("pulse-orb");
    const r1 = document.getElementById("ripple-1");
    const r2 = document.getElementById("ripple-2");
    const meniscus = document.getElementById("meniscus-outer");
    const tStart = performance.now();

    function animatePulse(now) {
      const p = Math.min(1, (now - tStart) / 860);
      if (p < 0.45) {
        const u = p / 0.45;
        const easeU = 1 - Math.pow(1 - u, 2);
        orb.setAttribute("cx", (118 + easeU * 198).toFixed(1));
        orb.setAttribute("opacity", "0.95");
        r1.setAttribute("opacity", "0");
        r2.setAttribute("opacity", "0");
      } else {
        const u = (p - 0.45) / 0.55;
        orb.setAttribute("opacity", String(Math.max(0, 1 - u * 4)));
        r1.setAttribute("r", (10 + u * 64).toFixed(1));
        r1.setAttribute("opacity", (0.85 * (1 - u)).toFixed(2));
        r2.setAttribute("r", (6 + u * 42).toFixed(1));
        r2.setAttribute("opacity", (0.65 * (1 - u)).toFixed(2));

        // Gentle elastic bow of the Liquid Glass meniscus
        const flex = Math.sin(u * Math.PI * 2.2) * Math.exp(-u * 3.2) * 16;
        meniscus.setAttribute("d", `M 336 34 Q ${(302 + flex).toFixed(1)} 135, 336 236`);
      }
      if (p < 1) {
        shieldRaf = requestAnimationFrame(animatePulse);
      } else {
        meniscus.setAttribute("d", "M 336 34 Q 302 135, 336 236");
      }
    }
    shieldRaf = requestAnimationFrame(animatePulse);
  }

  document.querySelectorAll(".vp-card").forEach((btn) => {
    btn.addEventListener("click", () => triggerShieldPulse(btn.dataset.vec));
  });

  /* ------------------------------------------------------------------
   * 5. ACT 05 · LASER-ETCHED TITANIUM GUILLOCHÉ + LIQUID GLASS LOUPE
   * ------------------------------------------------------------------ */
  (function renderTitaniumGuilloche() {
    const svg = document.getElementById("ti-guilloche");
    if (!svg) return;
    for (let ring = 0; ring < 6; ring++) {
      let d = "";
      const R = 110 + ring * 24;
      const amp = 14 + ring * 4;
      const freq = 6 + ring * 2;
      for (let s = 0; s <= 220; s++) {
        const a = (s / 220) * Math.PI * 2;
        const x = 430 + (R + amp * Math.cos(freq * a)) * Math.cos(a);
        const y = 200 + (R * 0.78 + amp * Math.sin(freq * a)) * Math.sin(a);
        d += (s === 0 ? "M" : "L") + x.toFixed(1) + " " + y.toFixed(1);
      }
      d += "Z";
      const path = document.createElementNS(SVG_NS, "path");
      path.setAttribute("d", d);
      path.setAttribute("fill", "none");
      path.setAttribute("stroke", "#6e7785");
      path.setAttribute("stroke-width", "0.7");
      svg.appendChild(path);
    }
  })();

  const tiCard = document.getElementById("titanium-card");
  const gLoupe = document.getElementById("glass-loupe");
  const lRing = document.getElementById("loupe-ring");

  function updateLoupePos(clientX, clientY) {
    const r = tiCard.getBoundingClientRect();
    const x = `${(clientX - r.left).toFixed(1)}px`;
    const y = `${(clientY - r.top).toFixed(1)}px`;
    gLoupe.style.setProperty("--lx", x);
    gLoupe.style.setProperty("--ly", y);
    lRing.style.setProperty("--lx", x);
    lRing.style.setProperty("--ly", y);
  }

  tiCard.addEventListener("pointerenter", (e) => {
    tiCard.classList.add("loupe-active");
    updateLoupePos(e.clientX, e.clientY);
  });
  tiCard.addEventListener("pointermove", (e) => updateLoupePos(e.clientX, e.clientY));
  tiCard.addEventListener("pointerleave", () => tiCard.classList.remove("loupe-active"));
  tiCard.addEventListener("click", () => tiCard.classList.toggle("loupe-active"));

  /* ------------------------------------------------------------------
   * 6. ACT 06 · DEVELOPER CONSOLE & SPECULAR SHEEN TRACKING
   * ------------------------------------------------------------------ */
  function renderCodeTabs() {
    const wrap = document.getElementById("cw-tabs");
    wrap.replaceChildren();
    SNIPPETS.forEach((s, idx) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "cwt-btn" + (idx === activeSnippet ? " active" : "");
      b.setAttribute("role", "tab");
      b.setAttribute("aria-selected", String(idx === activeSnippet));
      b.textContent = s.label;
      b.addEventListener("click", () => {
        activeSnippet = idx;
        renderCodeTabs();
      });
      wrap.appendChild(b);
    });
    document.getElementById("cw-pre").textContent = SNIPPETS[activeSnippet].code;
  }

  let copyTimeout = 0;
  document.getElementById("cw-copy").addEventListener("click", () => {
    const code = SNIPPETS[activeSnippet].code;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(code).catch(() => {});
    }
    const btn = document.getElementById("cw-copy");
    btn.textContent = COPY[LANG].copiedBtn;
    clearTimeout(copyTimeout);
    copyTimeout = window.setTimeout(() => (btn.textContent = COPY[LANG].copyBtn), 1500);
  });

  // Specular Liquid Glass surface reflection tracking
  window.addEventListener(
    "pointermove",
    (e) => {
      if (e.pointerType === "touch") return;
      const surface = e.target.closest(".sheen-surface");
      if (surface) {
        const r = surface.getBoundingClientRect();
        surface.style.setProperty("--gx", `${(e.clientX - r.left).toFixed(1)}px`);
        surface.style.setProperty("--gy", `${(e.clientY - r.top).toFixed(1)}px`);
      }
    },
    { passive: true }
  );

  /* ------------------------------------------------------------------
   * 7. SCROLL CHOREOGRAPHY (Portal Squircle + Horizontal Gallery + Adaptive Dock)
   * ------------------------------------------------------------------ */
  const portalBridge = document.getElementById("portal-bridge");
  const portalCard = document.getElementById("portal-card");
  const layersSec = document.getElementById("layers");
  const galleryTrack = document.getElementById("gallery-track");
  const fiberLit = document.getElementById("fiber-lit");
  const reelProgress = document.getElementById("reel-progress");
  const chapters = Array.from(document.querySelectorAll(".chapter[data-chrome-mode]"));
  const navItems = Array.from(document.querySelectorAll(".dl-item[data-sec]"));

  let fiberLen = 4600;
  if (fiberLit && fiberLit.getTotalLength) {
    fiberLen = fiberLit.getTotalLength();
    fiberLit.style.strokeDasharray = String(fiberLen);
    fiberLit.style.strokeDashoffset = String(fiberLen);
  }

  function syncScroll() {
    // 1. Soft Squircle Portal Expansion (Ceramic -> Titanium)
    let portalDark = false;
    if (portalBridge && portalCard && !reducedMotion.matches) {
      const pr = portalBridge.getBoundingClientRect();
      const span = Math.max(1, pr.height - window.innerHeight);
      const p = Math.max(0, Math.min(1, -pr.top / span));
      const insetY = (1 - p) * 12;
      const insetX = (1 - p) * 14;
      const radius = (1 - p) * 44;
      portalCard.style.clipPath = `inset(${insetY.toFixed(2)}% ${insetX.toFixed(2)}% round ${radius.toFixed(1)}px)`;
      if (pr.top <= 40 && pr.bottom >= window.innerHeight * 0.4 && p > 0.55) portalDark = true;
    }

    // 2. Horizontal Liquid Glass Gallery + Self-Drawing Optical Fiber
    if (layersSec && galleryTrack && window.innerWidth > 780) {
      const lr = layersSec.getBoundingClientRect();
      const span = Math.max(1, lr.height - window.innerHeight);
      const lp = Math.max(0, Math.min(1, -lr.top / span));
      const maxShift = Math.max(0, galleryTrack.scrollWidth - galleryTrack.parentElement.clientWidth);
      galleryTrack.style.transform = `translate3d(${(-lp * maxShift).toFixed(1)}px, 0, 0)`;

      if (fiberLit) fiberLit.style.strokeDashoffset = String((fiberLen * (1 - lp)).toFixed(1));
      if (reelProgress) reelProgress.style.width = `${(lp * 100).toFixed(1)}%`;

      const idx = Math.min(4, Math.floor(lp * 4.999));
      document.querySelectorAll(".ps-btn").forEach((b, i) => b.classList.toggle("active", i === idx));
    }

    // 3. Adaptive Light / Smoked-Dark Capsule Navigation & Section Spy
    let activeChapter = chapters[0];
    const probe = window.innerHeight * 0.36;
    for (let i = 0; i < chapters.length; i++) {
      if (chapters[i].getBoundingClientRect().top <= probe) activeChapter = chapters[i];
    }
    if (activeChapter) {
      const mode = portalDark && activeChapter.id === "hero" ? "dark" : activeChapter.dataset.chromeMode || "light";
      document.documentElement.dataset.chrome = mode;
      navItems.forEach((a) => a.classList.toggle("active", a.dataset.sec === activeChapter.id));
    }
  }

  document.querySelectorAll(".ps-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.jump) || 0;
      if (window.innerWidth <= 780) {
        const cards = galleryTrack.querySelectorAll(".layer-glass");
        if (cards[idx]) cards[idx].scrollIntoView({ behavior: "smooth", inline: "start", block: "nearest" });
      } else {
        const span = Math.max(1, layersSec.offsetHeight - window.innerHeight);
        window.scrollTo({
          top: layersSec.offsetTop + (idx / 4) * span,
          behavior: reducedMotion.matches ? "auto" : "smooth",
        });
      }
    });
  });

  /* ------------------------------------------------------------------
   * 8. LANGUAGE CAPSULE & ANIMATION LOOP
   * ------------------------------------------------------------------ */
  function setLanguage(next) {
    LANG = next === "zh" ? "zh" : "en";
    document.documentElement.lang = LANG === "zh" ? "zh-CN" : "en";
    document.getElementById("lang-capsule").classList.toggle("zh", LANG === "zh");

    document.querySelectorAll(".lc-btn").forEach((b) => {
      const act = b.dataset.lang === LANG;
      b.classList.toggle("active", act);
      b.setAttribute("aria-pressed", String(act));
    });

    const dict = COPY[LANG];
    document.querySelectorAll("[data-i]").forEach((el) => {
      const k = el.dataset.i;
      if (Object.prototype.hasOwnProperty.call(dict, k)) el.textContent = dict[k];
    });

    setFocusedState(focused);
    renderBenchmarkBars();
    updateShieldCopy(activeVec);
    renderCodeTabs();

    try {
      localStorage.setItem("nc-v5-lang", LANG);
    } catch (_) {}
  }

  document.querySelectorAll(".lc-btn").forEach((b) => b.addEventListener("click", () => setLanguage(b.dataset.lang)));

  let lastFrame = performance.now();
  const bootTime = lastFrame;
  function tick(now) {
    const dt = Math.min(0.032, Math.max(0.001, (now - lastFrame) / 1000));
    lastFrame = now;
    if (!document.hidden) {
      stepSilkPhysics(dt, (now - bootTime) / 1000);
    }
    requestAnimationFrame(tick);
  }

  window.addEventListener("scroll", syncScroll, { passive: true });
  window.addEventListener("resize", syncScroll, { passive: true });

  // Bootstrap
  let saved = "en";
  try {
    saved =
      localStorage.getItem("nc-v5-lang") || ((navigator.language || "").toLowerCase().startsWith("zh") ? "zh" : "en");
  } catch (_) {}
  setLanguage(saved);
  syncScroll();
  requestAnimationFrame(tick);
})();

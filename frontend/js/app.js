/**
 * Main Application Controller — EtymoGraph Knowledge Studio
 * Wires Search, Voice STT, Pronunciation TTS, 8-Part Etymology Card,
 * 60-FPS Canvas Force Graph, 2-Mode Node Editor, Smart Delete, and Live SSE Multi-Agent Queue.
 */

import {
  api,
  getTypeMeta,
  resolveVaultAssetUrl,
  generateFallbackSvgDataUrl,
  slugifyNodeId,
} from './api.js';
import { KnowledgeGraphEngine } from './graph-engine.js';
import {
  VoiceSearchController,
  playNodePronunciation,
  speakSentence,
} from './voice-audio.js';

// ============================================================================
// Application State
// ============================================================================

const state = {
  theme: localStorage.getItem('etymograph_theme') || 'dark',
  currentNode: null,
  currentComponents: null,
  currentSubgraph: null,
  graphMode: '2', // '1' | '2' | 'full'
  searchResults: [],
  searchActiveIndex: -1,
  lastSearchedMissingTerm: '',
  editorMode: 'edit', // 'create' | 'edit'
  editorTab: 'structured', // 'structured' | 'raw'
  idManuallyEdited: false,
  pendingEditorFileDataUrl: '',
  pendingQuickMediaDataUrl: '',
  queueItems: [],
  agentActivity: [],
  stats: {
    total_nodes: 0,
    total_edges: 0,
    pending_queue: 0,
    orphans_count: 0,
  },
};

// ============================================================================
// Safe Formatting & Rich Markdown Inline Helpers
// ============================================================================

function escapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/**
 * Safely renders inline markdown (**bold**, *italic*, `code`) AND clickable [[node-id|label]] chips.
 */
function renderRichInline(rawText) {
  const escaped = escapeHtml(rawText || '');
  return escaped
    // [[node-id|label]]
    .replace(/\[\[([^\]|]+)\|([^\]]+)\]\]/g, (_, targetId, label) => {
      return `<button type="button" class="wikilink-chip" data-node-link="${targetId.trim()}">${label.trim()}</button>`;
    })
    // [[node-id]]
    .replace(/\[\[([^\]]+)\]\]/g, (_, targetId) => {
      const clean = targetId.trim();
      return `<button type="button" class="wikilink-chip" data-node-link="${clean}">${clean}</button>`;
    })
    // **bold**
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    // *italic*
    .replace(/\*([^*]+)\*/g, '<em>$1</em>')
    // `code`
    .replace(/`([^`]+)`/g, '<code>$1</code>');
}

function normalizeTerm(str) {
  return String(str || '')
    .trim()
    .toLowerCase()
    .replace(/^[-–—]+|[-–—]+$/g, '');
}

function parseCsvList(inputVal) {
  return String(inputVal || '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
}

function parseLinesList(inputVal) {
  return String(inputVal || '')
    .split(/\r?\n/)
    .map((s) => s.trim().replace(/^[-*•\d.)]+\s*/, '').trim())
    .filter(Boolean);
}

function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ''));
    reader.onerror = () => reject(new Error('Không thể đọc file ảnh đã chọn.'));
    reader.readAsDataURL(file);
  });
}

function formatShortTime(isoStr) {
  if (!isoStr) return '';
  try {
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return isoStr;
    return d.toLocaleTimeString('vi-VN', {
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    });
  } catch {
    return isoStr;
  }
}

// ============================================================================
// Toast Notifications
// ============================================================================

export function showToast(message, variant = 'info', durationMs = 3800) {
  const container = document.getElementById('toast-container');
  if (!container) return;

  const toast = document.createElement('div');
  toast.className = `toast toast-${variant}`;
  toast.textContent = message;
  container.appendChild(toast);

  window.setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transition = 'opacity 0.25s ease';
    window.setTimeout(() => toast.remove(), 260);
  }, durationMs);
}

// ============================================================================
// DOM References & Core Instances
// ============================================================================

let graphEngine = null;
let voiceController = null;
let searchDebounceTimer = null;

function applyTheme(themeName) {
  state.theme = themeName === 'light' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', state.theme);
  localStorage.setItem('etymograph_theme', state.theme);
  const iconEl = document.getElementById('theme-icon');
  if (iconEl) {
    iconEl.textContent = state.theme === 'light' ? '☀️' : '🌙';
  }
  if (graphEngine) {
    graphEngine.setTheme(state.theme);
  }
}

function updateStatsBar(statsObj = {}, elapsedMs = null) {
  state.stats = { ...state.stats, ...statsObj };
  const elNodes = document.getElementById('stat-nodes');
  const elEdges = document.getElementById('stat-edges');
  const elQueueBadge = document.getElementById('queue-count-badge');
  const elLatency = document.getElementById('stat-latency');

  if (elNodes && state.stats.total_nodes !== undefined) {
    elNodes.textContent = String(state.stats.total_nodes);
  }
  if (elEdges && state.stats.total_edges !== undefined) {
    elEdges.textContent = String(state.stats.total_edges);
  }
  if (elQueueBadge && state.stats.pending_queue !== undefined) {
    elQueueBadge.textContent = String(state.stats.pending_queue);
  }
  if (elLatency && elapsedMs !== null && elapsedMs !== undefined) {
    const msText = elapsedMs < 1 ? '< 1' : elapsedMs.toFixed(1);
    elLatency.textContent = `Search ${msText} ms`;
  }
}

// ============================================================================
// Navigation & Rendering the 8-Part Etymology Card + Force Graph
// ============================================================================

async function navigateToNode(nodeIdOrTitle, { updateHash = true, preserveGraphPositions = false } = {}) {
  if (!nodeIdOrTitle) return false;
  const depth = state.graphMode === '1' ? 1 : 2;

  try {
    const payload = await api.getNode(nodeIdOrTitle, depth);
    if (!payload || !payload.node) {
      return false;
    }

    state.currentNode = payload.node;
    state.currentComponents = payload.components || {};
    state.currentSubgraph = payload.subgraph || { nodes: [payload.node], edges: [] };

    hideMissingWordBanner();
    document.getElementById('empty-vault-state')?.classList.add('hidden');
    document.getElementById('node-detail-container')?.classList.remove('hidden');

    if (updateHash) {
      const targetHash = `#node=${encodeURIComponent(payload.node.id)}`;
      if (window.location.hash !== targetHash) {
        window.history.pushState({ nodeId: payload.node.id }, '', targetHash);
      }
    }

    renderNodeDetailCard(payload.node, state.currentComponents, state.currentSubgraph);
    renderActiveFeedbackBannerForCurrentNode();
    await refreshGraphCanvas({ preservePositions: preserveGraphPositions });
    return true;
  } catch (err) {
    if (err && err.status === 404) {
      showMissingWordBanner(nodeIdOrTitle);
      return false;
    }
    showToast(`Lỗi tải Node: ${err.message}`, 'error');
    return false;
  }
}

async function refreshGraphCanvas({ preservePositions = false } = {}) {
  if (!graphEngine) return;

  try {
    if (state.graphMode === 'full') {
      const full = await api.getFullGraph();
      if (full && full.stats) {
        updateStatsBar(full.stats);
      }
      graphEngine.setData({
        nodes: full.nodes || [],
        edges: full.edges || [],
        activeNodeId: state.currentNode ? state.currentNode.id : null,
        graphMode: state.graphMode,
        preservePositions,
      });
      syncGraphFilterToolbarUI();
      return;
    }

    if (!state.currentNode) {
      const full = await api.getFullGraph();
      graphEngine.setData({
        nodes: full.nodes || [],
        edges: full.edges || [],
        activeNodeId: null,
        graphMode: state.graphMode,
        preservePositions,
      });
      syncGraphFilterToolbarUI();
      return;
    }

    const desiredDepth = state.graphMode === '1' ? 1 : 2;
    const payload = await api.getNode(state.currentNode.id, desiredDepth);
    state.currentSubgraph = payload.subgraph || { nodes: [payload.node], edges: [] };

    graphEngine.setData({
      nodes: state.currentSubgraph.nodes || [payload.node],
      edges: state.currentSubgraph.edges || [],
      activeNodeId: payload.node.id,
      graphMode: state.graphMode,
      preservePositions,
    });
    syncGraphFilterToolbarUI();
  } catch (err) {
    showToast(`Không thể tải dữ liệu đồ thị: ${err.message}`, 'warning');
  }
}

function attachSafeImage(imgEl, node) {
  const fallbackUrl = generateFallbackSvgDataUrl(node);
  const primaryUrl = node.image ? resolveVaultAssetUrl(node.image, node.updated_at || '') : '';
  imgEl.onerror = () => {
    imgEl.onerror = null;
    imgEl.src = fallbackUrl;
  };
  imgEl.src = primaryUrl || fallbackUrl;
}

function renderNodeDetailCard(node, components = {}, subgraph = {}) {
  const meta = getTypeMeta(node.type);

  // 1. HERO BANNER
  const badgeEl = document.getElementById('hero-type-badge');
  badgeEl.textContent = meta.label;
  badgeEl.setAttribute('data-type', node.type || 'word');

  const posContainer = document.getElementById('hero-pos-list');
  posContainer.innerHTML = '';
  for (const posItem of node.pos || []) {
    const span = document.createElement('span');
    span.className = 'pos-pill';
    span.textContent = posItem;
    posContainer.appendChild(span);
  }
  if (Array.isArray(node.variants) && node.variants.length > 0) {
    const varSpan = document.createElement('span');
    varSpan.className = 'pos-pill';
    varSpan.title = 'Các biến thể đồng hóa âm vị (Allomorphs) dùng chung Node chuẩn này';
    varSpan.textContent = `Biến thể: ${node.variants.join(', ')}`;
    posContainer.appendChild(varSpan);
  }

  const filePill = document.getElementById('hero-file-pill');
  filePill.textContent = node.file_path ? `vault/${node.file_path}` : `${node.id}.md`;

  document.getElementById('hero-title').textContent = node.title || node.id;
  document.getElementById('hero-core-meaning').textContent = node.core_meaning || '';

  const originRow = document.getElementById('hero-origin-row');
  const originVal = document.getElementById('hero-origin');
  if (node.origin) {
    originRow.classList.remove('hidden');
    originVal.textContent = node.origin;
  } else {
    originRow.classList.add('hidden');
  }

  document.getElementById('hero-ipa-uk').textContent = node.ipa_uk || '/—/';
  document.getElementById('hero-ipa-us').textContent = node.ipa_us || '/—/';

  // 2. VISUAL MEMORY ANCHOR CARD
  const visualImg = document.getElementById('node-visual-img');
  visualImg.alt = `Minh họa cho ${node.title}`;
  attachSafeImage(visualImg, node);

  const captionEl = document.getElementById('node-visual-caption');
  captionEl.textContent =
    node.image_caption ||
    `Neo thị giác cho "${node.title}" (${node.core_meaning || meta.viLabel}). Bạn có thể bấm "🖼️ Đổi ảnh" để chọn hình minh họa gợi nhớ sâu nhất.`;

  const tagsRow = document.getElementById('node-tags-row');
  tagsRow.innerHTML = '';
  for (const tag of node.tags || []) {
    const chip = document.createElement('span');
    chip.className = 'tag-chip';
    chip.textContent = `#${tag}`;
    tagsRow.appendChild(chip);
  }

  // 3. MORPHEME / PHRASE COMPONENT VISUAL STRIP
  renderComponentsStrip(node, components, subgraph);

  // 4. 3-STEP SEMANTIC COMBINATION LOGIC
  const semanticSection = document.getElementById('semantic-section');
  const formulaBar = document.getElementById('semantic-formula-bar');
  const stepsList = document.getElementById('semantic-steps-list');

  const hasFormula = Boolean(node.formula && String(node.formula).trim());
  const steps = Array.isArray(node.semantic_steps) ? node.semantic_steps.filter(Boolean) : [];

  if (!hasFormula && !steps.length) {
    semanticSection.classList.add('hidden');
  } else {
    semanticSection.classList.remove('hidden');
    if (hasFormula) {
      formulaBar.classList.remove('hidden');
      formulaBar.innerHTML = renderRichInline(node.formula);
    } else {
      formulaBar.classList.add('hidden');
    }

    stepsList.innerHTML = '';
    steps.forEach((stepText, idx) => {
      const li = document.createElement('li');
      li.className = 'semantic-step-item';
      li.innerHTML = `
        <span class="step-badge-num">${idx + 1}</span>
        <div class="step-text">${renderRichInline(stepText)}</div>
      `;
      stepsList.appendChild(li);
    });
  }

  // 5. VIETNAMESE MEANINGS
  const meaningsSection = document.getElementById('meanings-section');
  const meaningsList = document.getElementById('meanings-vi-list');
  const meanings = Array.isArray(node.meanings_vi) && node.meanings_vi.length
    ? node.meanings_vi
    : node.core_meaning
    ? [node.core_meaning]
    : [];

  if (!meanings.length) {
    meaningsSection.classList.add('hidden');
  } else {
    meaningsSection.classList.remove('hidden');
    meaningsList.innerHTML = '';
    for (const m of meanings) {
      const li = document.createElement('li');
      li.innerHTML = renderRichInline(m);
      meaningsList.appendChild(li);
    }
  }

  // 6. EXAMPLE SENTENCES + TTS PLAYBACK
  const examplesSection = document.getElementById('examples-section');
  const examplesList = document.getElementById('examples-list');
  const examples = Array.isArray(node.examples) ? node.examples.filter(Boolean) : [];

  if (!examples.length) {
    examplesSection.classList.add('hidden');
  } else {
    examplesSection.classList.remove('hidden');
    examplesList.innerHTML = '';
    examples.forEach((exSentence) => {
      const card = document.createElement('div');
      card.className = 'example-card';

      const textDiv = document.createElement('div');
      textDiv.className = 'example-text';
      textDiv.innerHTML = renderRichInline(exSentence);

      const ttsBtn = document.createElement('button');
      ttsBtn.type = 'button';
      ttsBtn.className = 'btn-audio';
      ttsBtn.textContent = '🔊 Nghe câu';
      ttsBtn.addEventListener('click', () => {
        ttsBtn.classList.add('playing');
        speakSentence(exSentence, 'en-US', {
          nodeId: node.id,
          onEnd: () => ttsBtn.classList.remove('playing'),
          onError: (msg) => {
            ttsBtn.classList.remove('playing');
            showToast(msg, 'warning');
          },
        });
      });

      card.appendChild(textDiv);
      card.appendChild(ttsBtn);
      examplesList.appendChild(card);
    });
  }

  // 7. CONNECTED WORDS QUICK CHIPS
  renderConnectedChips(node, subgraph);
}

function renderComponentsStrip(node, components, subgraph) {
  const section = document.getElementById('components-section');
  const strip = document.getElementById('components-strip');
  const hint = document.getElementById('components-count-hint');

  const subLookup = new Map((subgraph.nodes || []).map((n) => [n.id, n]));

  const collectBucket = (bucketKey, idList, fallbackType) => {
    const expanded = Array.isArray(components[bucketKey]) ? components[bucketKey] : [];
    const expandedMap = new Map(expanded.map((item) => [item.id, item]));
    const result = [...expanded];

    for (const rawId of idList || []) {
      if (!expandedMap.has(rawId)) {
        const fromSub = subLookup.get(rawId);
        result.push(
          fromSub || {
            id: rawId,
            type: fallbackType,
            title: rawId.replace(/^[a-z_]+-/, ''),
            core_meaning: 'Click để xem hoặc tạo Node thành phần này',
          }
        );
      }
    }
    return result;
  };

  const orderedComponents = [
    ...collectBucket('prefixes', node.prefixes, 'prefix'),
    ...collectBucket('roots', node.roots, 'root'),
    ...collectBucket('suffixes', node.suffixes, 'suffix'),
    ...collectBucket('core_words', node.core_words, 'word'),
    ...collectBucket('particles', node.particles, 'particle'),
  ];

  if (!orderedComponents.length) {
    section.classList.add('hidden');
    return;
  }

  section.classList.remove('hidden');
  hint.textContent = `${orderedComponents.length} thành phần cấu tạo`;
  strip.innerHTML = '';

  // Detect surface allomorph aliases used in `node.formula` (e.g. `[[prefix-in|im-]]` -> `im-`)
  const formulaAliasMap = new Map();
  const wlRegex = /\[\[([^\]|#]+)(?:#[^\]|]*)?\|([^\]]+)\]\]/g;
  let wlMatch;
  while ((wlMatch = wlRegex.exec(String(node.formula || ''))) !== null) {
    const targetKey = wlMatch[1].trim();
    const aliasLabel = wlMatch[2].trim();
    if (targetKey && aliasLabel) {
      formulaAliasMap.set(targetKey, aliasLabel);
    }
  }

  for (const comp of orderedComponents) {
    const cMeta = getTypeMeta(comp.type);
    const card = document.createElement('div');
    card.className = 'component-card';
    card.style.setProperty('--comp-color', cMeta.color);
    card.title = `Click để mở Node "${comp.title || comp.id}"`;

    const head = document.createElement('div');
    head.className = 'component-card-head';

    const img = document.createElement('img');
    img.className = 'component-thumb';
    img.alt = comp.title || comp.id;
    attachSafeImage(img, comp);

    const canonicalTitle = comp.title || comp.id;
    const usedAlias = formulaAliasMap.get(comp.id);
    const displayTitle =
      usedAlias && normalizeTerm(usedAlias) !== normalizeTerm(canonicalTitle)
        ? `${usedAlias} → ${canonicalTitle}`
        : canonicalTitle;
    const variantsHint =
      Array.isArray(comp.variants) && comp.variants.length
        ? `Biến thể: ${comp.variants.join(', ')}`
        : '';

    const titleWrap = document.createElement('div');
    titleWrap.className = 'component-title-wrap';
    titleWrap.innerHTML = `
      <span class="type-badge" data-type="${escapeHtml(comp.type)}">${escapeHtml(cMeta.label)}</span>
      <div class="component-title">${escapeHtml(displayTitle)}</div>
      ${variantsHint ? `<div class="component-origin">${escapeHtml(variantsHint)}</div>` : ''}
      ${comp.origin ? `<div class="component-origin">${escapeHtml(comp.origin)}</div>` : ''}
    `;

    head.appendChild(img);
    head.appendChild(titleWrap);
    card.appendChild(head);

    if (comp.core_meaning) {
      const meaningDiv = document.createElement('div');
      meaningDiv.className = 'component-meaning';
      meaningDiv.textContent = comp.core_meaning;
      card.appendChild(meaningDiv);
    }

    if (comp.image_caption) {
      const capDiv = document.createElement('div');
      capDiv.className = 'component-caption';
      capDiv.textContent = comp.image_caption;
      card.appendChild(capDiv);
    }

    card.addEventListener('click', () => {
      navigateToNode(comp.id);
    });

    strip.appendChild(card);
  }
}

function renderConnectedChips(node, subgraph) {
  const section = document.getElementById('connected-section');
  const container = document.getElementById('connected-chips-container');

  const subNodes = subgraph.nodes || [];
  const subEdges = subgraph.edges || [];
  const nodeById = new Map(subNodes.map((n) => [n.id, n]));

  const directComponentIds = new Set([
    ...(node.prefixes || []),
    ...(node.roots || []),
    ...(node.suffixes || []),
    ...(node.particles || []),
    ...(node.core_words || []),
  ]);

  const rootSet = new Set(node.roots || (node.type === 'root' ? [node.id] : []));
  const prefixSet = new Set(node.prefixes || (node.type === 'prefix' ? [node.id] : []));
  const suffixSet = new Set(node.suffixes || (node.type === 'suffix' ? [node.id] : []));
  const particleOrWordSet = new Set([
    ...(node.particles || []),
    ...(node.core_words || []),
    ...(node.type === 'particle' || node.type === 'word' ? [node.id] : []),
  ]);

  // Build adjacency map from subgraph edges: source -> Set(targets)
  const outgoingByNode = new Map();
  for (const e of subEdges) {
    if (!outgoingByNode.has(e.source)) outgoingByNode.set(e.source, new Set());
    outgoingByNode.get(e.source).add(e.target);
  }

  const sameRoot = [];
  const samePrefix = [];
  const sameSuffix = [];
  const relatedPhrasesAndWords = [];
  const seenIds = new Set([node.id, ...directComponentIds]);

  const touchesAny = (candidate, targetSet, fieldName) => {
    if (!targetSet.size) return false;
    const arr = candidate[fieldName] || [];
    for (const id of arr) {
      if (targetSet.has(id)) return true;
    }
    const out = outgoingByNode.get(candidate.id);
    if (out) {
      for (const id of targetSet) {
        if (out.has(id)) return true;
      }
    }
    return false;
  };

  for (const candidate of subNodes) {
    if (!candidate || seenIds.has(candidate.id)) continue;
    // Skip raw morphemes in neighbor word chips unless related
    if (['prefix', 'root', 'suffix', 'particle'].includes(candidate.type)) continue;

    seenIds.add(candidate.id);

    if (touchesAny(candidate, rootSet, 'roots')) {
      sameRoot.push(candidate);
    } else if (touchesAny(candidate, prefixSet, 'prefixes')) {
      samePrefix.push(candidate);
    } else if (touchesAny(candidate, suffixSet, 'suffixes')) {
      sameSuffix.push(candidate);
    } else if (
      ['phrasal_verb', 'collocation', 'idiom'].includes(candidate.type) ||
      touchesAny(candidate, particleOrWordSet, 'core_words') ||
      touchesAny(candidate, particleOrWordSet, 'particles')
    ) {
      relatedPhrasesAndWords.push(candidate);
    } else {
      relatedPhrasesAndWords.push(candidate);
    }
  }

  // Ensure explicit node.related IDs are included even if outside current depth
  for (const relId of node.related || []) {
    if (seenIds.has(relId)) continue;
    seenIds.add(relId);
    relatedPhrasesAndWords.push(
      nodeById.get(relId) || {
        id: relId,
        type: 'word',
        title: relId.replace(/^[a-z_]+-/, ''),
        core_meaning: '',
      }
    );
  }

  const groups = [
    { title: '🌱 Cùng gốc từ (Root Family)', items: sameRoot },
    { title: '🧭 Cùng tiền tố (Same Prefix)', items: samePrefix },
    { title: '🧩 Cùng hậu tố (Same Suffix)', items: sameSuffix },
    { title: '🔗 Từ & Cụm từ liên quan', items: relatedPhrasesAndWords },
  ].filter((g) => g.items.length > 0);

  if (!groups.length) {
    section.classList.add('hidden');
    return;
  }

  section.classList.remove('hidden');
  container.innerHTML = '';

  for (const grp of groups) {
    const block = document.createElement('div');
    block.className = 'connected-group-block';

    const titleEl = document.createElement('div');
    titleEl.className = 'connected-group-title';
    titleEl.textContent = grp.title;
    block.appendChild(titleEl);

    const row = document.createElement('div');
    row.className = 'connected-chips-row';

    for (const item of grp.items) {
      const m = getTypeMeta(item.type);
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'neighbor-chip';
      btn.style.setProperty('--chip-color', m.color);
      btn.innerHTML = `
        <span class="neighbor-chip-dot"></span>
        <span>${escapeHtml(item.title || item.id)}</span>
        ${
          item.core_meaning
            ? `<span class="neighbor-chip-meaning">— ${escapeHtml(item.core_meaning)}</span>`
            : ''
        }
      `;
      btn.addEventListener('click', () => navigateToNode(item.id));
      row.appendChild(btn);
    }

    block.appendChild(row);
    container.appendChild(block);
  }
}

// ============================================================================
// Missing Word -> AI Pending Queue Banner & Search Autocomplete
// ============================================================================

function showMissingWordBanner(queryTerm) {
  const cleanTerm = String(queryTerm || '').trim();
  if (!cleanTerm) return;
  state.lastSearchedMissingTerm = cleanTerm;

  const banner = document.getElementById('missing-word-banner');
  banner.classList.remove('hidden');
  banner.innerHTML = `
    <h3>🤖 Chưa có "${escapeHtml(cleanTerm)}" trong Vault — Đưa vào Hàng đợi chờ AI Agent tạo?</h3>
    <p>Hệ thống Multi-Agent (Linguist + Media Curator + Graph Linker) sẽ tự động phân tách tiền tố/gốc/hậu tố, tải ảnh &amp; phát âm UK/US và liên kết vào Đồ thị Tri thức.</p>
    <form id="banner-enqueue-form" class="missing-word-form">
      <input type="text" id="banner-enqueue-note" placeholder="Ghi chú ngữ cảnh tùy chọn (VD: nghĩa chuyên ngành, ví dụ mong muốn...)" />
      <button type="submit" class="btn btn-primary">➕ Thêm "${escapeHtml(cleanTerm)}" vào Hàng đợi AI</button>
      <button type="button" id="banner-manual-create" class="btn btn-secondary">✏️ Tự tạo thủ công</button>
      <button type="button" id="banner-dismiss-btn" class="btn btn-ghost">Đóng</button>
    </form>
  `;

  document.getElementById('banner-enqueue-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const note = document.getElementById('banner-enqueue-note')?.value || '';
    await enqueueTermAndNotify(cleanTerm, note, { openDrawer: true });
    hideMissingWordBanner();
  });

  document.getElementById('banner-manual-create')?.addEventListener('click', () => {
    hideMissingWordBanner();
    openEditorModal('create', { title: cleanTerm });
  });

  document.getElementById('banner-dismiss-btn')?.addEventListener('click', hideMissingWordBanner);
}

function hideMissingWordBanner() {
  state.lastSearchedMissingTerm = '';
  const banner = document.getElementById('missing-word-banner');
  if (banner) {
    banner.classList.add('hidden');
    banner.innerHTML = '';
  }
}

async function performInstantSearch(rawQuery, { autoNavigateOnExact = false, fromVoice = false, alternatives = [] } = {}) {
  const query = String(rawQuery || '').trim();
  const dropdown = document.getElementById('search-dropdown');

  if (!query) {
    dropdown.classList.add('hidden');
    dropdown.innerHTML = '';
    state.searchResults = [];
    state.searchActiveIndex = -1;
    return;
  }

  try {
    const res = await api.searchNodes(query, '', 18);
    let results = res.results || [];
    updateStatsBar({}, res.elapsed_ms);

    // If voice recognition produced alternatives and primary had 0 results, try alternatives
    if (fromVoice && results.length === 0 && alternatives.length > 1) {
      for (let i = 1; i < alternatives.length; i += 1) {
        const altRes = await api.searchNodes(alternatives[i], '', 12);
        if (altRes.results && altRes.results.length > 0) {
          results = altRes.results;
          break;
        }
      }
    }

    state.searchResults = results;
    state.searchActiveIndex = results.length ? 0 : -1;

    const normQ = normalizeTerm(query);
    const isMorphemeQuery = query.trim().startsWith('-') || query.trim().endsWith('-');
    const exactMatch = results.find(
      (r) =>
        normalizeTerm(r.title) === normQ ||
        normalizeTerm(r.id) === normQ ||
        (isMorphemeQuery &&
          Array.isArray(r.variants) &&
          r.variants.some((v) => normalizeTerm(v) === normQ))
    );

    if (fromVoice) {
      const fbBar = document.getElementById('voice-feedback-bar');
      if (exactMatch) {
        showVoiceFeedback(`🎤 Đã nhận diện "${query}" — Mở ngay Node "${exactMatch.title}"`);
        dropdown.classList.add('hidden');
        await navigateToNode(exactMatch.id);
        return;
      }
      if (results.length > 0) {
        showVoiceFeedback(
          `🎤 Nghe được "${query}" — Khớp phát âm gần nhất: "${results[0].title}" (hoặc đưa "${query}" vào Hàng đợi AI)`
        );
      } else {
        if (fbBar) fbBar.classList.add('hidden');
        dropdown.classList.add('hidden');
        showMissingWordBanner(query);
        return;
      }
    }

    if (autoNavigateOnExact && exactMatch) {
      dropdown.classList.add('hidden');
      await navigateToNode(exactMatch.id);
      return;
    }

    renderSearchDropdown(query, results, Boolean(exactMatch));
  } catch (err) {
    showToast(`Lỗi tìm kiếm: ${err.message}`, 'error');
  }
}

function showVoiceFeedback(text) {
  const bar = document.getElementById('voice-feedback-bar');
  if (!bar) return;
  bar.textContent = text;
  bar.classList.remove('hidden');
  window.clearTimeout(bar._hideTimer);
  bar._hideTimer = window.setTimeout(() => {
    bar.classList.add('hidden');
  }, 5200);
}

function renderSearchDropdown(query, results, hasExactMatch) {
  const dropdown = document.getElementById('search-dropdown');
  dropdown.innerHTML = '';

  results.forEach((item, idx) => {
    const meta = getTypeMeta(item.type);
    const row = document.createElement('div');
    row.className = `search-result-item${idx === state.searchActiveIndex ? ' active' : ''}`;
    row.setAttribute('role', 'option');

    const thumb = document.createElement('img');
    thumb.className = 'search-thumb';
    thumb.style.borderColor = meta.color;
    thumb.alt = item.title || item.id;
    attachSafeImage(thumb, item);

    const ipaDisplay = item.ipa_uk || item.ipa_us || '';
    const variantsInline =
      Array.isArray(item.variants) && item.variants.length
        ? `(biến thể: ${item.variants.join(', ')})`
        : '';

    const mainDiv = document.createElement('div');
    mainDiv.className = 'search-item-main';
    mainDiv.innerHTML = `
      <div class="search-item-top">
        <span class="type-badge" data-type="${escapeHtml(item.type)}">${escapeHtml(meta.label)}</span>
        <span class="search-item-title">${escapeHtml(item.title || item.id)}</span>
        ${variantsInline ? `<span class="search-item-ipa">${escapeHtml(variantsInline)}</span>` : ''}
        ${ipaDisplay ? `<span class="search-item-ipa">${escapeHtml(ipaDisplay)}</span>` : ''}
      </div>
      <div class="search-item-meaning">${escapeHtml(item.core_meaning || item.origin || '')}</div>
    `;

    row.appendChild(thumb);
    row.appendChild(mainDiv);

    row.addEventListener('click', () => {
      dropdown.classList.add('hidden');
      navigateToNode(item.id);
    });

    dropdown.appendChild(row);
  });

  // Always offer the Missing Word -> AI Queue CTA when 0 results OR no exact match
  if (!hasExactMatch && query.length >= 1) {
    const cta = document.createElement('div');
    cta.className = 'dropdown-queue-cta';
    cta.innerHTML = `
      <div class="dropdown-queue-cta-title">
        🤖 Chưa có "<strong>${escapeHtml(query)}</strong>" trong Vault — Đưa vào Hàng đợi chờ AI Agent tạo?
      </div>
      <div class="dropdown-queue-row">
        <input type="text" id="dropdown-queue-note" placeholder="Ghi chú ngữ cảnh (tùy chọn)..." />
        <button type="button" id="dropdown-queue-btn" class="btn btn-primary btn-sm">➕ Thêm vào Hàng đợi AI</button>
      </div>
    `;

    cta.querySelector('#dropdown-queue-btn')?.addEventListener('click', async (e) => {
      e.stopPropagation();
      const note = cta.querySelector('#dropdown-queue-note')?.value || '';
      dropdown.classList.add('hidden');
      await enqueueTermAndNotify(query, note, { openDrawer: true });
    });

    cta.querySelector('#dropdown-queue-note')?.addEventListener('keydown', async (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        e.stopPropagation();
        const note = e.target.value || '';
        dropdown.classList.add('hidden');
        await enqueueTermAndNotify(query, note, { openDrawer: true });
      }
    });

    dropdown.appendChild(cta);
  }

  dropdown.classList.remove('hidden');
}

// ============================================================================
// Modal 1: Two-Mode Create / Update Node Editor (Structured + Raw .md)
// ============================================================================

function switchEditorTab(tabName) {
  state.editorTab = tabName === 'raw' ? 'raw' : 'structured';
  document.querySelectorAll('[data-editor-tab]').forEach((btn) => {
    btn.classList.toggle('active', btn.getAttribute('data-editor-tab') === state.editorTab);
  });
  document
    .getElementById('structured-editor-form')
    ?.classList.toggle('hidden', state.editorTab !== 'structured');
  document
    .getElementById('raw-editor-pane')
    ?.classList.toggle('hidden', state.editorTab !== 'raw');
}

function openEditorModal(mode = 'edit', prefill = {}) {
  state.editorMode = mode;
  state.pendingEditorFileDataUrl = '';
  const isCreate = mode === 'create';

  const node = isCreate
    ? {
        id: prefill.title ? slugifyNodeId(prefill.type || 'word', prefill.title) : '',
        type: prefill.type || 'word',
        title: prefill.title || '',
        core_meaning: '',
        origin: '',
        pos: [],
        ipa_uk: '',
        ipa_us: '',
        prefixes: [],
        roots: [],
        suffixes: [],
        particles: [],
        core_words: [],
        related: [],
        formula: '',
        semantic_steps: ['', '', ''],
        meanings_vi: [],
        examples: [],
        image_caption: '',
        tags: ['etymology'],
        raw_markdown: '',
      }
    : state.currentNode;

  if (!node) return;

  state.idManuallyEdited = !isCreate;

  document.getElementById('editor-modal-title').textContent = isCreate
    ? '＋ Tạo Node Tri Thức Mới'
    : `✏️ Chỉnh sửa Node: ${node.title}`;

  const rawTabBtn = document.querySelector('[data-editor-tab="raw"]');
  if (rawTabBtn) {
    rawTabBtn.classList.toggle('hidden', isCreate);
  }
  switchEditorTab('structured');

  document.getElementById('ed-title').value = node.title || '';
  document.getElementById('ed-type').value = node.type || 'word';
  document.getElementById('ed-id').value = node.id || '';
  document.getElementById('ed-id').readOnly = !isCreate;
  document.getElementById('ed-core-meaning').value = node.core_meaning || '';
  document.getElementById('ed-origin').value = node.origin || '';
  document.getElementById('ed-pos').value = (node.pos || []).join(', ');
  document.getElementById('ed-ipa-uk').value = node.ipa_uk || '';
  document.getElementById('ed-ipa-us').value = node.ipa_us || '';

  document.getElementById('ed-prefixes').value = (node.prefixes || []).join(', ');
  document.getElementById('ed-roots').value = (node.roots || []).join(', ');
  document.getElementById('ed-suffixes').value = (node.suffixes || []).join(', ');
  document.getElementById('ed-particles').value = (node.particles || []).join(', ');
  document.getElementById('ed-core-words').value = (node.core_words || []).join(', ');
  document.getElementById('ed-related').value = (node.related || []).join(', ');

  document.getElementById('ed-formula').value = node.formula || '';
  const steps = node.semantic_steps || [];
  document.getElementById('ed-step-1').value = steps[0] || '';
  document.getElementById('ed-step-2').value = steps[1] || '';
  document.getElementById('ed-step-3').value = steps[2] || '';

  document.getElementById('ed-meanings-vi').value = (node.meanings_vi || []).join('\n');
  document.getElementById('ed-examples').value = (node.examples || []).join('\n');
  document.getElementById('ed-image-caption').value = node.image_caption || '';
  document.getElementById('ed-tags').value = (node.tags || []).join(', ');

  document.getElementById('ed-image-file').value = '';
  document.getElementById('ed-image-url').value = '';
  document.getElementById('ed-open-query').value = '';

  // Tab 2: Raw Markdown
  document.getElementById('raw-file-indicator').textContent = node.file_path
    ? `vault/${node.file_path}`
    : `vault/nodes/${node.id}.md`;
  document.getElementById('raw-markdown-textarea').value = node.raw_markdown || '';

  openModalById('editor-modal');
}

async function handleSaveStructuredForm(evt) {
  evt.preventDefault();
  const btn = document.getElementById('btn-save-structured');
  btn.disabled = true;

  try {
    const title = document.getElementById('ed-title').value.trim();
    const type = document.getElementById('ed-type').value;
    const id =
      document.getElementById('ed-id').value.trim() || slugifyNodeId(type, title);

    const steps = [
      document.getElementById('ed-step-1').value.trim(),
      document.getElementById('ed-step-2').value.trim(),
      document.getElementById('ed-step-3').value.trim(),
    ].filter(Boolean);

    const payload = {
      ...(state.editorMode === 'edit' && state.currentNode ? state.currentNode : {}),
      id,
      type,
      title,
      core_meaning: document.getElementById('ed-core-meaning').value.trim(),
      origin: document.getElementById('ed-origin').value.trim(),
      pos: parseCsvList(document.getElementById('ed-pos').value),
      ipa_uk: document.getElementById('ed-ipa-uk').value.trim(),
      ipa_us: document.getElementById('ed-ipa-us').value.trim(),
      prefixes: parseCsvList(document.getElementById('ed-prefixes').value),
      roots: parseCsvList(document.getElementById('ed-roots').value),
      suffixes: parseCsvList(document.getElementById('ed-suffixes').value),
      particles: parseCsvList(document.getElementById('ed-particles').value),
      core_words: parseCsvList(document.getElementById('ed-core-words').value),
      related: parseCsvList(document.getElementById('ed-related').value),
      formula: document.getElementById('ed-formula').value.trim(),
      semantic_steps: steps,
      meanings_vi: parseLinesList(document.getElementById('ed-meanings-vi').value),
      examples: parseLinesList(document.getElementById('ed-examples').value),
      image_caption: document.getElementById('ed-image-caption').value.trim(),
      tags: parseCsvList(document.getElementById('ed-tags').value),
    };
    delete payload.raw_markdown;

    let saved = null;
    if (state.editorMode === 'create') {
      saved = await api.createNode(payload);
    } else {
      saved = await api.updateNodeStructured(state.currentNode.id, payload);
    }

    const savedId = (saved && (saved.id || (saved.node && saved.node.id))) || id;

    // Optional inline media replacement if user selected a file, URL, or open search query
    const imageUrl = document.getElementById('ed-image-url').value.trim();
    const openQuery = document.getElementById('ed-open-query').value.trim();
    if (state.pendingEditorFileDataUrl || imageUrl || openQuery) {
      await api.updateNodeMedia(savedId, {
        ...(state.pendingEditorFileDataUrl
          ? { image_data_url: state.pendingEditorFileDataUrl }
          : {}),
        ...(imageUrl ? { image_url: imageUrl } : {}),
        ...(openQuery ? { open_search_query: openQuery } : {}),
        image_caption: payload.image_caption,
      });
      if (graphEngine) graphEngine.invalidateNodeImage(savedId);
    }

    closeModalById('editor-modal');
    showToast(`Đã lưu Node "${title}" thành công!`, 'success');
    await refreshStatsOnly();
    await navigateToNode(savedId, { preserveGraphPositions: state.editorMode === 'edit' });
  } catch (err) {
    showToast(`Lỗi lưu Node: ${err.message}`, 'error');
  } finally {
    btn.disabled = false;
  }
}

async function handleSaveRawMarkdown() {
  if (!state.currentNode) return;
  const btn = document.getElementById('btn-save-raw');
  const rawMd = document.getElementById('raw-markdown-textarea').value;
  if (!rawMd.trim()) {
    showToast('Nội dung Markdown không được để trống.', 'warning');
    return;
  }

  btn.disabled = true;
  try {
    const updated = await api.updateNodeRaw(state.currentNode.id, rawMd);
    const targetId = (updated && (updated.id || (updated.node && updated.node.id))) || state.currentNode.id;
    closeModalById('editor-modal');
    showToast('Đã ghi trực tiếp file .md và đồng bộ lại Đồ thị!', 'success');
    await refreshStatsOnly();
    await navigateToNode(targetId, { preserveGraphPositions: true });
  } catch (err) {
    showToast(`Lỗi lưu file .md: ${err.message}`, 'error');
  } finally {
    btn.disabled = false;
  }
}

// ============================================================================
// Modal 2: Quick Image / Open-Media Replacer (🖼️ Đổi ảnh — Lưới chọn 8 ảnh)
// ============================================================================

function buildDefaultMediaQuery(node) {
  if (!node) return '';
  const boundTypes = new Set(['prefix', 'root', 'suffix', 'particle']);
  const rawTitle = String(node.title || '').trim();
  const isBound = boundTypes.has(node.type) || rawTitle.startsWith('-') || rawTitle.endsWith('-');
  if (isBound) {
    // Never default to bound morpheme spelling like '-ceive' -> 'ceive'
    return '';
  }
  return rawTitle;
}

async function refreshMediaProviderPills() {
  try {
    const status = await api.getMediaProviders();
    const pexPill = document.getElementById('pill-pexels');
    const pixPill = document.getElementById('pill-pixabay');
    if (pexPill) {
      pexPill.classList.toggle('active', Boolean(status.pexels_configured));
      pexPill.textContent = status.pexels_configured ? 'Pexels HD ✓' : 'Pexels HD';
    }
    if (pixPill) {
      pixPill.classList.toggle('active', Boolean(status.pixabay_configured));
      pixPill.textContent = status.pixabay_configured ? 'Pixabay HD ✓' : 'Pixabay HD';
    }
  } catch {
    // Ignore transient check failure
  }
}

async function handleSaveProviderKeys() {
  const pexInput = document.getElementById('qm-pexels-key');
  const pixInput = document.getElementById('qm-pixabay-key');
  const payload = {};
  if (pexInput && pexInput.value.trim()) payload.pexels_api_key = pexInput.value.trim();
  if (pixInput && pixInput.value.trim()) payload.pixabay_api_key = pixInput.value.trim();

  if (!Object.keys(payload).length) {
    showToast('Vui lòng dán ít nhất 1 API Key (Pexels hoặc Pixabay) trước khi lưu.', 'warning');
    return;
  }

  const btn = document.getElementById('btn-save-provider-keys');
  if (btn) btn.disabled = true;
  try {
    await api.saveMediaProviders(payload);
    if (pexInput) pexInput.value = '';
    if (pixInput) pixInput.value = '';
    document.getElementById('qm-api-keys-details')?.removeAttribute('open');
    await refreshMediaProviderPills();
    showToast('Đã lưu API Key Stock HD vào .cache cục bộ! Hãy bấm "Tìm 8 ảnh gợi ý" để trải nghiệm.', 'success');
  } catch (err) {
    showToast(`Không thể lưu API Key: ${err.message}`, 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function handleQueueAiImageRedraw() {
  if (!state.currentNode) return;
  const node = state.currentNode;
  const searchHint = (document.getElementById('qm-search-query')?.value || '').trim();
  const captionHint = (document.getElementById('qm-caption')?.value || '').trim();
  const hintParts = [];
  if (searchHint && searchHint.toLowerCase() !== node.title.toLowerCase()) {
    hintParts.push(`Ý tưởng thị giác: ${searchHint}`);
  }
  if (captionHint) {
    hintParts.push(`Mô tả mong muốn: ${captionHint}`);
  }
  const note = hintParts.join(' | ') || `Vẽ mới tranh ẩn dụ trực quan cho ${node.type} "${node.title}"`;

  const btn = document.getElementById('btn-queue-ai-redraw');
  if (btn) btn.disabled = true;
  try {
    await api.enqueueWord(node.title, note, {
      taskType: 'redraw_image',
      nodeId: node.id,
    });
    closeModalById('media-modal');
    showToast(`Đã đưa "${node.title}" vào hàng đợi chờ AI Agent vẽ lại hình minh họa!`, 'success');
    await refreshQueueAndActivity();
    toggleQueueDrawer(true);
  } catch (err) {
    showToast(`Không thể đưa vào hàng đợi AI vẽ lại: ${err.message}`, 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function openQuickMediaModal() {
  if (!state.currentNode) return;
  state.pendingQuickMediaDataUrl = '';
  state.mediaCandidates = [];
  state.selectedCandidateUrl = '';

  const preview = document.getElementById('quick-media-preview');
  attachSafeImage(preview, state.currentNode);

  document.getElementById('qm-file').value = '';
  document.getElementById('qm-url').value = '';
  const defaultQ = buildDefaultMediaQuery(state.currentNode);
  document.getElementById('qm-search-query').value = defaultQ;
  document.getElementById('qm-caption').value = state.currentNode.image_caption || '';

  refreshMediaProviderPills();

  const metaEl = document.getElementById('qm-selected-meta');
  if (metaEl) {
    metaEl.textContent =
      'Đang hiển thị ảnh hiện tại trong Vault. Nhập 2–3 từ khóa tiếng Anh bên dưới và bấm "Tìm 8 ảnh gợi ý" để chọn trực quan!';
  }

  const statusEl = document.getElementById('qm-search-status');
  if (statusEl) {
    statusEl.textContent =
      defaultQ
        ? `Gợi ý: Bạn có thể đổi "${defaultQ}" sang 2–3 từ khóa vật thể cụ thể (VD: golden wheat harvest) để ảnh trực quan hơn.`
        : 'Đây là Node hình vị (Prefix/Root/Suffix) — hãy nhập 2–3 từ tiếng Anh mô tả hình ảnh ẩn dụ cụ thể (VD: hands catching light, stone steps).';
  }

  const gridEl = document.getElementById('qm-candidates-grid');
  if (gridEl) {
    gridEl.innerHTML = '';
    gridEl.classList.add('hidden');
  }

  openModalById('media-modal');
}

async function runQuickMediaCandidateSearch() {
  if (!state.currentNode) return;
  const queryInput = document.getElementById('qm-search-query');
  const statusEl = document.getElementById('qm-search-status');
  const gridEl = document.getElementById('qm-candidates-grid');
  const btn = document.getElementById('btn-search-media-grid');

  const rawQuery = (queryInput?.value || '').trim();
  if (!rawQuery) {
    showToast('Vui lòng nhập 2–3 từ khóa hình ảnh tiếng Anh cụ thể trước khi tìm.', 'warning');
    queryInput?.focus();
    return;
  }

  if (btn) btn.disabled = true;
  if (statusEl) statusEl.textContent = `⏳ Đang tìm & chấm điểm metadata cho "${rawQuery}" trên Openverse & Wikimedia...`;
  if (gridEl) {
    gridEl.innerHTML = '';
    gridEl.classList.add('hidden');
  }

  try {
    const res = await api.searchOpenMedia(
      rawQuery,
      state.currentNode.type || 'word',
      state.currentNode.title || '',
      8
    );
    const candidates = res.candidates || [];
    state.mediaCandidates = candidates;

    if (!candidates.length) {
      if (statusEl) {
        statusEl.textContent =
          '⚠️ Không tìm thấy ảnh nguồn mở đạt chuẩn (hệ thống đã tự lọc bỏ cờ/biểu đồ lạc đề). Hãy thử 2 từ khóa vật thể đơn giản hơn!';
      }
      return;
    }

    const triedText = (res.queries_tried || []).join(' → ');
    if (statusEl) {
      statusEl.textContent = `✅ Tìm thấy ${candidates.length} ảnh phù hợp (Từ khóa tối ưu: ${triedText}). Click vào ảnh bất kỳ để chọn:`;
    }

    renderMediaCandidatesGrid(candidates);
  } catch (err) {
    if (statusEl) statusEl.textContent = `❌ Lỗi tìm kiếm ảnh: ${err.message}`;
    showToast(`Lỗi tìm lưới ảnh: ${err.message}`, 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function renderMediaCandidatesGrid(candidates) {
  const gridEl = document.getElementById('qm-candidates-grid');
  if (!gridEl) return;

  gridEl.innerHTML = '';
  gridEl.classList.remove('hidden');

  candidates.forEach((cand, idx) => {
    const card = document.createElement('button');
    card.type = 'button';
    card.className = 'media-candidate-card';
    card.setAttribute('role', 'option');
    card.title = `${cand.title || ''} (${cand.source} • ${cand.license || ''} • Điểm khớp: ${cand.score})`;

    const previewSrc = cand.thumb_url || cand.url;
    const dims = cand.width && cand.height ? ` • ${cand.width}×${cand.height}` : '';

    card.innerHTML = `
      <div class="media-cand-thumb-wrap">
        <img src="${escapeHtml(previewSrc)}" alt="${escapeHtml(cand.title || `Ảnh ${idx + 1}`)}" loading="lazy" />
        <span class="media-cand-source">${escapeHtml(cand.source || 'open')}</span>
        <span class="media-cand-check">✓ Đã chọn</span>
      </div>
      <div class="media-cand-caption">${escapeHtml(cand.title || cand.matched_query || `Ảnh gợi ý #${idx + 1}`)}${escapeHtml(dims)}</div>
    `;

    card.addEventListener('click', () => {
      gridEl.querySelectorAll('.media-candidate-card').forEach((el) => el.classList.remove('selected'));
      card.classList.add('selected');

      state.selectedCandidateUrl = cand.url;
      state.pendingQuickMediaDataUrl = '';
      const fileEl = document.getElementById('qm-file');
      if (fileEl) fileEl.value = '';

      const urlInput = document.getElementById('qm-url');
      if (urlInput) urlInput.value = cand.url;

      const heroPreview = document.getElementById('quick-media-preview');
      if (heroPreview) {
        heroPreview.onerror = () => {
          if (cand.thumb_url && heroPreview.src !== cand.thumb_url) {
            heroPreview.src = cand.thumb_url;
          }
        };
        heroPreview.src = previewSrc;
      }

      const metaEl = document.getElementById('qm-selected-meta');
      if (metaEl) {
        metaEl.textContent = `✓ Đã chọn: "${cand.title || 'Ảnh nguồn mở'}" (${cand.source} • ${cand.license || 'Open License'}). Bấm "Lưu Ảnh Đã Chọn" để tải về Vault!`;
      }
    });

    gridEl.appendChild(card);
  });
}

async function handleSaveQuickMedia(evt) {
  evt.preventDefault();
  if (!state.currentNode) return;

  const imageUrl = document.getElementById('qm-url').value.trim();
  const openQuery = document.getElementById('qm-search-query').value.trim();
  const caption = document.getElementById('qm-caption').value.trim();

  // Priority: 1) Uploaded local file dataUrl -> 2) Explicitly selected grid card URL / pasted URL -> 3) Auto-fetch top scored openQuery
  const mediaPayload = {
    image_caption: caption,
  };
  if (state.pendingQuickMediaDataUrl) {
    mediaPayload.image_data_url = state.pendingQuickMediaDataUrl;
  } else if (imageUrl) {
    mediaPayload.image_url = imageUrl;
  } else if (openQuery) {
    mediaPayload.open_search_query = openQuery;
  }

  const btn = document.getElementById('btn-save-quick-media');
  btn.disabled = true;
  try {
    await api.updateNodeMedia(state.currentNode.id, mediaPayload);

    if (graphEngine) {
      graphEngine.invalidateNodeImage(state.currentNode.id);
    }
    closeModalById('media-modal');
    showToast('Đã tải & lưu hình ảnh Neo Thị Giác mới vào Vault!', 'success');
    await navigateToNode(state.currentNode.id, { preserveGraphPositions: true });
  } catch (err) {
    showToast(`Không thể cập nhật ảnh: ${err.message}`, 'error');
  } finally {
    btn.disabled = false;
  }
}

// ============================================================================
// Modal 3: Smart Delete & Shared Morpheme Protection (🗑️ Xóa thông minh)
// ============================================================================

function openSmartDeleteModal() {
  if (!state.currentNode) return;
  document.getElementById('delete-target-label').textContent = state.currentNode.title;
  document.getElementById('delete-target-id').textContent = state.currentNode.id;
  document.getElementById('chk-cleanup-orphans').checked = false;

  document.getElementById('delete-confirm-step').classList.remove('hidden');
  document.getElementById('delete-report-step').classList.add('hidden');
  openModalById('delete-modal');
}

async function handleConfirmSmartDelete() {
  if (!state.currentNode) return;
  const targetId = state.currentNode.id;
  const targetTitle = state.currentNode.title;
  const cleanupOrphans = document.getElementById('chk-cleanup-orphans').checked;
  const btn = document.getElementById('btn-confirm-delete');

  btn.disabled = true;
  try {
    const report = await api.deleteNode(targetId, cleanupOrphans);
    const preserved = report.preserved_shared || [];
    const orphansFound = report.orphans_found || [];
    const orphansDeleted = report.orphans_deleted || [];

    const reportEl = document.getElementById('delete-report-content');
    reportEl.innerHTML = `
      <div class="report-group">
        <strong>✅ Đã xóa Node:</strong> <code>${escapeHtml(report.deleted || targetId)}</code> (${escapeHtml(targetTitle)})
      </div>
      <div class="report-group">
        <strong>🛡️ Hình vị &amp; Từ thành phần dùng chung được bảo vệ an toàn (${preserved.length}):</strong>
        <p class="callout-sub">
          ${
            preserved.length
              ? preserved.map((p) => `<code>${escapeHtml(p.title || p.id)}</code>`).join(', ')
              : 'Không có thành phần dùng chung nào bị ảnh hưởng.'
          }
        </p>
      </div>
      <div class="report-group">
        <strong>🧹 Kiểm toán Node hình vị mồ côi:</strong>
        <p class="callout-sub">
          Phát hiện <strong>${orphansFound.length}</strong> Node mồ côi • Đã tự động dọn dẹp: <strong>${orphansDeleted.length}</strong>
          ${orphansDeleted.length ? `(${orphansDeleted.map((id) => `<code>${escapeHtml(id)}</code>`).join(', ')})` : ''}
        </p>
      </div>
    `;

    document.getElementById('delete-confirm-step').classList.add('hidden');
    document.getElementById('delete-report-step').classList.remove('hidden');

    showToast(`Đã xóa thông minh Node "${targetTitle}".`, 'success');
    await loadNextAvailableNodeAfterDelete(targetId);
  } catch (err) {
    showToast(`Lỗi xóa Node: ${err.message}`, 'error');
  } finally {
    btn.disabled = false;
  }
}

async function loadNextAvailableNodeAfterDelete(deletedId) {
  await refreshStatsOnly();
  try {
    const full = await api.getFullGraph();
    const remaining = (full.nodes || []).filter((n) => n.id !== deletedId);
    if (!remaining.length) {
      state.currentNode = null;
      document.getElementById('node-detail-container')?.classList.add('hidden');
      document.getElementById('empty-vault-state')?.classList.remove('hidden');
      if (graphEngine) {
        graphEngine.setData({ nodes: [], edges: [], activeNodeId: null });
      }
      return;
    }
    const nextWord = remaining.find((n) => n.type === 'word') || remaining[0];
    await navigateToNode(nextWord.id);
  } catch {
    // Ignore fallback navigation error
  }
}

// ============================================================================
// Modal 4: Orphan Morpheme Auditor (🧹 Kiểm tra Node Mồ côi)
// ============================================================================

async function openOrphansModal() {
  openModalById('orphans-modal');
  await refreshOrphansList();
}

async function refreshOrphansList() {
  const container = document.getElementById('orphans-list-container');
  container.innerHTML = '<p class="section-hint">Đang kiểm tra các Node cô lập trong đồ thị...</p>';

  try {
    const res = await api.getOrphans();
    const orphans = res.orphans || [];

    if (!orphans.length) {
      container.innerHTML = `
        <div class="report-group">
          <strong>✨ Tuyệt vời! Không có Node mồ côi nào (0 Orphans).</strong>
          <p class="callout-sub">Mọi tiền tố, gốc từ, hậu tố và từ vựng trong Vault đều đang liên kết chặt chẽ trong Đồ thị Tri thức.</p>
        </div>
      `;
      return;
    }

    container.innerHTML = '';
    for (const item of orphans) {
      const meta = getTypeMeta(item.type);
      const row = document.createElement('div');
      row.className = 'orphan-item';
      row.innerHTML = `
        <div>
          <span class="type-badge" data-type="${escapeHtml(item.type)}">${escapeHtml(meta.label)}</span>
          <strong style="margin-left: 8px">${escapeHtml(item.title || item.id)}</strong>
          <span class="section-hint" style="margin-left: 8px">${escapeHtml(item.core_meaning || '')}</span>
        </div>
        <div style="display:flex; gap:6px">
          <button type="button" class="btn btn-secondary btn-xs" data-open-orphan="${escapeHtml(item.id)}">Mở Node</button>
          <button type="button" class="btn btn-danger-soft btn-xs" data-del-orphan="${escapeHtml(item.id)}">🗑️ Dọn dẹp</button>
        </div>
      `;

      row.querySelector('[data-open-orphan]')?.addEventListener('click', () => {
        closeModalById('orphans-modal');
        navigateToNode(item.id);
      });

      row.querySelector('[data-del-orphan]')?.addEventListener('click', async () => {
        try {
          await api.deleteNode(item.id, false);
          showToast(`Đã dọn Node mồ côi "${item.title || item.id}".`, 'success');
          await refreshStatsOnly();
          await refreshOrphansList();
          if (state.currentNode && state.currentNode.id === item.id) {
            await loadNextAvailableNodeAfterDelete(item.id);
          } else {
            await refreshGraphCanvas({ preservePositions: true });
          }
        } catch (err) {
          showToast(`Không thể xóa Node mồ côi: ${err.message}`, 'error');
        }
      });

      container.appendChild(row);
    }
  } catch (err) {
    container.innerHTML = `<p class="section-hint">Lỗi tải danh sách Node mồ côi: ${escapeHtml(err.message)}</p>`;
  }
}

// ============================================================================
// Slide-Over Drawer: Live AI Queue & Multi-Agent Pipeline Monitor
// ============================================================================

const STAGE_PROGRESS_MAP = {
  queued: { pct: 14, label: 'Đang chờ (Queued)' },
  analyzing_etymology: { pct: 36, label: 'Phân tích Từ nguyên' },
  fetching_open_media: { pct: 62, label: 'Tải Ảnh & Audio Mở' },
  generating_ai_image: { pct: 76, label: 'Vẽ Minh Họa AI' },
  linking_graph: { pct: 90, label: 'Liên kết Đồ thị' },
  completed: { pct: 100, label: 'Hoàn tất ✓' },
  error: { pct: 100, label: 'Lỗi xử lý' },
};

function toggleQueueDrawer(forceOpen = null) {
  const drawer = document.getElementById('queue-drawer');
  const backdrop = document.getElementById('queue-drawer-backdrop');
  const shouldOpen = forceOpen !== null ? forceOpen : drawer.classList.contains('hidden');

  drawer.classList.toggle('hidden', !shouldOpen);
  backdrop.classList.toggle('hidden', !shouldOpen);

  if (shouldOpen) {
    refreshQueueAndActivity();
  }
}

async function enqueueTermAndNotify(rawTerms, note = '', { openDrawer = false } = {}) {
  const terms = String(rawTerms || '')
    .split(/[\r\n,]+/)
    .map((t) => t.trim())
    .filter(Boolean);

  if (!terms.length) return;

  try {
    for (const term of terms) {
      await api.enqueueWord(term, note);
    }
    showToast(
      terms.length === 1
        ? `Đã thêm "${terms[0]}" vào Hàng đợi AI!`
        : `Đã thêm ${terms.length} từ/cụm từ vào Hàng đợi AI!`,
      'success'
    );
    await refreshQueueAndActivity();
    if (openDrawer) {
      toggleQueueDrawer(true);
    }
  } catch (err) {
    showToast(`Không thể thêm vào Hàng đợi: ${err.message}`, 'error');
  }
}

const FEEDBACK_CATEGORY_LABELS = {
  general: 'Tổng quát',
  semantics: 'Ngữ nghĩa / Ví dụ',
  pronunciation: 'Phát âm / IPA',
  links: 'Liên kết Graph',
  visual: 'Hình ảnh / Mô tả',
};

function renderActiveFeedbackBannerForCurrentNode() {
  const banner = document.getElementById('ai-feedback-active-banner');
  if (!banner) return;
  if (!state.currentNode) {
    banner.classList.add('hidden');
    banner.innerHTML = '';
    return;
  }

  const curId = state.currentNode.id;
  const curTitleLow = String(state.currentNode.title || '').trim().toLowerCase();
  const activeFix = (state.queueItems || []).find(
    (item) =>
      item.task_type === 'fix_node' &&
      item.status !== 'completed' &&
      (item.node_id === curId || String(item.term || '').trim().toLowerCase() === curTitleLow)
  );

  if (!activeFix) {
    banner.classList.add('hidden');
    banner.innerHTML = '';
    return;
  }

  const catLabel = FEEDBACK_CATEGORY_LABELS[activeFix.feedback_category] || 'Tổng quát';
  banner.classList.remove('hidden');
  banner.innerHTML = `
    <span>⏳ <strong>Đã đưa vào Hàng đợi AI sửa (${escapeHtml(catLabel)}):</strong> ${escapeHtml(activeFix.note || '')}</span>
    <button type="button" class="btn btn-ghost btn-xs" id="btn-view-feedback-in-queue">Xem Hàng đợi</button>
  `;
  banner.querySelector('#btn-view-feedback-in-queue')?.addEventListener('click', () => {
    toggleQueueDrawer(true);
  });
}

async function handleSubmitAiFeedback(evt) {
  evt.preventDefault();
  if (!state.currentNode) return;

  const inputEl = document.getElementById('ai-feedback-input');
  const catEl = document.getElementById('ai-feedback-category');
  const btn = document.getElementById('btn-submit-ai-feedback');

  const feedbackText = (inputEl?.value || '').trim();
  if (!feedbackText) {
    showToast('Vui lòng nhập nội dung lỗi hoặc góp ý cần AI Agent sửa.', 'warning');
    inputEl?.focus();
    return;
  }

  const category = (catEl?.value || 'general').trim();
  const catLabel = FEEDBACK_CATEGORY_LABELS[category] || 'Tổng quát';
  const formattedNote = `[${catLabel}] ${feedbackText}`;

  if (btn) btn.disabled = true;
  try {
    await api.enqueueWord(state.currentNode.title, formattedNote, {
      taskType: 'fix_node',
      nodeId: state.currentNode.id,
      feedbackCategory: category,
    });
    if (inputEl) inputEl.value = '';
    await refreshQueueAndActivity();
    renderActiveFeedbackBannerForCurrentNode();
    showToast(`Đã đưa phản hồi sửa lỗi cho "${state.currentNode.title}" vào Hàng đợi AI!`, 'success');
  } catch (err) {
    showToast(`Không thể gửi phản hồi: ${err.message}`, 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function refreshQueueAndActivity() {
  try {
    const res = await api.getQueue();
    state.queueItems = res.items || [];
    state.agentActivity = res.activity || [];

    const activeCount = state.queueItems.filter(
      (item) => item.status !== 'completed'
    ).length;
    updateStatsBar({ pending_queue: activeCount });

    renderQueueItems(state.queueItems);
    renderAgentActivity(state.agentActivity);
    renderActiveFeedbackBannerForCurrentNode();
  } catch {
    // Quiet fail on background refresh
  }
}

function renderQueueItems(items) {
  const listEl = document.getElementById('queue-items-list');
  const totalEl = document.getElementById('drawer-queue-total');
  if (totalEl) totalEl.textContent = String(items.length);
  if (!listEl) return;

  if (!items.length) {
    listEl.innerHTML =
      '<p class="section-hint">Hàng đợi hiện đang trống. Hãy thêm từ mới ở khung phía trên hoặc tìm một từ chưa có trong Vault!</p>';
    return;
  }

  listEl.innerHTML = '';
  for (const item of items) {
    const st = STAGE_PROGRESS_MAP[item.status] || STAGE_PROGRESS_MAP.queued;
    const isCompleted = item.status === 'completed';
    const isError = item.status === 'error';
    const targetNodeId = item.node_id || item.term;

    const isRedrawTask = item.task_type === 'redraw_image';
    const isFixTask = item.task_type === 'fix_node';
    const card = document.createElement('div');
    card.className = 'queue-card';
    card.innerHTML = `
      <div class="queue-card-top">
        <span class="queue-term">${escapeHtml(item.term)}</span>
        <div class="queue-badges">
          ${isRedrawTask ? '<span class="task-redraw-badge">🎨 Vẽ lại ảnh AI</span>' : ''}
          ${isFixTask ? '<span class="task-fix-badge">🛠️ Sửa theo Phản hồi</span>' : ''}
          <span class="agent-badge">🤖 ${escapeHtml(item.agent_name || 'Pending')}</span>
          <span class="stage-badge" data-status="${escapeHtml(item.status)}">${escapeHtml(st.label)}</span>
        </div>
      </div>
      <div class="pipeline-bar-track">
        <div class="pipeline-bar-fill${isError ? ' is-error' : ''}" style="width: ${st.pct}%"></div>
      </div>
      <div class="queue-stage-msg">${escapeHtml(item.stage_message || 'Đang chờ AI Agent xử lý...')}</div>
      ${item.note ? `<div class="section-hint">Ghi chú: ${escapeHtml(item.note)}</div>` : ''}
      <div class="queue-card-footer">
        <span>${escapeHtml(formatShortTime(item.updated_at || item.created_at))}</span>
        <div style="display:flex; gap:6px">
          ${
            isCompleted
              ? `<button type="button" class="btn btn-primary btn-xs" data-jump-node="${escapeHtml(targetNodeId)}">🚀 Mở Node vừa tạo</button>`
              : ''
          }
          <button type="button" class="btn btn-ghost btn-xs" data-remove-q="${escapeHtml(item.id)}" title="Xóa khỏi danh sách">✕</button>
        </div>
      </div>
    `;

    card.querySelector('[data-jump-node]')?.addEventListener('click', () => {
      toggleQueueDrawer(false);
      navigateToNode(targetNodeId);
    });

    card.querySelector('[data-remove-q]')?.addEventListener('click', async () => {
      try {
        await api.removeQueueItem(item.id);
        await refreshQueueAndActivity();
      } catch (err) {
        showToast(`Lỗi xóa mục hàng đợi: ${err.message}`, 'error');
      }
    });

    listEl.appendChild(card);
  }
}

function renderAgentActivity(activityList) {
  const stream = document.getElementById('agent-activity-stream');
  if (!stream) return;

  if (!activityList.length) {
    stream.innerHTML =
      '<p class="section-hint">Chưa có nhật ký hoạt động Subagent nào trong phiên này.</p>';
    return;
  }

  stream.innerHTML = '';
  for (const act of activityList) {
    const div = document.createElement('div');
    div.className = 'activity-item';
    div.innerHTML = `
      <div class="activity-meta">
        <span class="activity-agent">${escapeHtml(act.agent_name || 'AI Agent')} • <strong>${escapeHtml(act.term || '')}</strong></span>
        <span>${escapeHtml(formatShortTime(act.timestamp))}</span>
      </div>
      <div>${escapeHtml(act.message || act.status || '')}</div>
    `;
    stream.appendChild(div);
  }
}

// ============================================================================
// Generic Modal Open/Close & Resizable Split Workspace
// ============================================================================

function openModalById(id) {
  document.getElementById(id)?.classList.remove('hidden');
}

function closeModalById(id) {
  document.getElementById(id)?.classList.add('hidden');
}

function setupPaneResizer() {
  const resizer = document.getElementById('pane-resizer');
  const workspace = document.getElementById('studio-workspace');
  if (!resizer || !workspace) return;

  let dragging = false;

  resizer.addEventListener('pointerdown', (e) => {
    dragging = true;
    resizer.classList.add('dragging');
    resizer.setPointerCapture?.(e.pointerId);
  });

  resizer.addEventListener('pointermove', (e) => {
    if (!dragging) return;
    const rect = workspace.getBoundingClientRect();
    const pct = ((e.clientX - rect.left) / Math.max(rect.width, 1)) * 100;
    const clamped = Math.min(68, Math.max(34, pct));
    document.documentElement.style.setProperty('--left-pane-width', `${clamped.toFixed(1)}%`);
    if (graphEngine) graphEngine.resize();
  });

  const stopDrag = () => {
    if (!dragging) return;
    dragging = false;
    resizer.classList.remove('dragging');
    if (graphEngine) graphEngine.resize();
  };

  resizer.addEventListener('pointerup', stopDrag);
  resizer.addEventListener('pointercancel', stopDrag);
}

async function refreshStatsOnly() {
  try {
    const health = await api.getHealth();
    if (health) {
      if (health.version) {
        const verEl = document.getElementById('app-version-badge');
        if (verEl) verEl.textContent = `v${health.version}`;
      }
      if (health.stats) {
        updateStatsBar(health.stats);
      }
    }
  } catch {
    // Ignore transient health check failure
  }
}

// ============================================================================
// Live SSE Event Handler
// ============================================================================

function setupLiveSseSync() {
  const dot = document.getElementById('sse-dot');
  const label = document.getElementById('sse-label');

  api.subscribeEvents({
    onStatusChange(status) {
      if (!dot || !label) return;
      dot.classList.remove('live', 'reconnecting');
      if (status === 'connected') {
        dot.classList.add('live');
        label.textContent = 'Live Sync';
      } else if (status === 'reconnecting' || status === 'connecting') {
        dot.classList.add('reconnecting');
        label.textContent = 'Syncing...';
      } else {
        label.textContent = 'Offline Mode';
      }
    },
    async onEvent(evt) {
      if (!evt) return;
      const evtType = String(evt.type || '');
      const payload = evt.payload || {};

      // Always keep Queue & Stats fresh on any SSE broadcast
      await refreshQueueAndActivity();
      await refreshStatsOnly();

      // If an AI Agent just finished building the exact missing word the user searched, auto-open it!
      if (
        state.lastSearchedMissingTerm &&
        payload &&
        payload.status === 'completed' &&
        normalizeTerm(payload.term) === normalizeTerm(state.lastSearchedMissingTerm)
      ) {
        const createdId = payload.node_id || payload.term;
        showToast(`🎉 AI Agent vừa tạo xong "${payload.term}" — Đang mở Node!`, 'success');
        await navigateToNode(createdId);
        return;
      }

      // Refresh active node / graph when files or nodes change
      const touchesGraph =
        evtType.includes('node') ||
        evtType.includes('sync') ||
        evtType.includes('file') ||
        evtType.includes('vault') ||
        (payload && payload.status === 'completed');

      if (touchesGraph) {
        const editorOpen = !document.getElementById('editor-modal')?.classList.contains('hidden');
        if (!editorOpen) {
          if (state.currentNode) {
            await navigateToNode(state.currentNode.id, {
              updateHash: false,
              preserveGraphPositions: true,
            });
          } else {
            await bootInitialNode();
          }
        }
      }
    },
  });
}

// ============================================================================
// Event Listeners & Bootstrapping
// ============================================================================

function bindDomEvents() {
  // Theme toggle
  document.getElementById('btn-theme-toggle')?.addEventListener('click', () => {
    applyTheme(state.theme === 'dark' ? 'light' : 'dark');
  });

  // Search Input + Clear + Keyboard Shortcuts
  const searchInput = document.getElementById('search-input');
  const clearBtn = document.getElementById('search-clear-btn');
  const dropdown = document.getElementById('search-dropdown');

  searchInput?.addEventListener('input', () => {
    const val = searchInput.value;
    clearBtn?.classList.toggle('hidden', !val);
    window.clearTimeout(searchDebounceTimer);
    searchDebounceTimer = window.setTimeout(() => {
      performInstantSearch(val);
    }, 105);
  });

  searchInput?.addEventListener('focus', () => {
    if (searchInput.value.trim()) {
      performInstantSearch(searchInput.value);
    }
  });

  searchInput?.addEventListener('keydown', async (e) => {
    const items = dropdown ? dropdown.querySelectorAll('.search-result-item') : [];
    if (e.key === 'ArrowDown' && items.length) {
      e.preventDefault();
      state.searchActiveIndex = (state.searchActiveIndex + 1) % items.length;
      items.forEach((el, idx) => el.classList.toggle('active', idx === state.searchActiveIndex));
      items[state.searchActiveIndex]?.scrollIntoView({ block: 'nearest' });
    } else if (e.key === 'ArrowUp' && items.length) {
      e.preventDefault();
      state.searchActiveIndex = (state.searchActiveIndex - 1 + items.length) % items.length;
      items.forEach((el, idx) => el.classList.toggle('active', idx === state.searchActiveIndex));
      items[state.searchActiveIndex]?.scrollIntoView({ block: 'nearest' });
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const q = searchInput.value.trim();
      if (!q) return;
      dropdown?.classList.add('hidden');

      if (state.searchResults.length > 0 && state.searchActiveIndex >= 0) {
        const chosen = state.searchResults[state.searchActiveIndex];
        await navigateToNode(chosen.id);
        // If user typed a brand-new word that wasn't an exact match, still offer the queue banner!
        const hasExact = state.searchResults.some(
          (r) => normalizeTerm(r.title) === normalizeTerm(q)
        );
        if (!hasExact) {
          showMissingWordBanner(q);
        }
      } else {
        const ok = await navigateToNode(q);
        if (!ok) showMissingWordBanner(q);
      }
    } else if (e.key === 'Escape') {
      dropdown?.classList.add('hidden');
    }
  });

  clearBtn?.addEventListener('click', () => {
    searchInput.value = '';
    clearBtn.classList.add('hidden');
    dropdown?.classList.add('hidden');
    searchInput.focus();
  });

  // Close search dropdown on outside click
  document.addEventListener('click', (e) => {
    const cluster = document.getElementById('search-cluster');
    if (cluster && !cluster.contains(e.target)) {
      dropdown?.classList.add('hidden');
    }
  });

  // Global Ctrl+K shortcut for instant lookup
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      searchInput?.focus();
      searchInput?.select();
    }
  });

  // Delegated click handler for [[wikilink]] chips inside formula/steps/meanings
  document.getElementById('detail-pane')?.addEventListener('click', (e) => {
    const chip = e.target.closest('[data-node-link]');
    if (chip) {
      const targetId = chip.getAttribute('data-node-link');
      if (targetId) navigateToNode(targetId);
    }
  });

  // Voice Search Controller
  const voiceBtn = document.getElementById('voice-search-btn');
  voiceController = new VoiceSearchController({
    lang: 'en-US',
    onListeningChange(listening) {
      voiceBtn?.classList.toggle('listening', listening);
      if (listening) {
        showVoiceFeedback('🎤 Đang lắng nghe... Hãy đọc từ hoặc cụm từ tiếng Anh!');
      }
    },
    onInterimTranscript(interim) {
      if (searchInput) {
        searchInput.value = interim;
        clearBtn?.classList.toggle('hidden', !interim);
      }
      showVoiceFeedback(`🎤 Đang nghe: "${interim}"...`);
    },
    onFinalTranscript(finalText, alternatives) {
      if (searchInput) {
        searchInput.value = finalText;
        clearBtn?.classList.toggle('hidden', !finalText);
      }
      performInstantSearch(finalText, {
        autoNavigateOnExact: true,
        fromVoice: true,
        alternatives,
      });
    },
    onError(msg) {
      showToast(msg, 'warning');
    },
  });

  voiceBtn?.addEventListener('click', () => {
    voiceController.toggle();
  });

  // Pronunciation UK / US Buttons
  const ukBtn = document.getElementById('btn-audio-uk');
  const usBtn = document.getElementById('btn-audio-us');

  ukBtn?.addEventListener('click', () => {
    if (!state.currentNode) return;
    ukBtn.classList.add('playing');
    playNodePronunciation(state.currentNode, 'uk', {
      onEnd: () => ukBtn.classList.remove('playing'),
      onError: (msg) => {
        ukBtn.classList.remove('playing');
        showToast(msg, 'warning');
      },
    });
  });

  usBtn?.addEventListener('click', () => {
    if (!state.currentNode) return;
    usBtn.classList.add('playing');
    playNodePronunciation(state.currentNode, 'us', {
      onEnd: () => usBtn.classList.remove('playing'),
      onError: (msg) => {
        usBtn.classList.remove('playing');
        showToast(msg, 'warning');
      },
    });
  });

  // Top Bar & Hero Action Buttons
  document.getElementById('btn-create-node')?.addEventListener('click', () => openEditorModal('create'));
  document.getElementById('btn-empty-create')?.addEventListener('click', () => openEditorModal('create'));
  document.getElementById('btn-edit-node')?.addEventListener('click', () => openEditorModal('edit'));
  document.getElementById('btn-quick-media')?.addEventListener('click', openQuickMediaModal);
  document.getElementById('btn-delete-node')?.addEventListener('click', openSmartDeleteModal);
  document.getElementById('btn-open-orphans')?.addEventListener('click', openOrphansModal);
  document.getElementById('btn-refresh-orphans')?.addEventListener('click', refreshOrphansList);

  document.getElementById('btn-resync-vault')?.addEventListener('click', async () => {
    const icon = document.getElementById('resync-icon');
    icon?.classList.add('spin');
    try {
      const res = await api.resyncVault();
      showToast(
        `Đã đồng bộ Vault (${res.nodes_count ?? 0} Nodes, ${res.edges_count ?? 0} Edges)!`,
        'success'
      );
      await refreshStatsOnly();
      if (state.currentNode) {
        await navigateToNode(state.currentNode.id, { updateHash: false });
      } else {
        await bootInitialNode();
      }
    } catch (err) {
      showToast(`Lỗi đồng bộ Vault: ${err.message}`, 'error');
    } finally {
      icon?.classList.remove('spin');
    }
  });

  // Queue Drawer
  document.getElementById('btn-open-queue')?.addEventListener('click', () => toggleQueueDrawer(true));
  document.getElementById('btn-empty-queue')?.addEventListener('click', () => toggleQueueDrawer(true));
  document.getElementById('btn-close-queue')?.addEventListener('click', () => toggleQueueDrawer(false));
  document.getElementById('queue-drawer-backdrop')?.addEventListener('click', () => toggleQueueDrawer(false));
  document.getElementById('btn-refresh-queue')?.addEventListener('click', refreshQueueAndActivity);

  document.getElementById('ai-feedback-form')?.addEventListener('submit', handleSubmitAiFeedback);
  document.getElementById('queue-add-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const termsEl = document.getElementById('queue-terms-input');
    const noteEl = document.getElementById('queue-note-input');
    const raw = termsEl.value;
    const note = noteEl.value;
    await enqueueTermAndNotify(raw, note, { openDrawer: false });
    termsEl.value = '';
    noteEl.value = '';
  });

  // Editor Tabs & Auto-Slugify ID in Create Mode
  document.querySelectorAll('[data-editor-tab]').forEach((btn) => {
    btn.addEventListener('click', () => {
      switchEditorTab(btn.getAttribute('data-editor-tab'));
    });
  });

  const updateAutoId = () => {
    if (state.editorMode !== 'create' || state.idManuallyEdited) return;
    const title = document.getElementById('ed-title').value;
    const type = document.getElementById('ed-type').value;
    document.getElementById('ed-id').value = title.trim() ? slugifyNodeId(type, title) : '';
  };

  document.getElementById('ed-title')?.addEventListener('input', updateAutoId);
  document.getElementById('ed-type')?.addEventListener('change', updateAutoId);
  document.getElementById('ed-id')?.addEventListener('input', () => {
    state.idManuallyEdited = Boolean(document.getElementById('ed-id').value.trim());
  });

  document.getElementById('ed-image-file')?.addEventListener('change', async (e) => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;
    try {
      state.pendingEditorFileDataUrl = await readFileAsDataUrl(file);
    } catch (err) {
      showToast(err.message, 'error');
    }
  });

  document.getElementById('qm-file')?.addEventListener('change', async (e) => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;
    try {
      const dataUrl = await readFileAsDataUrl(file);
      state.pendingQuickMediaDataUrl = dataUrl;
      state.selectedCandidateUrl = '';
      const urlInput = document.getElementById('qm-url');
      if (urlInput) urlInput.value = '';
      document
        .querySelectorAll('#qm-candidates-grid .media-candidate-card')
        .forEach((el) => el.classList.remove('selected'));
      const preview = document.getElementById('quick-media-preview');
      if (preview) preview.src = dataUrl;
      const metaEl = document.getElementById('qm-selected-meta');
      if (metaEl) metaEl.textContent = `✓ Đã chọn file từ máy tính: ${file.name}`;
    } catch (err) {
      showToast(err.message, 'error');
    }
  });

  document
    .getElementById('btn-search-media-grid')
    ?.addEventListener('click', runQuickMediaCandidateSearch);
  document
    .getElementById('btn-save-provider-keys')
    ?.addEventListener('click', handleSaveProviderKeys);
  document
    .getElementById('btn-queue-ai-redraw')
    ?.addEventListener('click', handleQueueAiImageRedraw);

  document.getElementById('qm-search-query')?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      runQuickMediaCandidateSearch();
    }
  });

  document
    .getElementById('structured-editor-form')
    ?.addEventListener('submit', handleSaveStructuredForm);
  document.getElementById('btn-save-raw')?.addEventListener('click', handleSaveRawMarkdown);
  document.getElementById('quick-media-form')?.addEventListener('submit', handleSaveQuickMedia);
  document
    .getElementById('btn-confirm-delete')
    ?.addEventListener('click', handleConfirmSmartDelete);

  // Close buttons on modals
  document.querySelectorAll('[data-close-modal]').forEach((btn) => {
    btn.addEventListener('click', () => {
      closeModalById(btn.getAttribute('data-close-modal'));
    });
  });

  // Graph Toolbar Controls (1-hop, 2-hop, Full Graph + Type Filter Pills + Zoom)
  document.querySelectorAll('[data-graph-mode]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const mode = btn.getAttribute('data-graph-mode');
      if (!mode || mode === state.graphMode) return;
      state.graphMode = mode;
      document.querySelectorAll('[data-graph-mode]').forEach((b) => {
        b.classList.toggle('active', b.getAttribute('data-graph-mode') === mode);
      });
      await refreshGraphCanvas({ preservePositions: false });
    });
  });

  document.querySelectorAll('[data-filter-group]').forEach((pill) => {
    pill.addEventListener('click', () => {
      const group = pill.getAttribute('data-filter-group');
      if (!group || !graphEngine) return;
      const nextActive = !graphEngine.visibleGroups.has(group);
      graphEngine.setGroupVisibility(group, nextActive);
      syncGraphFilterToolbarUI();
    });
  });

  document.querySelectorAll('[data-filter-relation]').forEach((pill) => {
    const rel = pill.getAttribute('data-filter-relation');
    if (!rel) return;

    pill.addEventListener('click', (evt) => {
      if (!graphEngine) return;
      if (evt.altKey || evt.ctrlKey || evt.metaKey) {
        evt.preventDefault();
        graphEngine.soloRelation(rel);
        syncGraphFilterToolbarUI();
        return;
      }
      const nextActive = !graphEngine.visibleRelations.has(rel);
      graphEngine.setRelationVisibility(rel, nextActive);
      syncGraphFilterToolbarUI();
    });

    pill.addEventListener('dblclick', (evt) => {
      evt.preventDefault();
      if (!graphEngine) return;
      graphEngine.soloRelation(rel);
      syncGraphFilterToolbarUI();
    });

    pill.addEventListener('contextmenu', (evt) => {
      evt.preventDefault();
      if (!graphEngine) return;
      graphEngine.soloRelation(rel);
      syncGraphFilterToolbarUI();
    });
  });

  document.getElementById('btn-reset-graph-filters')?.addEventListener('click', () => {
    if (!graphEngine) return;
    graphEngine.resetAllFilters();
    syncGraphFilterToolbarUI();
  });

  document.getElementById('btn-zoom-in')?.addEventListener('click', () => graphEngine?.zoomIn());
  document.getElementById('btn-zoom-out')?.addEventListener('click', () => graphEngine?.zoomOut());
  document.getElementById('btn-zoom-fit')?.addEventListener('click', () => graphEngine?.fitToView());

  // Browser Back/Forward hash navigation
  window.addEventListener('popstate', () => {
    const hashId = parseHashNodeId();
    if (hashId && (!state.currentNode || state.currentNode.id !== hashId)) {
      navigateToNode(hashId, { updateHash: false });
    }
  });
}

function syncGraphFilterToolbarUI() {
  if (!graphEngine) return;

  document.querySelectorAll('[data-filter-group]').forEach((pill) => {
    const grp = pill.getAttribute('data-filter-group');
    pill.classList.toggle('active', Boolean(grp && graphEngine.visibleGroups.has(grp)));
  });

  const relCounts = graphEngine.getRelationCounts();
  document.querySelectorAll('[data-filter-relation]').forEach((pill) => {
    const rel = pill.getAttribute('data-filter-relation');
    const isActive = Boolean(rel && graphEngine.visibleRelations.has(rel));
    const count = rel ? relCounts[rel] || 0 : 0;
    pill.classList.toggle('active', isActive);
    pill.classList.toggle('zero-edges', count === 0);

    const badge = pill.querySelector(`[data-edge-count="${rel}"]`);
    if (badge) {
      badge.textContent = String(count);
    }
  });

  const resetBtn = document.getElementById('btn-reset-graph-filters');
  if (resetBtn) {
    resetBtn.classList.toggle('hidden', !graphEngine.hasActiveFilters());
  }
}

function parseHashNodeId() {
  const h = window.location.hash || '';
  const match = h.match(/node=([^&]+)/);
  return match ? decodeURIComponent(match[1]) : '';
}

function initGraphCanvas() {
  const canvas = document.getElementById('knowledge-graph-canvas');
  const tooltip = document.getElementById('graph-tooltip');
  if (!canvas) return;

  graphEngine = new KnowledgeGraphEngine(canvas, {
    onNodeClick(clickedNode) {
      if (!clickedNode) return;
      tooltip?.classList.add('hidden');
      navigateToNode(clickedNode.id);
    },
    onNodeHover(hoveredNode, clientX, clientY) {
      if (!tooltip) return;
      if (!hoveredNode) {
        tooltip.classList.add('hidden');
        return;
      }

      const meta = getTypeMeta(hoveredNode.type);
      tooltip.innerHTML = `
        <img class="tooltip-thumb" style="border-color: ${meta.color}" alt="" />
        <div>
          <span class="type-badge" data-type="${escapeHtml(hoveredNode.type)}">${escapeHtml(meta.label)}</span>
          <div class="tooltip-title">${escapeHtml(hoveredNode.title || hoveredNode.id)}</div>
          <div class="tooltip-meaning">${escapeHtml(hoveredNode.core_meaning || 'Click để mở Node')}</div>
        </div>
      `;
      const img = tooltip.querySelector('img');
      if (img) attachSafeImage(img, hoveredNode);

      tooltip.classList.remove('hidden');
      const maxLeft = window.innerWidth - 285;
      const maxTop = window.innerHeight - 105;
      tooltip.style.left = `${Math.min(maxLeft, clientX + 14)}px`;
      tooltip.style.top = `${Math.min(maxTop, clientY + 14)}px`;
    },
  });

  graphEngine.setTheme(state.theme);
}

async function bootInitialNode() {
  const hashNodeId = parseHashNodeId();
  if (hashNodeId) {
    const loaded = await navigateToNode(hashNodeId, { updateHash: false });
    if (loaded) return;
  }

  try {
    const full = await api.getFullGraph();
    if (full && full.stats) {
      updateStatsBar(full.stats);
    }
    const nodes = full.nodes || [];
    if (!nodes.length) {
      document.getElementById('node-detail-container')?.classList.add('hidden');
      document.getElementById('empty-vault-state')?.classList.remove('hidden');
      return;
    }

    const preferred =
      nodes.find((n) => n.id === 'word-prosperity') ||
      nodes.find((n) => n.type === 'word') ||
      nodes[0];

    await navigateToNode(preferred.id, { updateHash: true });
  } catch (err) {
    document.getElementById('empty-vault-state')?.classList.remove('hidden');
    showToast(`Đang chờ kết nối Backend Server (Port 8765): ${err.message}`, 'warning');
  }
}

async function bootstrap() {
  applyTheme(state.theme);
  setupPaneResizer();
  initGraphCanvas();
  bindDomEvents();
  setupLiveSseSync();

  await Promise.all([refreshStatsOnly(), refreshQueueAndActivity()]);
  await bootInitialNode();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', bootstrap);
} else {
  bootstrap();
}

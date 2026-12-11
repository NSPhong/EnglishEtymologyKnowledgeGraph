/**
 * API & Live SSE Client for Etymology Knowledge Graph Studio
 * Adheres strictly to plan.md Sections 3 & 5 (Port 8765 REST + /api/events SSE).
 */

const detectApiBase = () => {
  if (typeof window !== 'undefined' && window.ETYMOLOGY_API_BASE) {
    return String(window.ETYMOLOGY_API_BASE).replace(/\/+$/, '');
  }
  if (typeof window !== 'undefined' && window.location.protocol === 'file:') {
    return 'http://127.0.0.1:8765';
  }
  return '';
};

export const API_BASE = detectApiBase();

export const NODE_TYPE_META = {
  word: {
    label: 'WORD',
    viLabel: 'Từ vựng',
    color: '#6366f1',
    glow: 'rgba(99, 102, 241, 0.38)',
    bgSoft: 'rgba(99, 102, 241, 0.14)',
    group: 'word',
    icon: '📘',
  },
  prefix: {
    label: 'PREFIX',
    viLabel: 'Tiền tố',
    color: '#10b981',
    glow: 'rgba(16, 185, 129, 0.38)',
    bgSoft: 'rgba(16, 185, 129, 0.14)',
    group: 'prefix',
    icon: '🧭',
  },
  root: {
    label: 'ROOT',
    viLabel: 'Gốc từ',
    color: '#f59e0b',
    glow: 'rgba(245, 158, 11, 0.40)',
    bgSoft: 'rgba(245, 158, 11, 0.15)',
    group: 'root',
    icon: '🌱',
  },
  suffix: {
    label: 'SUFFIX',
    viLabel: 'Hậu tố',
    color: '#a855f7',
    glow: 'rgba(168, 85, 247, 0.38)',
    bgSoft: 'rgba(168, 85, 247, 0.14)',
    group: 'suffix',
    icon: '🧩',
  },
  particle: {
    label: 'PARTICLE',
    viLabel: 'Tiểu từ',
    color: '#06b6d4',
    glow: 'rgba(6, 182, 212, 0.38)',
    bgSoft: 'rgba(6, 182, 212, 0.14)',
    group: 'particle',
    icon: '⚡',
  },
  phrasal_verb: {
    label: 'PHRASAL VERB',
    viLabel: 'Cụm động từ',
    color: '#f43f5e',
    glow: 'rgba(244, 63, 94, 0.38)',
    bgSoft: 'rgba(244, 63, 94, 0.14)',
    group: 'phrase',
    icon: '🔗',
  },
  collocation: {
    label: 'COLLOCATION',
    viLabel: 'Kết hợp từ',
    color: '#f43f5e',
    glow: 'rgba(244, 63, 94, 0.38)',
    bgSoft: 'rgba(244, 63, 94, 0.14)',
    group: 'phrase',
    icon: '🎯',
  },
  idiom: {
    label: 'IDIOM',
    viLabel: 'Thành ngữ',
    color: '#f43f5e',
    glow: 'rgba(244, 63, 94, 0.38)',
    bgSoft: 'rgba(244, 63, 94, 0.14)',
    group: 'phrase',
    icon: '💡',
  },
};

export function getTypeMeta(type) {
  return NODE_TYPE_META[type] || NODE_TYPE_META.word;
}

/**
 * Normalizes a vault relative asset path (e.g. "assets/images/word-prosperity.jpg")
 * into a browser-loadable URL ("/vault/assets/images/word-prosperity.jpg").
 */
export function resolveVaultAssetUrl(assetPath, cacheBust = '') {
  if (!assetPath || typeof assetPath !== 'string') return '';
  const trimmed = assetPath.trim();
  if (!trimmed) return '';
  if (
    trimmed.startsWith('data:') ||
    trimmed.startsWith('blob:') ||
    trimmed.startsWith('http://') ||
    trimmed.startsWith('https://')
  ) {
    return trimmed;
  }

  let url = '';
  if (trimmed.startsWith('/vault/')) {
    url = `${API_BASE}${trimmed}`;
  } else if (trimmed.startsWith('vault/')) {
    url = `${API_BASE}/${trimmed}`;
  } else {
    const clean = trimmed.replace(/^\/+/, '');
    url = `${API_BASE}/vault/${clean}`;
  }

  if (cacheBust) {
    const sep = url.includes('?') ? '&' : '?';
    url = `${url}${sep}v=${encodeURIComponent(cacheBust)}`;
  }
  return url;
}

/**
 * Generates an inline SVG data URL as a crisp visual fallback when a node has no
 * image file yet or when an image fails to load offline.
 */
export function generateFallbackSvgDataUrl(node = {}) {
  const meta = getTypeMeta(node.type || 'word');
  const rawTitle = String(node.title || node.id || '?').trim();
  const shortTitle = rawTitle.length > 18 ? `${rawTitle.slice(0, 17)}…` : rawTitle;
  const meaning = String(node.core_meaning || meta.viLabel || '').trim();
  const shortMeaning = meaning.length > 34 ? `${meaning.slice(0, 33)}…` : meaning;

  const escapeXml = (str) =>
    str
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&apos;');

  let motif = `<circle cx="160" cy="92" r="36" fill="none" stroke="${meta.color}" stroke-width="3" stroke-dasharray="6 4" opacity="0.75"/>
               <circle cx="160" cy="92" r="14" fill="${meta.color}" opacity="0.35"/>`;
  if (node.type === 'prefix') {
    motif = `<path d="M115 92 H195 M173 72 L197 92 L173 112" fill="none" stroke="${meta.color}" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>
             <circle cx="115" cy="92" r="8" fill="${meta.color}"/>`;
  } else if (node.type === 'root') {
    motif = `<circle cx="160" cy="86" r="24" fill="${meta.color}" opacity="0.22" stroke="${meta.color}" stroke-width="4"/>
             <path d="M160 62 V124 M142 114 Q160 100 178 114" fill="none" stroke="${meta.color}" stroke-width="4" stroke-linecap="round"/>`;
  } else if (node.type === 'suffix') {
    motif = `<rect x="128" y="68" width="64" height="48" rx="12" fill="${meta.color}" opacity="0.2" stroke="${meta.color}" stroke-width="4"/>
             <circle cx="122" cy="92" r="7" fill="${meta.color}"/>`;
  } else if (node.type === 'particle') {
    motif = `<path d="M165 62 L143 94 H165 L155 122 L181 88 H160 Z" fill="${meta.color}" opacity="0.75"/>`;
  }

  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 210" width="320" height="210">
    <defs>
      <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0%" stop-color="#131624"/>
        <stop offset="100%" stop-color="#1c2136"/>
      </linearGradient>
    </defs>
    <rect width="320" height="210" rx="16" fill="url(#bg)"/>
    <rect x="8" y="8" width="304" height="194" rx="12" fill="none" stroke="${meta.color}" stroke-opacity="0.35" stroke-width="1.5"/>
    <rect x="18" y="18" width="84" height="22" rx="11" fill="${meta.color}" fill-opacity="0.22"/>
    <text x="60" y="33" text-anchor="middle" fill="${meta.color}" font-family="system-ui, -apple-system, sans-serif" font-size="10" font-weight="700" letter-spacing="0.8">${escapeXml(meta.label)}</text>
    ${motif}
    <text x="160" y="156" text-anchor="middle" fill="#f8fafc" font-family="system-ui, -apple-system, sans-serif" font-size="22" font-weight="800">${escapeXml(shortTitle)}</text>
    <text x="160" y="180" text-anchor="middle" fill="#94a3b8" font-family="system-ui, -apple-system, sans-serif" font-size="12">${escapeXml(shortMeaning)}</text>
  </svg>`;

  return `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`;
}

/**
 * Matches backend/vault_parser.py slugify_node_id(node_type, title)
 */
export function slugifyNodeId(nodeType, title) {
  const cleanType = String(nodeType || 'word').trim().toLowerCase();
  let raw = String(title || '').trim().toLowerCase();
  if (raw.startsWith(`${cleanType}-`)) {
    raw = raw.slice(cleanType.length + 1);
  }
  const slug = raw
    .replace(/^[-–—_\s]+|[-–—_\s]+$/g, '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');
  return `${cleanType}-${slug || 'untitled'}`;
}

async function requestJson(path, options = {}) {
  const url = `${API_BASE}${path}`;
  const headers = {
    Accept: 'application/json',
    ...(options.body ? { 'Content-Type': 'application/json; charset=utf-8' } : {}),
    ...(options.headers || {}),
  };

  const response = await fetch(url, {
    ...options,
    headers,
  });

  const text = await response.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { raw: text };
    }
  }

  if (!response.ok) {
    const errMsg =
      (data && (data.error || data.message || data.detail)) ||
      `HTTP ${response.status} (${response.statusText || path})`;
    const error = new Error(errMsg);
    error.status = response.status;
    error.payload = data;
    throw error;
  }

  return data;
}

export const api = {
  getHealth() {
    return requestJson('/api/health');
  },

  async getFullGraph() {
    try {
      return await requestJson('/api/graph');
    } catch (err) {
      // Offline snapshot fallback if backend server is unreachable
      try {
        const snapRes = await fetch(`${API_BASE}/vault/graph-snapshot.json`);
        if (snapRes.ok) {
          return await snapRes.json();
        }
      } catch {
        // Ignore fallback error and throw original API error
      }
      throw err;
    }
  },

  searchNodes(query = '', nodeType = '', limit = 25) {
    const params = new URLSearchParams();
    params.set('q', query);
    if (nodeType) params.set('type', nodeType);
    params.set('limit', String(limit));
    return requestJson(`/api/search?${params.toString()}`);
  },

  getNode(idOrTitle, depth = 2) {
    const encoded = encodeURIComponent(idOrTitle);
    return requestJson(`/api/nodes/${encoded}?depth=${encodeURIComponent(depth)}`);
  },

  createNode(nodeData) {
    return requestJson('/api/nodes', {
      method: 'POST',
      body: JSON.stringify(nodeData),
    });
  },

  updateNodeStructured(nodeId, nodeData) {
    const encoded = encodeURIComponent(nodeId);
    return requestJson(`/api/nodes/${encoded}`, {
      method: 'PUT',
      body: JSON.stringify({ ...nodeData, mode: 'structured' }),
    });
  },

  updateNodeRaw(nodeId, rawMarkdown) {
    const encoded = encodeURIComponent(nodeId);
    return requestJson(`/api/nodes/${encoded}`, {
      method: 'PUT',
      body: JSON.stringify({ mode: 'raw', raw_markdown: rawMarkdown }),
    });
  },

  updateNodeMedia(nodeId, mediaPayload) {
    const encoded = encodeURIComponent(nodeId);
    return requestJson(`/api/nodes/${encoded}/media`, {
      method: 'POST',
      body: JSON.stringify(mediaPayload),
    });
  },

  searchOpenMedia(query, nodeType = 'word', title = '', limit = 8) {
    const params = new URLSearchParams();
    params.set('q', String(query || '').trim());
    params.set('type', String(nodeType || 'word').trim());
    params.set('title', String(title || '').trim());
    params.set('limit', String(limit));
    return requestJson(`/api/media/search?${params.toString()}`);
  },

  getMediaProviders() {
    return requestJson('/api/media/providers');
  },

  saveMediaProviders(payload) {
    return requestJson('/api/media/providers', {
      method: 'POST',
      body: JSON.stringify(payload || {}),
    });
  },

  synthesizeTts({ nodeId = '', text = '', accent = 'us', kind = 'example' } = {}) {
    return requestJson('/api/tts/sentence', {
      method: 'POST',
      body: JSON.stringify({
        node_id: String(nodeId || '').trim(),
        text: String(text || '').trim(),
        accent: String(accent || 'us').trim().toLowerCase(),
        kind: String(kind || 'example').trim().toLowerCase(),
      }),
    });
  },

  deleteNode(nodeId, cleanupOrphans = false) {
    const encoded = encodeURIComponent(nodeId);
    const flag = cleanupOrphans ? 'true' : 'false';
    return requestJson(`/api/nodes/${encoded}?cleanup_orphans=${flag}`, {
      method: 'DELETE',
    });
  },

  getOrphans() {
    return requestJson('/api/orphans');
  },

  getQueue() {
    return requestJson('/api/queue');
  },

  enqueueWord(
    term,
    note = '',
    { taskType = 'create_node', nodeId = '', feedbackCategory = '' } = {}
  ) {
    return requestJson('/api/queue', {
      method: 'POST',
      body: JSON.stringify({
        term: String(term || '').trim(),
        note: String(note || '').trim(),
        task_type: taskType,
        ...(nodeId ? { node_id: String(nodeId).trim() } : {}),
        ...(feedbackCategory ? { feedback_category: String(feedbackCategory).trim() } : {}),
      }),
    });
  },

  updateQueueStatus(idOrTerm, statusPayload) {
    const encoded = encodeURIComponent(idOrTerm);
    return requestJson(`/api/queue/${encoded}`, {
      method: 'PATCH',
      body: JSON.stringify(statusPayload),
    });
  },

  removeQueueItem(itemId) {
    const encoded = encodeURIComponent(itemId);
    return requestJson(`/api/queue/${encoded}`, {
      method: 'DELETE',
    });
  },

  resyncVault() {
    return requestJson('/api/resync', {
      method: 'POST',
      body: JSON.stringify({}),
    });
  },

  /**
   * Subscribes to GET /api/events SSE stream with automatic status notifications.
   */
  subscribeEvents({ onEvent, onStatusChange } = {}) {
    if (typeof EventSource === 'undefined') {
      if (onStatusChange) onStatusChange('unsupported');
      return () => {};
    }

    let es = null;
    let closed = false;
    let reconnectTimer = null;
    let lastRawSignature = '';
    let lastRawTime = 0;

    const handlePayload = (rawData) => {
      if (!rawData) return;
      const now = Date.now();
      if (rawData === lastRawSignature && now - lastRawTime < 60) {
        return;
      }
      lastRawSignature = rawData;
      lastRawTime = now;

      try {
        const parsed = JSON.parse(rawData);
        if (parsed && parsed.type === 'heartbeat') return;
        if (onEvent) onEvent(parsed);
      } catch {
        // Ignore non-JSON comments/heartbeats
      }
    };

    const connect = () => {
      if (closed) return;
      if (onStatusChange) onStatusChange('connecting');

      try {
        es = new EventSource(`${API_BASE}/api/events`);
      } catch {
        if (onStatusChange) onStatusChange('disconnected');
        reconnectTimer = window.setTimeout(connect, 4000);
        return;
      }

      es.onopen = () => {
        if (onStatusChange) onStatusChange('connected');
      };

      es.addEventListener('update', (evt) => {
        handlePayload(evt.data);
      });

      es.onmessage = (evt) => {
        handlePayload(evt.data);
      };

      es.onerror = () => {
        if (closed) return;
        if (onStatusChange) onStatusChange('reconnecting');
        if (es && es.readyState === EventSource.CLOSED) {
          clearTimeout(reconnectTimer);
          reconnectTimer = window.setTimeout(connect, 3500);
        }
      };
    };

    connect();

    return () => {
      closed = true;
      clearTimeout(reconnectTimer);
      if (es) {
        es.close();
        es = null;
      }
    };
  },
};

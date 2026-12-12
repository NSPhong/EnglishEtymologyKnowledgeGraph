/**
 * High-DPI 60-FPS HTML5 Canvas Force-Directed Knowledge Graph Engine
 * Features:
 *  - Circular clipped node thumbnail images with object-fit: cover cropping
 *  - Typed glowing rings (word, prefix, root, suffix, particle, phrasal_verb/collocation/idiom)
 *  - Active center node halo & larger radius
 *  - Directional arrows + subtle relation labels (HAS_PREFIX, HAS_ROOT, HAS_SUFFIX, etc.)
 *  - Automatic cooling/damping physics (zero idle jitter), node drag/pin, pan, cursor-centered wheel zoom
 *  - Single-click (< 5px drag threshold) navigation & rich hover tooltip callback
 */

import { getTypeMeta, resolveVaultAssetUrl, generateFallbackSvgDataUrl } from './api.js';

export const ALL_EDGE_RELATIONS = [
  'HAS_PREFIX',
  'HAS_ROOT',
  'HAS_SUFFIX',
  'USES_PARTICLE',
  'COMPOSED_OF_WORD',
  'RELATED_TO',
];

const STRUCTURAL_RELATIONS = new Set([
  'HAS_PREFIX',
  'HAS_ROOT',
  'HAS_SUFFIX',
  'USES_PARTICLE',
  'COMPOSED_OF_WORD',
]);

const MORPHEME_NODE_TYPES = new Set(['prefix', 'root', 'suffix', 'particle']);

const RELATION_STYLE = {
  HAS_PREFIX: { color: '#10b981', label: 'HAS_PREFIX' },
  HAS_ROOT: { color: '#f59e0b', label: 'HAS_ROOT' },
  HAS_SUFFIX: { color: '#a855f7', label: 'HAS_SUFFIX' },
  USES_PARTICLE: { color: '#06b6d4', label: 'USES_PARTICLE' },
  COMPOSED_OF_WORD: { color: '#6366f1', label: 'COMPOSED_OF_WORD' },
  RELATED_TO: { color: '#94a3b8', label: 'RELATED_TO' },
};

function mapNodeFilterGroup(type) {
  if (type === 'prefix') return 'prefix';
  if (type === 'root') return 'root';
  if (type === 'suffix') return 'suffix';
  if (type === 'particle') return 'particle';
  if (type === 'phrasal_verb' || type === 'collocation' || type === 'idiom') return 'phrase';
  return 'word';
}

export class KnowledgeGraphEngine {
  constructor(canvas, { onNodeClick, onNodeHover } = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.onNodeClick = onNodeClick;
    this.onNodeHover = onNodeHover;

    this.nodes = [];
    this.nodeMap = new Map();
    this.edges = [];
    this.activeNodeId = null;
    this.hoveredNode = null;
    this.theme = 'dark';
    this.graphMode = '2'; // '1' | '2' | 'full'

    // Visible node groups & visible edge relation types
    this.allGroups = ['prefix', 'root', 'suffix', 'particle', 'word', 'phrase'];
    this.visibleGroups = new Set(this.allGroups);
    this.visibleRelations = new Set(ALL_EDGE_RELATIONS);

    // Cached reachability-pruned visibility sets (O(1) lookup during 60fps physics & render)
    this._visibleNodeIds = new Set();
    this._visibleEdgeSet = new Set();

    // Camera transform (world -> screen: screenX = worldX * scale + offsetX)
    this.scale = 1;
    this.minScale = 0.22;
    this.maxScale = 3.2;
    this.offsetX = 0;
    this.offsetY = 0;

    // Viewport dimensions in CSS pixels
    this.width = 600;
    this.height = 500;
    this.dpr = 1;

    // Physics state
    this.alpha = 0;
    this.rafId = null;

    // Image cache: key -> { img, loaded, failed }
    this.imageCache = new Map();

    // Pointer interaction state
    this.pointer = {
      isDown: false,
      mode: null, // 'drag-node' | 'pan'
      draggedNode: null,
      startX: 0,
      startY: 0,
      lastX: 0,
      lastY: 0,
      totalMove: 0,
    };

    this._bindEvents();
    this._setupResizeObserver();
    this.resize();
  }

  setTheme(theme) {
    this.theme = theme === 'light' ? 'light' : 'dark';
    this.requestRender();
  }

  setGroupVisibility(groupName, isVisible) {
    if (isVisible) {
      this.visibleGroups.add(groupName);
    } else {
      this.visibleGroups.delete(groupName);
    }
    this._recomputeVisibility();
    this.reheat(0.38);
  }

  setRelationVisibility(relationName, isVisible) {
    if (isVisible) {
      this.visibleRelations.add(relationName);
    } else {
      this.visibleRelations.delete(relationName);
    }
    this._recomputeVisibility();
    this.reheat(0.42);
  }

  /**
   * Solo a single edge relation (or restore all relations if `relationName` was already soloed).
   * Returns the updated Set of active relation names.
   */
  soloRelation(relationName) {
    const isAlreadySolo =
      this.visibleRelations.size === 1 && this.visibleRelations.has(relationName);
    if (isAlreadySolo) {
      this.visibleRelations = new Set(ALL_EDGE_RELATIONS);
    } else {
      this.visibleRelations = new Set([relationName]);
    }
    this._recomputeVisibility();
    this.reheat(0.48);
    return new Set(this.visibleRelations);
  }

  resetAllFilters() {
    this.visibleGroups = new Set(this.allGroups);
    this.visibleRelations = new Set(ALL_EDGE_RELATIONS);
    this._recomputeVisibility();
    this.reheat(0.45);
  }

  hasActiveFilters() {
    return (
      this.visibleGroups.size < this.allGroups.length ||
      this.visibleRelations.size < ALL_EDGE_RELATIONS.length
    );
  }

  getRelationCounts() {
    const counts = {};
    for (const rel of ALL_EDGE_RELATIONS) {
      counts[rel] = 0;
    }
    for (const e of this.edges) {
      const rel = e.relation || 'RELATED_TO';
      counts[rel] = (counts[rel] || 0) + 1;
    }
    return counts;
  }

  _passesGroupFilter(node) {
    if (!node) return false;
    if (node.id === this.activeNodeId) return true;
    return this.visibleGroups.has(mapNodeFilterGroup(node.type));
  }

  /**
   * Recompute `_visibleNodeIds` and `_visibleEdgeSet` so filtering out an edge relation
   * (e.g. turning off `HAS_PREFIX` and `HAS_SUFFIX` to inspect only `HAS_ROOT` on `conspicuous`)
   * automatically prunes 2-hop sibling branches that are no longer reachable from `activeNodeId`.
   */
  _recomputeVisibility() {
    this._visibleNodeIds.clear();
    this._visibleEdgeSet.clear();

    if (!this.nodes.length) return;

    const candidateEdges = [];
    for (const e of this.edges) {
      if (!this.visibleRelations.has(e.relation)) continue;
      const s = this.nodeMap.get(e.source);
      const t = this.nodeMap.get(e.target);
      if (!s || !t) continue;
      if (!this._passesGroupFilter(s) || !this._passesGroupFilter(t)) continue;
      candidateEdges.push(e);
    }

    const isLocalMode =
      this.graphMode !== 'full' &&
      Boolean(this.activeNodeId) &&
      this.nodeMap.has(this.activeNodeId);

    if (isLocalMode) {
      const centerId = this.activeNodeId;
      const centerNode = this.nodeMap.get(centerId);
      const centerCoreWords = new Set(centerNode?.core_words || []);
      const maxHops = this.graphMode === '1' ? 1 : 2;

      const adj = new Map();
      for (const e of candidateEdges) {
        if (!adj.has(e.source)) adj.set(e.source, []);
        if (!adj.has(e.target)) adj.set(e.target, []);
        adj.get(e.source).push({ neighborId: e.target, edge: e });
        adj.get(e.target).push({ neighborId: e.source, edge: e });
      }

      const visitedHops = new Map([[centerId, 0]]);
      const queue = [centerId];

      while (queue.length > 0) {
        const currId = queue.shift();
        const currHop = visitedHops.get(currId);
        if (currHop >= maxHops) continue;

        if (currHop >= 1) {
          const currNode = this.nodeMap.get(currId);
          const currType = currNode ? currNode.type : '';
          const isComponentHub =
            MORPHEME_NODE_TYPES.has(currType) || centerCoreWords.has(currId);
          if (!isComponentHub) continue;
        }

        const neighbors = adj.get(currId) || [];
        for (const { neighborId, edge } of neighbors) {
          if (currHop >= 1 && !STRUCTURAL_RELATIONS.has(edge.relation)) continue;
          if (!visitedHops.has(neighborId)) {
            visitedHops.set(neighborId, currHop + 1);
            queue.push(neighborId);
          }
        }
      }

      for (const nid of visitedHops.keys()) {
        this._visibleNodeIds.add(nid);
      }

      for (const e of candidateEdges) {
        if (
          this._visibleNodeIds.has(e.source) &&
          this._visibleNodeIds.has(e.target) &&
          (e.source === centerId ||
            e.target === centerId ||
            STRUCTURAL_RELATIONS.has(e.relation))
        ) {
          this._visibleEdgeSet.add(e);
        }
      }
    } else {
      // Full Graph Mode (or no active center node)
      for (const e of candidateEdges) {
        this._visibleEdgeSet.add(e);
      }

      const relationFilterActive = this.visibleRelations.size < ALL_EDGE_RELATIONS.length;
      if (!relationFilterActive) {
        for (const n of this.nodes) {
          if (this._passesGroupFilter(n)) {
            this._visibleNodeIds.add(n.id);
          }
        }
      } else {
        if (this.activeNodeId && this.nodeMap.has(this.activeNodeId)) {
          this._visibleNodeIds.add(this.activeNodeId);
        }
        for (const e of this._visibleEdgeSet) {
          this._visibleNodeIds.add(e.source);
          this._visibleNodeIds.add(e.target);
        }
      }
    }

    if (this.hoveredNode && !this._visibleNodeIds.has(this.hoveredNode.id)) {
      this.hoveredNode = null;
      if (this.onNodeHover) {
        this.onNodeHover(null, 0, 0);
      }
    }
  }

  isNodeVisible(node) {
    if (!node) return false;
    return this._visibleNodeIds.has(node.id);
  }

  isEdgeVisible(edge) {
    if (!edge) return false;
    return this._visibleEdgeSet.has(edge);
  }

  /**
   * Loads graph data ({ nodes, edges }) and focuses activeNodeId.
   */
  setData({
    nodes = [],
    edges = [],
    activeNodeId = null,
    graphMode = null,
    preservePositions = false,
  } = {}) {
    if (graphMode) {
      this.graphMode = String(graphMode);
    }
    const prevPositions = new Map();
    if (preservePositions) {
      for (const n of this.nodes) {
        prevPositions.set(n.id, { x: n.x, y: n.y, pinned: n.pinned });
      }
    }

    this.activeNodeId = activeNodeId;
    this.nodeMap.clear();

    // Compute degree for sizing
    const degreeCount = new Map();
    for (const e of edges) {
      degreeCount.set(e.source, (degreeCount.get(e.source) || 0) + 1);
      degreeCount.set(e.target, (degreeCount.get(e.target) || 0) + 1);
    }

    const totalCount = Math.max(nodes.length, 1);
    const baseSpread = Math.min(280, Math.max(130, Math.sqrt(totalCount) * 58));

    // Radial category seeding so etymology components naturally group cleanly on frame 1
    const categoryAngles = {
      prefix: -Math.PI * 0.78,
      root: -Math.PI * 0.5,
      suffix: -Math.PI * 0.22,
      particle: Math.PI * 0.12,
      phrase: Math.PI * 0.38,
      word: Math.PI * 0.68,
    };
    const categoryCounters = {};

    this.nodes = nodes.map((raw, idx) => {
      const id = raw.id;
      const isCenter = id === activeNodeId;
      const deg = raw.degree || degreeCount.get(id) || 1;
      const radius = isCenter ? 33 : Math.min(27, 20 + Math.log2(deg + 1) * 2.1);

      const prev = prevPositions.get(id);
      let x = 0;
      let y = 0;
      let pinned = false;

      if (prev) {
        x = prev.x;
        y = prev.y;
        pinned = Boolean(prev.pinned);
      } else if (isCenter) {
        x = 0;
        y = 0;
      } else {
        const grp = mapNodeFilterGroup(raw.type);
        const count = categoryCounters[grp] || 0;
        categoryCounters[grp] = count + 1;
        const baseAngle = categoryAngles[grp] ?? (idx / totalCount) * Math.PI * 2;
        const fanOffset = ((count % 2 === 0 ? 1 : -1) * Math.ceil(count / 2)) * 0.34;
        const ringLayer = 1 + Math.floor(count / 6) * 0.55;
        const dist = baseSpread * ringLayer * (0.88 + ((idx * 17) % 10) * 0.025);
        x = Math.cos(baseAngle + fanOffset) * dist;
        y = Math.sin(baseAngle + fanOffset) * dist;
      }

      const simNode = {
        ...raw,
        x,
        y,
        vx: 0,
        vy: 0,
        radius,
        degree: deg,
        pinned,
      };

      this.nodeMap.set(id, simNode);
      this._ensureNodeImage(simNode);
      return simNode;
    });

    this.edges = edges
      .filter((e) => this.nodeMap.has(e.source) && this.nodeMap.has(e.target))
      .map((e) => ({
        source: e.source,
        target: e.target,
        relation: e.relation || 'RELATED_TO',
      }));

    this._recomputeVisibility();

    if (!preservePositions) {
      this.centerOrigin();
      // Pre-step physics synchronously for 28 ticks so initial render is already well-spaced
      this.alpha = 1.0;
      for (let i = 0; i < 28; i += 1) {
        this._stepPhysics();
      }
      this.fitToView(false);
    }

    this.reheat(0.72);
  }

  centerOrigin() {
    this.scale = 1;
    this.offsetX = this.width / 2;
    this.offsetY = this.height / 2;
  }

  zoomIn() {
    this._zoomAtPoint(1.24, this.width / 2, this.height / 2);
  }

  zoomOut() {
    this._zoomAtPoint(1 / 1.24, this.width / 2, this.height / 2);
  }

  fitToView() {
    const visible = this.nodes.filter((n) => this.isNodeVisible(n));
    if (!visible.length) {
      this.centerOrigin();
      this.requestRender();
      return;
    }

    if (visible.length === 1) {
      this.scale = 1.1;
      this.offsetX = this.width / 2 - visible[0].x * this.scale;
      this.offsetY = this.height / 2 - visible[0].y * this.scale;
      this.requestRender();
      return;
    }

    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;

    for (const n of visible) {
      const pad = n.radius + 32;
      if (n.x - pad < minX) minX = n.x - pad;
      if (n.x + pad > maxX) maxX = n.x + pad;
      if (n.y - pad < minY) minY = n.y - pad;
      if (n.y + pad + 18 > maxY) maxY = n.y + pad + 18;
    }

    const boxW = Math.max(maxX - minX, 120);
    const boxH = Math.max(maxY - minY, 120);
    const padScreen = 44;
    const availW = Math.max(this.width - padScreen * 2, 120);
    const availH = Math.max(this.height - padScreen * 2, 120);

    const nextScale = Math.min(1.32, Math.max(this.minScale, Math.min(availW / boxW, availH / boxH)));
    const centerX = (minX + maxX) / 2;
    const centerY = (minY + maxY) / 2;

    this.scale = nextScale;
    this.offsetX = this.width / 2 - centerX * this.scale;
    this.offsetY = this.height / 2 - centerY * this.scale;
    this.requestRender();
  }

  reheat(alphaValue = 0.65) {
    this.alpha = Math.max(this.alpha, alphaValue);
    this._startLoop();
  }

  requestRender() {
    if (!this.rafId) {
      this.rafId = window.requestAnimationFrame(() => {
        this.rafId = null;
        this._render();
      });
    }
  }

  resize() {
    const parent = this.canvas.parentElement;
    if (!parent) return;
    const rect = parent.getBoundingClientRect();
    const nextW = Math.max(Math.floor(rect.width), 200);
    const nextH = Math.max(Math.floor(rect.height), 220);
    const dpr = Math.min(window.devicePixelRatio || 1, 2.5);

    const prevW = this.width;
    const prevH = this.height;

    this.width = nextW;
    this.height = nextH;
    this.dpr = dpr;

    this.canvas.width = Math.floor(nextW * dpr);
    this.canvas.height = Math.floor(nextH * dpr);
    this.canvas.style.width = `${nextW}px`;
    this.canvas.style.height = `${nextH}px`;

    if (this.offsetX === 0 && this.offsetY === 0) {
      this.offsetX = nextW / 2;
      this.offsetY = nextH / 2;
    } else if (prevW && prevH) {
      this.offsetX += (nextW - prevW) / 2;
      this.offsetY += (nextH - prevH) / 2;
    }

    this.requestRender();
  }

  destroy() {
    if (this.rafId) {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
    if (this._resizeObserver) {
      this._resizeObserver.disconnect();
    }
  }

  // =========================================================================
  // Internal Image Loader with Fallback
  // =========================================================================

  _ensureNodeImage(node) {
    const cacheBust = node.updated_at || '';
    const primaryUrl = node.image ? resolveVaultAssetUrl(node.image, cacheBust) : '';
    const cacheKey = primaryUrl || `fallback::${node.id}::${node.title}`;

    node._imgKey = cacheKey;
    if (this.imageCache.has(cacheKey)) {
      return;
    }

    const entry = { img: null, loaded: false };
    this.imageCache.set(cacheKey, entry);

    const loadFallback = () => {
      const fbImg = new Image();
      fbImg.onload = () => {
        entry.img = fbImg;
        entry.loaded = true;
        this.requestRender();
      };
      fbImg.src = generateFallbackSvgDataUrl(node);
    };

    if (!primaryUrl) {
      loadFallback();
      return;
    }

    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => {
      entry.img = img;
      entry.loaded = true;
      this.requestRender();
    };
    img.onerror = () => {
      loadFallback();
    };
    img.src = primaryUrl;
  }

  invalidateNodeImage(nodeId) {
    const node = this.nodeMap.get(nodeId);
    if (node && node._imgKey) {
      this.imageCache.delete(node._imgKey);
      this._ensureNodeImage(node);
    }
  }

  // =========================================================================
  // Physics Simulation (Force-Directed with Automatic Cooling)
  // =========================================================================

  _startLoop() {
    if (this.rafId) return;
    const tick = () => {
      this.rafId = null;
      if (this.alpha > 0.004 || (this.pointer.isDown && this.pointer.mode === 'drag-node')) {
        this._stepPhysics();
      }
      this._render();
      if (this.alpha > 0.004 || (this.pointer.isDown && this.pointer.mode === 'drag-node')) {
        this.rafId = window.requestAnimationFrame(tick);
      }
    };
    this.rafId = window.requestAnimationFrame(tick);
  }

  _stepPhysics() {
    const visibleNodes = this.nodes.filter((n) => this.isNodeVisible(n));
    const count = visibleNodes.length;
    if (count <= 1) {
      this.alpha *= 0.85;
      return;
    }

    const repulsionStrength = count > 60 ? 5200 : 7600;
    const springLength = count > 60 ? 132 : 154;
    const springK = 0.055;
    const centerGravity = 0.012;
    const damping = 0.76;

    // 1. Pairwise Coulomb repulsion
    for (let i = 0; i < count; i += 1) {
      const a = visibleNodes[i];
      for (let j = i + 1; j < count; j += 1) {
        const b = visibleNodes[j];
        let dx = b.x - a.x;
        let dy = b.y - a.y;
        let distSq = dx * dx + dy * dy;
        if (distSq < 4) {
          dx = (Math.random() - 0.5) * 2;
          dy = (Math.random() - 0.5) * 2;
          distSq = 4;
        }
        const minGap = a.radius + b.radius + 36;
        const dist = Math.sqrt(distSq);
        let force = (repulsionStrength * this.alpha) / distSq;
        if (dist < minGap) {
          force += (minGap - dist) * 0.22 * this.alpha;
        }
        const fx = (dx / dist) * force;
        const fy = (dy / dist) * force;

        if (!a.pinned) {
          a.vx -= fx;
          a.vy -= fy;
        }
        if (!b.pinned) {
          b.vx += fx;
          b.vy += fy;
        }
      }
    }

    // 2. Hooke spring attraction along visible edges
    for (const edge of this.edges) {
      if (!this.isEdgeVisible(edge)) continue;
      const s = this.nodeMap.get(edge.source);
      const t = this.nodeMap.get(edge.target);
      if (!s || !t) continue;

      const dx = t.x - s.x;
      const dy = t.y - s.y;
      const dist = Math.sqrt(dx * dx + dy * dy) || 1;
      const targetLen =
        s.id === this.activeNodeId || t.id === this.activeNodeId
          ? springLength * 0.96
          : springLength * 1.08;
      const displacement = dist - targetLen;
      const force = displacement * springK * this.alpha;
      const fx = (dx / dist) * force;
      const fy = (dy / dist) * force;

      if (!s.pinned) {
        s.vx += fx;
        s.vy += fy;
      }
      if (!t.pinned) {
        t.vx -= fx;
        t.vy -= fy;
      }
    }

    // 3. Soft gravity toward origin + velocity integration
    for (const n of visibleNodes) {
      if (n.pinned || n === this.pointer.draggedNode) {
        n.vx = 0;
        n.vy = 0;
        continue;
      }

      const grav = n.id === this.activeNodeId ? centerGravity * 2.8 : centerGravity;
      n.vx -= n.x * grav * this.alpha;
      n.vy -= n.y * grav * this.alpha;

      n.vx *= damping;
      n.vy *= damping;

      // Clamp max step velocity for stability
      const maxStep = 18;
      const speed = Math.hypot(n.vx, n.vy);
      if (speed > maxStep) {
        n.vx = (n.vx / speed) * maxStep;
        n.vy = (n.vy / speed) * maxStep;
      }

      n.x += n.vx;
      n.y += n.vy;
    }

    // Cool down smoothly so nodes settle completely with zero jitter
    if (!(this.pointer.isDown && this.pointer.mode === 'drag-node')) {
      this.alpha *= 0.958;
      if (this.alpha < 0.004) {
        this.alpha = 0;
      }
    }
  }

  // =========================================================================
  // Canvas Rendering
  // =========================================================================

  _render() {
    const ctx = this.ctx;
    const isLight = this.theme === 'light';

    ctx.save();
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.clearRect(0, 0, this.width, this.height);

    // Subtle studio dot grid background
    this._drawDotGrid(ctx, isLight);

    const visibleNodes = this.nodes.filter((n) => this.isNodeVisible(n));
    if (!visibleNodes.length) {
      ctx.fillStyle = isLight ? '#64748b' : '#94a3b8';
      ctx.font = '500 13px system-ui, -apple-system, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('Chưa có Node nào hiển thị trong bộ lọc hiện tại.', this.width / 2, this.height / 2);
      ctx.restore();
      return;
    }

    ctx.save();
    ctx.translate(this.offsetX, this.offsetY);
    ctx.scale(this.scale, this.scale);

    // Determine highlighted neighborhood if hovering a node
    const focusId = this.hoveredNode ? this.hoveredNode.id : this.activeNodeId;
    const connectedIds = new Set();
    if (focusId) {
      connectedIds.add(focusId);
      for (const e of this.edges) {
        if (!this.isEdgeVisible(e)) continue;
        if (e.source === focusId) connectedIds.add(e.target);
        if (e.target === focusId) connectedIds.add(e.source);
      }
    }

    // 1. Draw Edges + Directional Arrows + Relation Labels
    for (const edge of this.edges) {
      if (!this.isEdgeVisible(edge)) continue;
      const s = this.nodeMap.get(edge.source);
      const t = this.nodeMap.get(edge.target);
      if (!s || !t) continue;

      const isIncident =
        focusId && (edge.source === focusId || edge.target === focusId);
      this._drawEdge(ctx, s, t, edge.relation, isIncident, isLight);
    }

    // 2. Draw Nodes (active & hovered last so they sit cleanly on top)
    const orderedNodes = [...visibleNodes].sort((a, b) => {
      if (a.id === this.activeNodeId) return 1;
      if (b.id === this.activeNodeId) return -1;
      if (this.hoveredNode && a.id === this.hoveredNode.id) return 1;
      if (this.hoveredNode && b.id === this.hoveredNode.id) return -1;
      return 0;
    });

    for (const node of orderedNodes) {
      const isDimmed =
        Boolean(this.hoveredNode) && !connectedIds.has(node.id);
      this._drawNode(ctx, node, isDimmed, isLight);
    }

    ctx.restore();

    // Helpful banner when active filters hide all branches of a non-isolated node
    if (visibleNodes.length <= 1 && this.edges.length > 0 && this.hasActiveFilters()) {
      ctx.fillStyle = isLight ? '#64748b' : '#94a3b8';
      ctx.font = '500 12px system-ui, -apple-system, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(
        'Đang lọc ẩn các nhánh cạnh của Node này — Bấm "↺ Tất cả" trên thanh công cụ để hiện lại.',
        this.width / 2,
        Math.max(36, this.height - 44)
      );
    }

    ctx.restore();
  }

  _drawDotGrid(ctx, isLight) {
    const spacing = Math.max(22, Math.min(54, 34 * this.scale));
    const startX = ((this.offsetX % spacing) + spacing) % spacing;
    const startY = ((this.offsetY % spacing) + spacing) % spacing;

    ctx.fillStyle = isLight ? 'rgba(100, 116, 139, 0.16)' : 'rgba(148, 163, 184, 0.12)';
    for (let x = startX; x < this.width; x += spacing) {
      for (let y = startY; y < this.height; y += spacing) {
        ctx.fillRect(x, y, 1.35, 1.35);
      }
    }
  }

  _drawEdge(ctx, s, t, relation, isIncident, isLight) {
    const dx = t.x - s.x;
    const dy = t.y - s.y;
    const dist = Math.hypot(dx, dy);
    if (dist < s.radius + t.radius + 4) return;

    const ux = dx / dist;
    const uy = dy / dist;

    const startX = s.x + ux * (s.radius + 3);
    const startY = s.y + uy * (s.radius + 3);
    const endX = t.x - ux * (t.radius + 6);
    const endY = t.y - uy * (t.radius + 6);

    const relMeta = RELATION_STYLE[relation] || RELATION_STYLE.RELATED_TO;
    const strokeColor = isIncident
      ? relMeta.color
      : isLight
      ? 'rgba(100, 116, 139, 0.34)'
      : 'rgba(148, 163, 184, 0.28)';

    ctx.save();
    ctx.beginPath();
    ctx.moveTo(startX, startY);
    ctx.lineTo(endX, endY);
    ctx.strokeStyle = strokeColor;
    ctx.lineWidth = isIncident ? 2.1 : 1.25;
    if (relation === 'RELATED_TO' && !isIncident) {
      ctx.setLineDash([4, 4]);
    }
    ctx.stroke();
    ctx.setLineDash([]);

    // Directional Arrowhead at target outer ring
    const arrowLen = isIncident ? 8.5 : 6.8;
    const arrowAngle = Math.atan2(dy, dx);
    ctx.beginPath();
    ctx.moveTo(endX, endY);
    ctx.lineTo(
      endX - arrowLen * Math.cos(arrowAngle - Math.PI / 6.5),
      endY - arrowLen * Math.sin(arrowAngle - Math.PI / 6.5)
    );
    ctx.lineTo(
      endX - arrowLen * Math.cos(arrowAngle + Math.PI / 6.5),
      endY - arrowLen * Math.sin(arrowAngle + Math.PI / 6.5)
    );
    ctx.closePath();
    ctx.fillStyle = strokeColor;
    ctx.fill();

    // Subtle relation label when zoomed in or incident to active/hovered node
    const showLabel =
      (isIncident && this.scale >= 0.52 && dist > 82) ||
      (this.scale >= 0.92 && this._visibleEdgeSet.size <= 42 && dist > 102);

    if (showLabel) {
      const midX = (startX + endX) / 2;
      const midY = (startY + endY) / 2;
      const text = relMeta.label;

      ctx.font = '600 8.5px ui-monospace, SFMono-Regular, Consolas, monospace';
      const metrics = ctx.measureText(text);
      const padX = 5;
      const pillW = metrics.width + padX * 2;
      const pillH = 14;

      ctx.fillStyle = isLight ? 'rgba(248, 250, 252, 0.9)' : 'rgba(15, 18, 30, 0.86)';
      this._roundRect(ctx, midX - pillW / 2, midY - pillH / 2, pillW, pillH, 6);
      ctx.fill();

      ctx.strokeStyle = isIncident ? relMeta.color : isLight ? 'rgba(148,163,184,0.35)' : 'rgba(148,163,184,0.2)';
      ctx.lineWidth = 0.8;
      ctx.stroke();

      ctx.fillStyle = isIncident ? relMeta.color : isLight ? '#475569' : '#94a3b8';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(text, midX, midY + 0.5);
    }

    ctx.restore();
  }

  _drawNode(ctx, node, isDimmed, isLight) {
    const meta = getTypeMeta(node.type);
    const isCenter = node.id === this.activeNodeId;
    const isHovered = this.hoveredNode && this.hoveredNode.id === node.id;
    const r = node.radius;

    ctx.save();
    if (isDimmed) {
      ctx.globalAlpha = 0.34;
    }

    // Active center node outer halo ring
    if (isCenter) {
      ctx.beginPath();
      ctx.arc(node.x, node.y, r + 9, 0, Math.PI * 2);
      ctx.fillStyle = meta.bgSoft;
      ctx.fill();
      ctx.strokeStyle = meta.color;
      ctx.lineWidth = 1.6;
      ctx.setLineDash([5, 3.5]);
      ctx.stroke();
      ctx.setLineDash([]);
    }

    // Glowing ring shadow
    ctx.save();
    ctx.beginPath();
    ctx.arc(node.x, node.y, r + 2.2, 0, Math.PI * 2);
    ctx.shadowColor = meta.color;
    ctx.shadowBlur = isCenter || isHovered ? 18 : 10;
    ctx.fillStyle = meta.color;
    ctx.fill();
    ctx.restore();

    // Inner dark/light circular backing
    ctx.beginPath();
    ctx.arc(node.x, node.y, r - 0.8, 0, Math.PI * 2);
    ctx.fillStyle = isLight ? '#ffffff' : '#141827';
    ctx.fill();

    // Circular clipped thumbnail image (object-fit: cover crop)
    const imgEntry = this.imageCache.get(node._imgKey);
    ctx.save();
    ctx.beginPath();
    ctx.arc(node.x, node.y, r - 1.8, 0, Math.PI * 2);
    ctx.clip();

    if (imgEntry && imgEntry.loaded && imgEntry.img) {
      const img = imgEntry.img;
      const iw = img.naturalWidth || img.width || 100;
      const ih = img.naturalHeight || img.height || 100;
      const side = Math.min(iw, ih);
      const sx = (iw - side) / 2;
      const sy = (ih - side) / 2;
      const destSize = (r - 1.8) * 2;
      ctx.drawImage(
        img,
        sx,
        sy,
        side,
        side,
        node.x - destSize / 2,
        node.y - destSize / 2,
        destSize,
        destSize
      );
    } else {
      ctx.fillStyle = meta.bgSoft;
      ctx.fillRect(node.x - r, node.y - r, r * 2, r * 2);
      ctx.fillStyle = meta.color;
      ctx.font = `700 ${Math.round(r * 0.62)}px system-ui, sans-serif`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText((node.title || '?').slice(0, 2), node.x, node.y);
    }
    ctx.restore();

    // Crisp colored ring stroke around thumbnail
    ctx.beginPath();
    ctx.arc(node.x, node.y, r, 0, Math.PI * 2);
    ctx.strokeStyle = meta.color;
    ctx.lineWidth = isCenter ? 3.5 : isHovered ? 3.0 : 2.3;
    ctx.stroke();

    // Pin indicator dot if user dragged & pinned this node
    if (node.pinned) {
      ctx.beginPath();
      ctx.arc(node.x + r * 0.72, node.y - r * 0.72, 4, 0, Math.PI * 2);
      ctx.fillStyle = '#f8fafc';
      ctx.fill();
      ctx.strokeStyle = meta.color;
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }

    // Node Title Pill below circle
    if (this.scale >= 0.42 || isCenter || isHovered) {
      const label = String(node.title || node.id);
      const fontSize = isCenter ? 12.5 : 11;
      ctx.font = `${isCenter || isHovered ? '700' : '600'} ${fontSize}px system-ui, -apple-system, sans-serif`;
      const textWidth = ctx.measureText(label).width;
      const padX = 7;
      const pillW = textWidth + padX * 2;
      const pillH = isCenter ? 20 : 18;
      const pillX = node.x - pillW / 2;
      const pillY = node.y + r + (isCenter ? 11 : 6);

      ctx.fillStyle = isCenter
        ? meta.color
        : isLight
        ? 'rgba(255, 255, 255, 0.92)'
        : 'rgba(15, 19, 32, 0.88)';
      this._roundRect(ctx, pillX, pillY, pillW, pillH, 9);
      ctx.fill();

      if (!isCenter) {
        ctx.strokeStyle = isHovered
          ? meta.color
          : isLight
          ? 'rgba(148, 163, 184, 0.4)'
          : 'rgba(148, 163, 184, 0.22)';
        ctx.lineWidth = 1;
        ctx.stroke();
      }

      ctx.fillStyle = isCenter ? '#ffffff' : isLight ? '#0f172a' : '#f1f5f9';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(label, node.x, pillY + pillH / 2 + 0.5);
    }

    ctx.restore();
  }

  _roundRect(ctx, x, y, w, h, r) {
    const radius = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.arcTo(x + w, y, x + w, y + h, radius);
    ctx.arcTo(x + w, y + h, x, y + h, radius);
    ctx.arcTo(x, y + h, x, y, radius);
    ctx.arcTo(x, y, x + w, y, radius);
    ctx.closePath();
  }

  // =========================================================================
  // Coordinate Helpers & Pointer Interactions
  // =========================================================================

  _screenToWorld(sx, sy) {
    return {
      x: (sx - this.offsetX) / this.scale,
      y: (sy - this.offsetY) / this.scale,
    };
  }

  _findNodeAtScreen(sx, sy) {
    const world = this._screenToWorld(sx, sy);
    // Reverse order so top-rendered nodes hit first
    for (let i = this.nodes.length - 1; i >= 0; i -= 1) {
      const n = this.nodes[i];
      if (!this.isNodeVisible(n)) continue;
      const hitRadius = n.radius + 5;
      const dx = world.x - n.x;
      const dy = world.y - n.y;
      if (dx * dx + dy * dy <= hitRadius * hitRadius) {
        return n;
      }
    }
    return null;
  }

  _zoomAtPoint(factor, screenX, screenY) {
    const nextScale = Math.min(this.maxScale, Math.max(this.minScale, this.scale * factor));
    const ratio = nextScale / this.scale;
    this.offsetX = screenX - (screenX - this.offsetX) * ratio;
    this.offsetY = screenY - (screenY - this.offsetY) * ratio;
    this.scale = nextScale;
    this.requestRender();
  }

  _setupResizeObserver() {
    if (typeof ResizeObserver !== 'undefined' && this.canvas.parentElement) {
      this._resizeObserver = new ResizeObserver(() => this.resize());
      this._resizeObserver.observe(this.canvas.parentElement);
    } else {
      window.addEventListener('resize', () => this.resize());
    }
  }

  _bindEvents() {
    const getLocalCoords = (clientX, clientY) => {
      const rect = this.canvas.getBoundingClientRect();
      return {
        x: clientX - rect.left,
        y: clientY - rect.top,
      };
    };

    this.canvas.addEventListener('pointerdown', (evt) => {
      if (evt.button !== 0) return;
      const pt = getLocalCoords(evt.clientX, evt.clientY);
      const hit = this._findNodeAtScreen(pt.x, pt.y);

      this.pointer.isDown = true;
      this.pointer.startX = pt.x;
      this.pointer.startY = pt.y;
      this.pointer.lastX = pt.x;
      this.pointer.lastY = pt.y;
      this.pointer.totalMove = 0;

      if (hit) {
        this.pointer.mode = 'drag-node';
        this.pointer.draggedNode = hit;
        this.canvas.style.cursor = 'grabbing';
      } else {
        this.pointer.mode = 'pan';
        this.pointer.draggedNode = null;
        this.canvas.style.cursor = 'grabbing';
      }

      if (this.canvas.setPointerCapture) {
        try {
          this.canvas.setPointerCapture(evt.pointerId);
        } catch {
          // Ignore pointer capture failure
        }
      }
    });

    this.canvas.addEventListener('pointermove', (evt) => {
      const pt = getLocalCoords(evt.clientX, evt.clientY);

      if (this.pointer.isDown) {
        const dx = pt.x - this.pointer.lastX;
        const dy = pt.y - this.pointer.lastY;
        this.pointer.lastX = pt.x;
        this.pointer.lastY = pt.y;
        this.pointer.totalMove = Math.hypot(
          pt.x - this.pointer.startX,
          pt.y - this.pointer.startY
        );

        if (this.pointer.mode === 'drag-node' && this.pointer.draggedNode) {
          const world = this._screenToWorld(pt.x, pt.y);
          this.pointer.draggedNode.x = world.x;
          this.pointer.draggedNode.y = world.y;
          if (this.pointer.totalMove >= 5) {
            this.pointer.draggedNode.pinned = true;
            this.reheat(0.32);
          }
          if (this.onNodeHover) this.onNodeHover(null, 0, 0);
        } else if (this.pointer.mode === 'pan') {
          this.offsetX += dx;
          this.offsetY += dy;
          this.requestRender();
        }
        return;
      }

      // Hover detection
      const hit = this._findNodeAtScreen(pt.x, pt.y);
      if (hit !== this.hoveredNode) {
        this.hoveredNode = hit;
        this.canvas.style.cursor = hit ? 'pointer' : 'grab';
        this.requestRender();
      }
      if (this.onNodeHover) {
        this.onNodeHover(hit, evt.clientX, evt.clientY);
      }
    });

    const finishPointer = (evt) => {
      if (!this.pointer.isDown) return;
      const wasNodeMode = this.pointer.mode === 'drag-node';
      const targetNode = this.pointer.draggedNode;
      const distMoved = this.pointer.totalMove;

      this.pointer.isDown = false;
      this.pointer.mode = null;
      this.pointer.draggedNode = null;

      if (this.canvas.releasePointerCapture && evt && evt.pointerId !== undefined) {
        try {
          this.canvas.releasePointerCapture(evt.pointerId);
        } catch {
          // Ignore
        }
      }

      const pt = evt ? getLocalCoords(evt.clientX, evt.clientY) : { x: -1, y: -1 };
      const hit = this._findNodeAtScreen(pt.x, pt.y);
      this.canvas.style.cursor = hit ? 'pointer' : 'grab';

      // Distinguish click (< 5px drag distance) from dragging!
      if (wasNodeMode && targetNode && distMoved < 5) {
        if (this.onNodeClick) {
          this.onNodeClick(targetNode);
        }
      }
    };

    this.canvas.addEventListener('pointerup', finishPointer);
    this.canvas.addEventListener('pointercancel', finishPointer);

    this.canvas.addEventListener('pointerleave', () => {
      if (!this.pointer.isDown && this.hoveredNode) {
        this.hoveredNode = null;
        if (this.onNodeHover) this.onNodeHover(null, 0, 0);
        this.requestRender();
      }
    });

    // Double-click pinned node to unpin it (or empty canvas to fit view)
    this.canvas.addEventListener('dblclick', (evt) => {
      const pt = getLocalCoords(evt.clientX, evt.clientY);
      const hit = this._findNodeAtScreen(pt.x, pt.y);
      if (hit && hit.pinned) {
        hit.pinned = false;
        this.reheat(0.45);
      } else if (!hit) {
        this.fitToView();
      }
    });

    // Smooth cursor-centered mouse-wheel zoom
    this.canvas.addEventListener(
      'wheel',
      (evt) => {
        evt.preventDefault();
        const pt = getLocalCoords(evt.clientX, evt.clientY);
        const factor = evt.deltaY < 0 ? 1.12 : 1 / 1.12;
        this._zoomAtPoint(factor, pt.x, pt.y);
      },
      { passive: false }
    );
  }
}

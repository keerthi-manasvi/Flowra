import CanvasControls from './CanvasControls.jsx';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Background,
  MarkerType,
  ReactFlow,
  ReactFlowProvider,
  useEdgesState,
  useNodesInitialized,
  useNodesState,
  useReactFlow,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import ChatThreadNode, { CanvasContext } from './ChatThreadNode.jsx';
import { layout } from './layout.js';
import NodeDetailModal from './NodeDetailModal.jsx';
import { apiGet, apiPost, apiRequest } from './api.js';
import { AuthProvider, useAuth } from './AuthContext.jsx';
import ProtectedRoute from './ProtectedRoute.jsx';

const nodeTypes = { chatThread: ChatThreadNode };
const edgeOptions = { type: 'default', markerEnd: { type: MarkerType.ArrowClosed } };

const API_BASE = (import.meta.env.VITE_API_URL || '').replace(/\/+$/, '');
const apiUrl = (path) => `${API_BASE}${path.startsWith('/') ? path : `/${path}`}`;

async function request(method, url, body) {
  const res = await fetch(apiUrl(url), {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body && JSON.stringify(body),
  });
  if (!res.ok) {
    const { detail } = await res.json().catch(() => ({}));
    throw new Error(typeof detail === 'string' ? detail : res.statusText);
  }
  return res.json();
}
const post = (url, body) => request('POST', url, body);

function NewThread({ onStart }) {
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [collapsed, setCollapsed] = useState(false);
  const field = useRef(null);

  useEffect(() => {
    if (!field.current) return;
    field.current.style.height = 'auto'; // also shrinks it back after a send
    field.current.style.height = `${field.current.scrollHeight}px`;
  }, [text, collapsed]);

  const submit = async () => {
    const value = text.trim();
    if (!value || busy) return;
    setBusy(true);
    setError(null);
    try {
      await onStart(value);
      setText('');
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className={`start${collapsed ? ' is-collapsed' : ''}`} aria-label="Start a new conversation">
      <div className={`start-bar${collapsed ? ' start-bar-collapsed' : ''}`} id="new-thread-composer">
        {collapsed ? (
          <span>{busy ? 'Starting…' : text.trim() ? 'Draft saved' : 'New conversation'}</span>
        ) : (
          <textarea
            ref={field}
            rows={1}
            value={text}
            disabled={busy}
            placeholder="Start a new conversation..."
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                submit();
              }
            }}
          />
        )}
        <button
          type="button"
          className="start-toggle"
          aria-label={collapsed ? 'Expand new conversation bar' : 'Minimize new conversation bar'}
          aria-controls="new-thread-composer"
          aria-expanded={!collapsed}
          onClick={() => setCollapsed((value) => !value)}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            {collapsed
              ? <path d="M12 5v14m-7-7h14" />
              : <path d="M5 12h14" />}
          </svg>
        </button>
        {!collapsed && (
          <button type="button" className="primary" onClick={submit} disabled={busy || !text.trim()}>
            {busy ? 'Starting…' : 'Start'}
          </button>
        )}
      </div>
      {error && <p className="start-error" role="alert">{error}</p>}
    </section>
  );
}

function Canvas({ conversationId, onActivity }) {
  const [nodes, setNodes, onNodesChange] = useNodesState([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState([]);
  const { fitView, getViewport, setViewport } = useReactFlow();
  const wrap = useRef(null);
  const initialized = useNodesInitialized();
  const fitted = useRef(false);
  const [selectedId, setSelectedId] = useState(null);
  const [graphError, setGraphError] = useState('');
  const selected = nodes.find((n) => n.id === selectedId); // derived, so it never goes stale
  const onNodeClick = useCallback((e, n) => {
    if (!e.target.closest('button, input, textarea, summary, .pop') && !window.getSelection()?.toString()) setSelectedId(n.id);
  }, []);
  const focusNode = useCallback(
    (id) => {
      setSelectedId(null);
      fitView({ nodes: [{ id }], duration: 300, maxZoom: 1 });
    },
    [fitView],
  );

  // Refs hold the latest graph so concurrent async completions never merge into stale state.
  const nodesRef = useRef(nodes);
  const edgesRef = useRef(edges);
  const conversationRef = useRef(conversationId);
  nodesRef.current = nodes;
  edgesRef.current = edges;
  conversationRef.current = conversationId;

  const commit = useCallback(
    (res, anchorId, sourceConversationId) => {
      if (sourceConversationId !== conversationRef.current) return;
      const byId = new Map(nodesRef.current.map((n) => [n.id, n]));
      for (const n of res.nodes) {
        const prev = byId.get(n.id);
        if (!prev || n.id === res.thread_id) byId.set(n.id, { ...prev, ...n, position: prev?.position ?? n.position });
      }
      const edgeById = new Map(edgesRef.current.map((e) => [e.id, e]));
      for (const e of res.edges) edgeById.set(e.id, e);

      const nextEdges = [...edgeById.values()];
      const laidOut = layout([...byId.values()], nextEdges, anchorId);
      nodesRef.current = laidOut;
      edgesRef.current = nextEdges;
      setNodes(laidOut);
      setEdges(nextEdges);
    },
    [setNodes, setEdges],
  );

  const sendMessage = useCallback(
    (threadId, content) => apiPost(
      `/api/conversations/${conversationId}/threads/${threadId}/messages`,
      { content },
    ).then((r) => {
      commit(r, threadId, conversationId);
      onActivity();
    }),
    [commit, conversationId, onActivity],
  );
  const forkThread = useCallback(
    (parentId) => apiPost(
      `/api/conversations/${conversationId}/threads`,
      { parent_id: parentId },
    ).then((r) => {
      commit(r, parentId, conversationId);
      onActivity();
    }),
    [commit, conversationId, onActivity],
  );
  const startThread = useCallback(
    (content) => apiPost(
      `/api/conversations/${conversationId}/threads`,
      { content },
    ).then((r) => {
      commit(r, null, conversationId);
      onActivity();
    }),
    [commit, conversationId, onActivity],
  );
  const deleteThread = useCallback(
    async (threadId) => {
      const graph = await apiRequest(
        'DELETE',
        `/api/conversations/${conversationId}/threads/${threadId}`,
      );
      if (conversationRef.current !== conversationId) return;
      const previous = new Map(nodesRef.current.map((node) => [node.id, node]));
      const nextNodes = graph.nodes.map((node) => ({
        ...node,
        position: previous.get(node.id)?.position ?? node.position,
      }));
      const laidOut = layout(nextNodes, graph.edges, null);
      setNodes(laidOut);
      setEdges(graph.edges);
      nodesRef.current = laidOut;
      edgesRef.current = graph.edges;
      onActivity();
    },
    [conversationId, onActivity, setNodes, setEdges]
  );

  useEffect(() => {
    let active = true;
    setNodes([]);
    setEdges([]);
    nodesRef.current = [];
    edgesRef.current = [];
    setSelectedId(null);
    setGraphError('');
    fitted.current = false;
    if (!conversationId) return () => { active = false; };
    apiGet(`/api/conversations/${conversationId}`)
      .then((graph) => {
        if (!active || conversationRef.current !== conversationId) return;
        const laidOut = layout(graph.nodes, graph.edges, null);
        nodesRef.current = laidOut;
        edgesRef.current = graph.edges;
        setNodes(laidOut);
        setEdges(graph.edges);
      })
      .catch((error) => {
        if (active) setGraphError(error.message);
      });
    return () => { active = false; };
  }, [conversationId, setNodes, setEdges]);

  // Fit once on first load; later layouts never move the camera.
  useEffect(() => {
    if (initialized && nodes.length && !fitted.current) {
      fitted.current = true;
      fitView({ padding: 0.2, maxZoom: 1 });
    }
  }, [initialized, nodes.length, fitView]);

  // Figma-style zoom: Ctrl/Cmd+wheel and trackpad pinch, exponential, cursor-anchored, applied instantly once per frame.
  useEffect(() => {
    const el = wrap.current;
    let raf = 0, acc = 0, px = 0, py = 0, idle = 0;
    const flush = () => {
      raf = 0;
      const { x, y, zoom } = getViewport();
      const z = Math.min(2, Math.max(0.2, zoom * Math.exp(acc)));
      acc = 0;
      const r = el.getBoundingClientRect();
      const cx = px - r.left, cy = py - r.top, k = z / zoom;
      setViewport({ x: cx - (cx - x) * k, y: cy - (cy - y) * k, zoom: z });
    };
    const onWheel = (e) => {
      if (!e.ctrlKey && !e.metaKey) return; // plain wheel keeps panning / scrolling cards
      e.preventDefault();
      e.stopPropagation(); // capture phase: React Flow's slower d3 handler never sees it
      const d = Math.max(-100, Math.min(100, e.deltaMode === 1 ? e.deltaY * 33 : e.deltaY));
      acc -= d * (Math.abs(d) < 50 ? 0.012 : 0.004); // pinch sends small deltas, mouse notches send ~100
      px = e.clientX;
      py = e.clientY;
      el.classList.add('zooming');
      clearTimeout(idle);
      idle = setTimeout(() => el.classList.remove('zooming'), 150);
      raf ||= requestAnimationFrame(flush);
    };
    el.addEventListener('wheel', onWheel, { passive: false, capture: true });
    return () => {
      el.removeEventListener('wheel', onWheel, { capture: true });
      cancelAnimationFrame(raf);
      clearTimeout(idle);
    };
  }, [getViewport, setViewport]);

  const updateConstraint = useCallback(
    (threadId, method, path, body) => apiRequest(
      method,
      `/api/conversations/${conversationId}/threads/${threadId}/constraints${path}`,
      body,
    ).then((result) => {
      if (conversationRef.current === conversationId) onActivity();
      return result;
    }),
    [conversationId, onActivity],
  );
  const context = useMemo(
    () => ({ sendMessage, forkThread, deleteThread, updateConstraint, conversationId }),
    [sendMessage, forkThread, deleteThread, updateConstraint, conversationId],
  );

  return (
    <CanvasContext.Provider value={context}>
      <div className="canvas-shell">
        {conversationId && <NewThread onStart={startThread} />}
        {graphError && <p className="canvas-error" role="alert">{graphError}</p>}
        <div ref={wrap} className="canvas-viewport">
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            preventScrolling={false}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onNodeClick={onNodeClick}
            defaultEdgeOptions={edgeOptions}
            nodesDraggable={false}
            nodesConnectable={false}
            elementsSelectable={false}
            deleteKeyCode={null}
            minZoom={0.2}
            maxZoom={2}
            panOnScroll
            panOnScrollSpeed={1.5}
            onlyRenderVisibleElements
            zoomOnScroll={false}
            panOnDrag={[1, 2]}
            colorMode="system"
            proOptions={{ hideAttribution: true }}
          >
            <Background gap={24} />
          </ReactFlow>
        </div>
        <div className="canvas-controls-dock">
          <CanvasControls />
        </div>
        {!conversationId && <div className="canvas-empty">Choose a conversation or create a new chat.</div>}
        {selected && (
          <NodeDetailModal
            node={selected}
            onClose={() => setSelectedId(null)}
            onFork={forkThread}
            onSelect={focusNode}
          />
        )}
      </div>
    </CanvasContext.Provider>
  );
}

function ConversationWorkspace({ user }) {
  const { signOut: authSignOut } = useAuth();
  const [conversations, setConversations] = useState([]);
  const [activeId, setActiveId] = useState(null);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() =>
    window.matchMedia('(max-width: 700px)').matches,
  );
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const refreshConversations = useCallback(async () => {
    const result = await apiGet('/api/conversations');
    setConversations(result.conversations);
    return result.conversations;
  }, []);
  const noteActivity = useCallback(() => {
    refreshConversations().catch((e) => setError(e.message));
  }, [refreshConversations]);

  useEffect(() => {
    let active = true;
    apiGet('/api/conversations')
      .then(({ conversations: saved }) => {
        if (!active) return;
        setConversations(saved);
        if (saved.length) setActiveId(saved[0].id);
      })
      .catch((e) => {
        if (active) setError(e.message);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, []);

  const newConversation = async () => {
    setError('');
    try {
      const { id, title, created_at, updated_at } = await apiPost('/api/conversations');
      setConversations((items) => [{ id, title, created_at, updated_at }, ...items]);
      setActiveId(id);
      if (window.matchMedia('(max-width: 700px)').matches) setSidebarCollapsed(true);
    } catch (e) {
      setError(e.message);
    }
  };

  const renameConversation = async (conversation) => {
    const title = window.prompt('Rename conversation', conversation.title);
    if (title === null || !title.trim() || title.trim() === conversation.title) return;
    setError('');
    try {
      const { conversation: updated } = await apiRequest(
        'PATCH',
        `/api/conversations/${conversation.id}`,
        { title: title.trim() },
      );
      setConversations((items) => items.map((item) => item.id === updated.id ? updated : item));
    } catch (e) {
      setError(e.message);
    }
  };

  const removeConversation = async (conversation) => {
    if (!window.confirm(`Delete "${conversation.title}" and all its branches?`)) return;
    setError('');
    try {
      await apiRequest('DELETE', `/api/conversations/${conversation.id}`);
      const remaining = conversations.filter((item) => item.id !== conversation.id);
      setConversations(remaining);
      if (activeId === conversation.id) setActiveId(remaining[0]?.id ?? null);
    } catch (e) {
      setError(e.message);
    }
  };

  const signOut = async () => {
    try {
      await authSignOut();
    } catch (signOutError) {
      setError(signOutError.message);
    }
  };

  return (
    <div className={`workspace${sidebarCollapsed ? ' sidebar-collapsed' : ''}`}>
      {!sidebarCollapsed && (
        <button
          type="button"
          className="sidebar-backdrop"
          aria-label="Close sidebar"
          onClick={() => setSidebarCollapsed(true)}
        />
      )}
      <aside className="sidebar" id="workspace-sidebar" hidden={sidebarCollapsed}>
        <div className="sidebar-header">
          <strong>Flowra</strong>
          <div className="sidebar-header-actions">
            <button
              type="button"
              className="sidebar-toggle"
              aria-label="Collapse sidebar"
              aria-controls="workspace-sidebar"
              aria-expanded="true"
              onClick={() => setSidebarCollapsed(true)}
            >
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <rect x="3.5" y="4.5" width="17" height="15" rx="2" />
                <path d="M9 5v14m6-10-2.5 3L15 15" />
              </svg>
            </button>
          </div>
        </div>
        <button type="button" className="new-chat" onClick={newConversation}>＋ New chat</button>
        <div className="conversation-list" aria-label="Saved conversations">
          {loading && <p className="sidebar-hint">Loading conversations…</p>}
          {!loading && !conversations.length && <p className="sidebar-hint">Your saved chats will appear here.</p>}
          {conversations.map((conversation) => (
            <div
              className={`conversation-item${conversation.id === activeId ? ' active' : ''}`}
              key={conversation.id}
            >
              <button
                type="button"
                className="conversation-select"
                onClick={() => {
                  setActiveId(conversation.id);
                  if (window.matchMedia('(max-width: 700px)').matches) setSidebarCollapsed(true);
                }}
                title={conversation.title}
              >
                {conversation.title}
              </button>
              <details className="conversation-menu">
                <summary aria-label={`Actions for ${conversation.title}`}>⋯</summary>
                <div className="menu-list">
                  <button type="button" onClick={() => renameConversation(conversation)}>Rename</button>
                  <button type="button" onClick={() => removeConversation(conversation)}>Delete</button>
                </div>
              </details>
            </div>
          ))}
        </div>
        <div className="sidebar-footer">
          <span className="profile-email" title={user.email}>{user.email}</span>
          <button type="button" className="ghost" onClick={signOut}>Sign out</button>
        </div>
      </aside>
      <main className="workspace-main">
        {sidebarCollapsed && (
          <button
            type="button"
            className="sidebar-reopen"
            aria-label="Open sidebar"
            aria-controls="workspace-sidebar"
            aria-expanded="false"
            onClick={() => setSidebarCollapsed(false)}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <rect x="3.5" y="4.5" width="17" height="15" rx="2" />
              <path d="M9 5v14m6-10-2.5 3L15 15" />
            </svg>
          </button>
        )}
        {error && <p className="workspace-error" role="alert">{error}</p>}
        <ReactFlowProvider>
          <Canvas conversationId={activeId} onActivity={noteActivity} />
        </ReactFlowProvider>
      </main>
    </div>
  );
}

export default function App() {
  return (
    <AuthProvider>
      <ProtectedWorkspace />
    </AuthProvider>
  );
}

function ProtectedWorkspace() {
  const { user } = useAuth();
  return (
    <ProtectedRoute>
      <ConversationWorkspace user={user} />
    </ProtectedRoute>
  );
}
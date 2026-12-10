import * as React from "react";
import { Menu } from "lucide-react";
import { Link } from "react-router-dom";

import { AgentRawLog } from "@/components/agent/AgentRawLog";
import { AgentSidebar } from "@/components/agent/AgentSidebar";
import { getAgentMeta } from "@/services/agentService";
import type { AgentEngineMeta } from "@/types/agent";

export type AgentMetaState =
  | { status: "probing" }
  | { status: "online"; meta: AgentEngineMeta }
  | { status: "offline"; message: string };

// 进页拉一次 /agent/v1/meta 点亮徽标与框架信息块
function useAgentMeta(): AgentMetaState {
  const [state, setState] = React.useState<AgentMetaState>({ status: "probing" });

  React.useEffect(() => {
    let alive = true;
    getAgentMeta()
      .then((meta) => {
        if (alive) setState({ status: "online", meta });
      })
      .catch((error) => {
        if (alive) {
          setState({ status: "offline", message: (error as Error).message || "连接失败" });
        }
      });
    return () => {
      alive = false;
    };
  }, []);

  return state;
}

interface AgentHeaderProps {
  meta: AgentMetaState;
  rawOpen: boolean;
  onToggleRaw: () => void;
  sidebarOpen: boolean;
  onToggleSidebar: () => void;
  sidebarToggleRef: React.Ref<HTMLButtonElement>;
}

function AgentHeader({ meta, rawOpen, onToggleRaw, sidebarOpen, onToggleSidebar, sidebarToggleRef }: AgentHeaderProps) {
  const badgeName =
    meta.status === "online" ? meta.meta.framework : meta.status === "probing" ? "探测中" : "离线";

  return (
    <header className="agent-header">
      <div className="agent-brand">
        <button
          ref={sidebarToggleRef}
          type="button"
          className="agent-head-btn agent-sidebar-toggle"
          aria-label="会话与账户"
          aria-controls="agent-conversation-sidebar"
          aria-expanded={sidebarOpen}
          onClick={onToggleSidebar}
        >
          <Menu size={16} aria-hidden="true" />
        </button>
        <span className="agent-wordmark">{import.meta.env.VITE_APP_NAME}</span>
      </div>

      <div className="agent-header-center">
        <span className="agent-badge">
          <span className="agent-dot" data-status={meta.status} aria-hidden="true" />
          <span className="agent-badge-name">{badgeName}</span>
        </span>
        {meta.status === "online" ? (
          <span className="agent-badge-model">{meta.meta.model || "未配模型"}</span>
        ) : null}
        {meta.status === "offline" ? (
          <span className="agent-badge-err" title={meta.message}>
            连接失败
          </span>
        ) : null}
      </div>

      <div className="agent-header-right">
        <Link className="agent-head-btn" to="/knowledge-chat">
          知识问答
        </Link>
        <button
          type="button"
          className="agent-head-btn"
          data-on={rawOpen}
          onClick={onToggleRaw}
          aria-pressed={rawOpen}
        >
          <span className="agent-btn-glyph">{"{ }"}</span> 原始帧
        </button>
      </div>
    </header>
  );
}

interface AgentLayoutProps {
  children: React.ReactNode;
}

export function AgentLayout({ children }: AgentLayoutProps) {
  const [rawOpen, setRawOpen] = React.useState(false);
  const [sidebarOpen, setSidebarOpen] = React.useState(false);
  const sidebarToggleRef = React.useRef<HTMLButtonElement>(null);
  const meta = useAgentMeta();

  const closeSidebar = () => {
    setSidebarOpen(false);
    if (sidebarOpen) sidebarToggleRef.current?.focus();
  };

  return (
    <div className="agent-app" data-sidebar-open={sidebarOpen} onKeyDown={(event) => {
      if (sidebarOpen && event.key === "Escape" && !event.defaultPrevented) closeSidebar();
    }}>
      <AgentHeader
        meta={meta}
        rawOpen={rawOpen}
        onToggleRaw={() => {
          setSidebarOpen(false);
          setRawOpen((open) => !open);
        }}
        sidebarOpen={sidebarOpen}
        onToggleSidebar={() => {
          setRawOpen(false);
          setSidebarOpen((open) => !open);
        }}
        sidebarToggleRef={sidebarToggleRef}
      />
      <div className="agent-body">
        <AgentSidebar onSelectConversation={closeSidebar} />
        {sidebarOpen ? (
          <button
            type="button"
            className="agent-sidebar-backdrop"
            aria-label="收起会话栏"
            tabIndex={-1}
            onClick={closeSidebar}
          />
        ) : null}
        <main className="agent-main">{children}</main>
        {rawOpen ? <AgentRawLog onClose={() => setRawOpen(false)} /> : null}
      </div>
    </div>
  );
}

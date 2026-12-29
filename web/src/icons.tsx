import type { ReactNode } from "react";

interface IconProps {
  size?: number;
}

function Svg({ size = 16, children }: IconProps & { children: ReactNode }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}

export const BrandMark = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <path
      d="M6.5 5.5h11v3.2h-7.8v2.7h6.2v3.1h-6.2V19H6.5V5.5z"
      fill="currentColor"
    />
  </svg>
);

export const IconNewRun = () => (
  <Svg><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M8 10h8M8 14h5" /></Svg>
);

export const IconBolt = () => (
  <Svg><path d="M13 2 4.5 13H11l-1 9 8.5-11H12l1-9z" /></Svg>
);

export const IconTasks = () => (
  <Svg><rect x="4" y="4" width="16" height="16" rx="2" /><path d="M8 9h8M8 13h8M8 17h5" /></Svg>
);

export const IconShield = () => (
  <Svg><path d="M12 3 5 6v6c0 4.5 3 8 7 9 4-1 7-4.5 7-9V6l-7-3z" /><path d="m9.5 12 1.8 1.8L15 10" /></Svg>
);

export const IconMentor = () => (
  <Svg><path d="M21 15a2 2 0 0 1-2 2H8l-4 4V5a2 2 0 0 1 2-2h13a2 2 0 0 1 2 2z" /></Svg>
);

export const IconCode = () => (
  <Svg><path d="m9 18-6-6 6-6M15 6l6 6-6 6" /></Svg>
);

export const IconMemory = () => (
  <Svg><ellipse cx="12" cy="5" rx="8" ry="3" /><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5" /><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3" /></Svg>
);

export const IconMoon = () => (
  <Svg size={15}><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" /></Svg>
);

export const IconWorkspace = () => (
  <Svg size={15}><rect x="3" y="4" width="18" height="14" rx="2" /><path d="M8 21h8M12 18v3" /></Svg>
);

export const IconChevronRight = () => (
  <Svg size={14}><path d="m9 18 6-6-6-6" /></Svg>
);

export const IconPlus = () => (
  <Svg size={14}><path d="M12 5v14M5 12h14" /></Svg>
);

export const IconArrowRight = () => (
  <Svg size={14}><path d="M5 12h14M13 6l6 6-6 6" /></Svg>
);

export const IconTerminal = () => (
  <Svg size={14}><path d="m5 8 4 4-4 4M11 16h8" /></Svg>
);

export const IconBook = () => (
  <Svg size={14}><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v16H6.5A2.5 2.5 0 0 0 4 21.5z" /><path d="M6.5 19H20" /></Svg>
);

export const IconRepo = () => (
  <Svg size={14}><rect x="4" y="4" width="16" height="16" rx="2" /><path d="M9 8h6M9 12h6M9 16h3" /></Svg>
);

export const IconPlan = () => (
  <Svg size={14}><path d="M4 7h10M4 12h16M4 17h12" /></Svg>
);

export const IconScrutiny = () => (
  <Svg size={14}><path d="M4 8V6a2 2 0 0 1 2-2h2M16 4h2a2 2 0 0 1 2 2v2M20 16v2a2 2 0 0 1-2 2h-2M8 20H6a2 2 0 0 1-2-2v-2" /><circle cx="12" cy="12" r="2.5" /></Svg>
);

export const IconEye = () => (
  <Svg size={16}><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z" /><circle cx="12" cy="12" r="3" /></Svg>
);

export const IconSearch = () => (
  <Svg size={16}><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></Svg>
);

export const IconClock = () => (
  <Svg size={16}><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></Svg>
);

export const IconList = () => (
  <Svg size={16}><path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01" /></Svg>
);

export const IconFileText = () => (
  <Svg size={16}><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><path d="M14 2v6h6M8 13h8M8 17h6" /></Svg>
);

export const IconLock = ({ size = 16 }: IconProps = {}) => (
  <Svg size={size}><rect x="4" y="11" width="16" height="10" rx="2" /><path d="M8 11V7a4 4 0 0 1 8 0v4" /></Svg>
);

export const IconAlert = ({ size = 16 }: IconProps = {}) => (
  <Svg size={size}><path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" /><path d="M12 9v4M12 17h.01" /></Svg>
);

export const IconCheck = ({ size = 16 }: IconProps = {}) => (
  <Svg size={size}><path d="m5 12 5 5L20 7" /></Svg>
);

export function WorkflowIcon({ workflow }: { workflow: string }) {
  if (workflow === "rulebook") return <IconBook />;
  if (workflow === "plan") return <IconPlan />;
  if (workflow === "scrutiny") return <IconScrutiny />;
  if (workflow === "opensource") return <IconCode />;
  if (workflow === "mentor") return <IconMentor />;
  return <IconRepo />;
}

const STATUS_LABELS: Record<string, string> = {
  succeeded: "Succeeded",
  running: "Running",
  queued: "Queued",
  failed: "Failed",
  interrupted: "Interrupted",
};

export function StatusBadge({ status, label }: { status: string; label?: string }) {
  const text = label ?? STATUS_LABELS[status] ?? status;
  const isOk =
    status === "succeeded" ||
    status === "done" ||
    status === "active" ||
    status === "ok" ||
    status === "strong" ||
    status === "valid" ||
    status === "complete";
  const isErr =
    status === "failed" ||
    status === "interrupted" ||
    status === "needs_work" ||
    status === "invalid" ||
    status === "infeasible" ||
    status === "error";
  const isRun =
    status === "running" ||
    status === "queued" ||
    status === "doing" ||
    status === "partial" ||
    status === "warning" ||
    status === "needs_revision";
  return (
    <span className={`badge status-chip ${status}`}>
      {isOk && (
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="m5 12 5 5L20 7" />
        </svg>
      )}
      {isRun && (
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M12 3a9 9 0 1 0 9 9" />
        </svg>
      )}
      {isErr && (
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M18 6 6 18M6 6l12 12" />
        </svg>
      )}
      <span>{text}</span>
    </span>
  );
}

export function ProjectSetupDiagram() {
  return (
    <svg width="240" height="96" viewBox="0 0 240 96" fill="none" aria-hidden="true">
      <path d="M52 48h46c14 0 16-24 30-24h42" stroke="var(--accent)" strokeOpacity="0.65" strokeWidth="1.5" />
      <path d="M52 48h46c14 0 16 24 30 24h42" stroke="var(--accent)" strokeOpacity="0.65" strokeWidth="1.5" />
      <circle cx="94" cy="48" r="3.5" fill="var(--accent)" />

      <rect x="20" y="32" width="32" height="32" rx="8" fill="var(--accent)" />
      <path d="m30 43 4.5 4.5L30 52M37 52h5" stroke="#ffffff" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />

      <rect x="172" y="8" width="34" height="32" rx="8" fill="var(--surface)" stroke="var(--guide-border)" strokeWidth="1.25" />
      <path d="M181 19h16M181 24h16M181 29h10" stroke="var(--accent)" strokeOpacity="0.6" strokeWidth="1.6" strokeLinecap="round" />

      <rect x="172" y="56" width="34" height="32" rx="8" fill="var(--surface)" stroke="var(--guide-border)" strokeWidth="1.25" />
      <path d="m182 72 4.5 4.5L196 67" stroke="var(--accent)" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

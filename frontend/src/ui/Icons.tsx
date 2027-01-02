import type { ReactNode } from "react";

// Line icons from the design (24-unit grid, stroke = currentColor).
const I = ({ children, size = 18, sw = 1.8 }: { children: ReactNode; size?: number; sw?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={sw}
       strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{children}</svg>
);
type P = { size?: number };

export const Icon = {
  home: (p: P) => <I {...p}><path d="M3 11l9-7 9 7" /><path d="M5 10v10h14V10" /></I>,
  browse: (p: P) => <I {...p}><rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" /><rect x="3" y="14" width="7" height="7" rx="1.5" /><rect x="14" y="14" width="7" height="7" rx="1.5" /></I>,
  product: (p: P) => <I {...p}><path d="M21 8l-9-5-9 5 9 5 9-5z" /><path d="M3 8v8l9 5 9-5V8" /><path d="M12 13v8" /></I>,
  glossary: (p: P) => <I {...p}><path d="M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3V4z" /><path d="M9 8h6M9 12h6" /></I>,
  report: (p: P) => <I {...p}><path d="M4 20V10M10 20V4M16 20v-7M21 20H3" /></I>,
  quality: (p: P) => <I {...p}><path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6l8-3z" /><path d="M9 12l2 2 4-4" /></I>,
  plug: (p: P) => <I {...p}><path d="M9 2v6M15 2v6M6 8h12v4a6 6 0 0 1-12 0V8z" /><path d="M12 18v4" /></I>,
  scans: (p: P) => <I {...p}><path d="M21 12a9 9 0 1 1-3-6.7L21 8" /><path d="M21 3v5h-5" /></I>,
  services: (p: P) => <I {...p}><rect x="2" y="5" width="20" height="6" rx="3" /><circle cx="16" cy="8" r="1.5" /><rect x="2" y="13" width="20" height="6" rx="3" /><circle cx="8" cy="16" r="1.5" /></I>,
  settings: (p: P) => <I {...p}><circle cx="12" cy="12" r="3" /><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9L7 7M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1" /></I>,
  search: (p: P) => <I sw={2} {...p}><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></I>,
  bell: (p: P) => <I {...p}><path d="M6 8a6 6 0 0 1 12 0c0 7 3 8 3 8H3s3-1 3-8" /><path d="M10 20a2 2 0 0 0 4 0" /></I>,
  chevron: (p: P) => <I sw={2} {...p}><path d="M6 9l6 6 6-6" /></I>,
  chevronLeft: (p: P) => <I sw={2} {...p}><path d="M15 6l-6 6 6 6" /></I>,
  chevronRight: (p: P) => <I sw={2} {...p}><path d="M9 6l6 6-6 6" /></I>,
  trash: (p: P) => <I {...p}><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" /></I>,
  globe: (p: P) => <I {...p}><circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18" /></I>,
  table: (p: P) => <I {...p}><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M3 10h18M9 10v10" /></I>,
  check: (p: P) => <I sw={3} {...p}><path d="M5 12l5 5L20 7" /></I>,
  plus: (p: P) => <I sw={2.4} {...p}><path d="M12 5v14M5 12h14" /></I>,
  close: (p: P) => <I sw={2.2} {...p}><path d="M6 6l12 12M18 6L6 18" /></I>,
  more: ({ size = 16 }: P) => <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8" /><circle cx="12" cy="12" r="1.8" /><circle cx="19" cy="12" r="1.8" /></svg>,
  lock: (p: P) => <I sw={2} {...p}><rect x="4" y="11" width="16" height="10" rx="2" /><path d="M8 11V7a4 4 0 0 1 8 0v4" /></I>,
  bolt: (p: P) => <I sw={2} {...p}><path d="M13 2L4 14h7l-1 8 9-12h-7l1-8z" /></I>,
  swap: (p: P) => <I {...p}><path d="M7 7h11l-3-3M17 17H6l3 3" /></I>,
  discover: (p: P) => <I {...p}><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5M8 11h6M11 8v6" /></I>,
  sparkle: (p: P) => <I {...p}><path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z" /><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z" /></I>,
  graph: (p: P) => <I {...p}><circle cx="5" cy="6" r="2.5" /><circle cx="19" cy="6" r="2.5" /><circle cx="12" cy="18" r="2.5" /><path d="M7.5 6h9M6.3 8.2l4.4 7.6M17.7 8.2l-4.4 7.6" /></I>,
  logout: (p: P) => <I {...p}><path d="M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3" /><path d="M10 17l-5-5 5-5M5 12h11" /></I>,
  keyboard: (p: P) => <I {...p}><rect x="2" y="6" width="20" height="12" rx="2" /><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 14h10" /></I>,
  domains: (p: P) => <I {...p}><circle cx="7" cy="7" r="4" /><circle cx="17" cy="9" r="3" /><circle cx="10" cy="17" r="4" /></I>,
  admin: (p: P) => <I {...p}><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12" /><circle cx="16" cy="6" r="2" /><circle cx="10" cy="12" r="2" /><circle cx="18" cy="18" r="2" /></I>,
  playbook: (p: P) => <I {...p}><path d="M4 5a2 2 0 0 1 2-2h12v16H6a2 2 0 0 0-2 2V5z" /><path d="M4 19a2 2 0 0 1 2-2h12" /><path d="M9 7l2 2 3-3" /></I>,
  brush: (p: P) => <I {...p}><path d="M14 4l6 6-8 8-6-6 8-8z" /><path d="M6 12l-2 6 6-2" /></I>,
  mail: (p: P) => <I {...p}><rect x="3" y="5" width="18" height="14" rx="2" /><path d="M3 7l9 6 9-6" /></I>,
  clock: (p: P) => <I {...p}><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></I>,
  key: (p: P) => <I {...p}><circle cx="8" cy="15" r="4" /><path d="M11 12l9-9M17 6l3 3M14 9l2 2" /></I>,
  coin: (p: P) => <I {...p}><circle cx="12" cy="12" r="9" /><path d="M15 9h-4a2 2 0 0 0 0 4h2a2 2 0 0 1 0 4H9M12 6v2M12 16v2" /></I>,
  pulse: (p: P) => <I {...p}><path d="M3 12h4l3-7 4 14 3-7h4" /></I>,
  filter: (p: P) => <I {...p}><path d="M4 6h16M7 12h10M10 18h4" /></I>,
  flow: (p: P) => <I {...p}><path d="M3 7h11a3 3 0 0 1 0 6H8a3 3 0 0 0 0 6h13" /><path d="M18 16l3 3-3 3" /></I>,
  chat: (p: P) => <I {...p}><path d="M4 5h16v11H9l-5 4V5z" /><path d="M8 10h8M8 13h5" /></I>,
  user: (p: P) => <I {...p}><circle cx="12" cy="8" r="4" /><path d="M4 21c1-4 4-6 8-6s7 2 8 6" /></I>,
  edit: (p: P) => <I {...p}><path d="M4 20h4L19 9l-4-4L4 16v4z" /><path d="M13.5 6.5l4 4" /></I>,
  seal: (p: P) => <I {...p}><path d="M12 2.5l2.3 1.7 2.8-.2.9 2.7 2.3 1.6-.9 2.7.9 2.7-2.3 1.6-.9 2.7-2.8-.2L12 21.5l-2.3-1.7-2.8.2-.9-2.7L3.7 15.7l.9-2.7-.9-2.7 2.3-1.6.9-2.7 2.8.2z" /><path d="M8.8 12l2.2 2.2 4.2-4.4" /></I>,
  warn: (p: P) => <I {...p}><path d="M12 3.5L2.5 20h19z" /><path d="M12 10v4.5M12 17.2v.3" /></I>,
  download: (p: P) => <I {...p}><path d="M12 4v11M7 10l5 5 5-5" /><path d="M4 19h16" /></I>,
  external: (p: P) => <I {...p}><path d="M14 4h6v6M20 4l-9 9" /><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" /></I>,
  copy: (p: P) => <I {...p}><rect x="8" y="8" width="12" height="12" rx="2" /><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" /></I>,
  history: (p: P) => <I {...p}><path d="M3 12a9 9 0 1 0 3-6.7L3 8" /><path d="M3 3v5h5M12 7v5l3 2" /></I>,
  people: (p: P) => <I {...p}><circle cx="9" cy="8.5" r="3.2" /><path d="M3.5 19.5c.6-3.2 2.8-5 5.5-5s4.9 1.8 5.5 5" /><circle cx="16.8" cy="9.5" r="2.4" /><path d="M15.6 14.6c2.3.2 4.1 1.8 4.6 4.9" /></I>,
};

/** The database mark in the sidebar logo. */
export const Logo = () => (
  <div className="grid h-8 w-8 place-items-center rounded-lg bg-accent">
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#222A37" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <ellipse cx="12" cy="6" rx="8" ry="3" /><path d="M4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6" /><path d="M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6" />
    </svg>
  </div>
);

// Dev-only ambient declarations for local `tsc --noEmit --allowJs --checkJs`
// checks on src/essay_writer/install/dsh_plugin/assets/{host.mjs,client.cjs}.
// Never packaged into production wheels (carried in sdist via `graft tools`).

interface DshFsStats {
  isFile(): boolean;
  isSymbolicLink(): boolean;
  ino: number;
  dev: number;
  mtimeMs: number;
  size: number;
}

interface DshFileHandle {
  stat(): Promise<DshFsStats>;
  read(
    buffer: Uint8Array,
    offset: number,
    length: number,
    position: number | null,
  ): Promise<{ bytesRead: number; buffer: Uint8Array }>;
  close(): Promise<void>;
}

declare module "node:fs" {
  export const constants: {
    O_RDONLY: number;
    O_NOFOLLOW?: number;
    O_NONBLOCK?: number;
  };
}

declare module "node:fs/promises" {
  export function lstat(path: string): Promise<DshFsStats>;
  export function open(path: string, flags: number): Promise<DshFileHandle>;
  export function realpath(path: string): Promise<string>;
}

declare module "node:path" {
  export function resolve(...paths: string[]): string;
}

declare module "node:url" {
  export function fileURLToPath(url: string | URL): string;
}

declare const process: {
  readonly platform: string;
};

interface DshFetchRouteConfig {
  path: string;
  methods: string[];
  requestBody?: "buffered" | "stream";
  fetch: (request: Request) => Promise<Response> | Response;
}

interface DshToolExecutionContext {
  signal?: AbortSignal;
}

interface DshToolRegistration {
  execute?: (args: Record<string, unknown>, context?: DshToolExecutionContext) => Promise<unknown>;
  call?: (args: Record<string, unknown>, context?: DshToolExecutionContext) => Promise<unknown>;
}

interface DshToolsService {
  registrations?: {
    get?(name: string): DshToolRegistration | undefined;
  };
  get?(name: string): DshToolRegistration | undefined;
}

interface DshDesktopFilesService {
  canOpen?(): boolean;
  open(
    request: { path: string; action?: string; application?: string },
    signal?: AbortSignal,
  ): Promise<{ opened: boolean }>;
}

interface DshHostContext {
  connection: {
    fetch: {
      register(config: DshFetchRouteConfig): (() => void) | void;
    };
  };
  tools?: DshToolsService;
  desktopFiles?: DshDesktopFilesService;
  get?(name: string): unknown;
  on?(event: string, listener: () => void): (() => void) | void;
}

interface DshTextContent {
  type: "text";
  text: string;
}

interface DshNormalizedToolResult {
  content: DshTextContent[];
  structuredContent?: Record<string, unknown>;
  isError: boolean;
}

interface DshSessionPromptPayload {
  requestId: string;
  sessionId: string;
  mode: "queue" | "immediate";
  content: DshTextContent[];
  clientTimeZone: string;
}

interface DshRemoteService {
  session?: {
    prompt?: (payload: DshSessionPromptPayload) => Promise<unknown>;
  };
}

interface DshSidebarRightTabGuideItem {
  id: string;
  order: number;
  title: () => string;
  description: () => string;
  icon: (props?: Record<string, unknown>) => unknown;
}

interface DshSidebarRightTabsService {
  register(config: {
    id: string;
    kind: string;
    keepMounted?: boolean;
    title: () => string;
    guide?: DshSidebarRightTabGuideItem[];
  }): (() => void) | void;
}

interface DshSlotsService {
  inject(name: string, factory: () => unknown): (() => void) | void;
  register(
    config: { name: string; key: string },
    component: (props?: DshSlotProps) => unknown,
  ): (() => void) | void;
}

interface DshChatState {
  sessionId?: string | null;
  activeSessionId?: string | null;
  messages?: unknown[];
  toolResults?: unknown[];
  toolCalls?: unknown[];
  nodes?: Map<unknown, unknown> | unknown[] | { values(): Iterable<unknown> | readonly unknown[] };
  legacy?: {
    nodes?: unknown[];
  };
}

interface DshTabInfo {
  tab?: {
    id?: string;
    visible?: boolean;
  };
}

interface DshSlotProps {
  sessionId?: string | null;
  useChat?: <T = DshChatState>(selector?: (state: DshChatState) => T) => T | null | undefined;
  useTabInfo?: () => DshTabInfo | null | undefined;
}

interface DshClientContext {
  version?: string;
  appVersion?: string;
  hostVersion?: string;
  connection?: {
    version?: string;
  };
  remote?: DshRemoteService;
  sidebarRightTabs?: DshSidebarRightTabsService;
  slots?: DshSlotsService;
  inject(
    services: string[],
    callback: (ctx: DshClientContext) => (() => void) | void,
  ): (() => void) | void;
}

interface DshModuleLoader {
  load(spec: {
    id: string;
    factory: (requireFn: (id: string) => unknown) => unknown;
  }): void;
}

interface Window {
  __ModuleLoader__?: DshModuleLoader;
}

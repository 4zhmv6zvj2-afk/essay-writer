// Dev-only ambient declarations for local `tsc --noEmit --allowJs --checkJs`
// checks on src/essay_writer/install/dsh_plugin/assets/{host.mjs,client.cjs,launcher.mjs}.
// Never packaged into production wheels (carried in sdist via `graft tools`).

interface DshFsStats {
  isFile(): boolean;
  isDirectory(): boolean;
  isSymbolicLink(): boolean;
  ino: number;
  dev: number;
  uid: number;
  nlink: number;
  mode: number;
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
  write(
    buffer: Uint8Array | string,
    offset?: number,
    length?: number,
    position?: number | null,
  ): Promise<{ bytesWritten: number; buffer: Uint8Array }>;
  writeFile(data: Uint8Array | string, options?: { encoding?: string }): Promise<void>;
  chmod(mode: number): Promise<void>;
  close(): Promise<void>;
}

declare module "node:fs" {
  export const constants: {
    O_RDONLY: number;
    O_WRONLY: number;
    O_RDWR: number;
    O_CREAT: number;
    O_EXCL: number;
    O_APPEND: number;
    O_TRUNC: number;
    O_NOFOLLOW?: number;
    O_NONBLOCK?: number;
    X_OK: number;
    F_OK: number;
  };
  export const realpathSync: {
    (path: string): string;
    native?: (path: string) => string;
  };
}

declare module "node:fs/promises" {
  export function access(path: string, mode?: number): Promise<void>;
  export function chmod(path: string, mode: number): Promise<void>;
  export function lstat(path: string): Promise<DshFsStats>;
  export function mkdir(
    path: string,
    options?: { recursive?: boolean; mode?: number },
  ): Promise<string | undefined>;
  export function open(path: string, flags: number | string, mode?: number): Promise<DshFileHandle>;
  export function readdir(path: string): Promise<string[]>;
  export function readFile(path: string, encoding: "utf8"): Promise<string>;
  export function readFile(path: string): Promise<Uint8Array>;
  export function realpath(path: string): Promise<string>;
  export function rename(oldPath: string, newPath: string): Promise<void>;
  export function rm(path: string, options?: { recursive?: boolean; force?: boolean }): Promise<void>;
  export function stat(path: string): Promise<DshFsStats>;
  export function unlink(path: string): Promise<void>;
}

declare module "node:path" {
  export const sep: string;
  export function dirname(p: string): string;
  export function isAbsolute(p: string): boolean;
  export function join(...paths: string[]): string;
  export function normalize(p: string): string;
  export function resolve(...paths: string[]): string;
  export const win32: {
    dirname(p: string): string;
    isAbsolute(p: string): boolean;
    normalize(p: string): string;
  };
}

declare module "node:os" {
  export function homedir(): string;
  export function tmpdir(): string;
}

declare module "node:crypto" {
  export interface DshHash {
    update(data: Uint8Array | string): DshHash;
    digest(encoding: "hex"): string;
  }
  export function createHash(algorithm: string): DshHash;
  export function randomBytes(size: number): { toString(encoding: "hex"): string };
}

declare module "node:child_process" {
  export interface DshReadableStream {
    setEncoding?(encoding: string): void;
    on(event: "data", listener: (chunk: Uint8Array | string) => void): void;
  }
  export interface DshChildProcess {
    stdout?: DshReadableStream | null;
    stderr?: DshReadableStream | null;
    killed?: boolean;
    kill(signal?: string | number): boolean;
    on(event: "error", listener: (err: Error) => void): void;
    on(
      event: "close",
      listener: (code: number | null, signal: string | null) => void,
    ): void;
  }
  export interface DshSpawnOptions {
    cwd?: string;
    env?: Record<string, string | undefined>;
    shell?: boolean;
    stdio?: "inherit" | "pipe" | "ignore" | Array<"inherit" | "pipe" | "ignore">;
    windowsHide?: boolean;
  }
  export function spawn(
    command: string,
    args: string[],
    options?: DshSpawnOptions,
  ): DshChildProcess;
}

declare module "node:url" {
  export function fileURLToPath(url: string | URL): string;
}

declare const process: {
  readonly platform: string;
  readonly arch: string;
  readonly pid: number;
  readonly execPath: string;
  readonly argv: string[];
  readonly env: Record<string, string | undefined>;
  readonly stderr: {
    write(chunk: string): boolean;
  };
  readonly stdout: {
    write(chunk: string): boolean;
  };
  getuid?: () => number;
  kill(pid: number, signal?: string | number): boolean;
  on(event: string, listener: (...args: unknown[]) => void): void;
  off(event: string, listener: (...args: unknown[]) => void): void;
  exit(code?: number): never;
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

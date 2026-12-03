import codexInstaller from './installCodex.py?raw';

/**
 * 6-Client One-Click MCP Installer Generators.
 * Supports Claude Code, Codex, Gemini CLI, Antigravity, CC Switch, and Cursor
 * with inline token mode, env-var mode, macOS/Linux & Windows PowerShell, and optional gitnexus-remote bundling.
 */

export type McpClientId =
  | 'claude'
  | 'codex'
  | 'gemini'
  | 'antigravity'
  | 'ccswitch'
  | 'cursor';

export type McpTokenMode = 'inline' | 'env';
export type McpOsMode = 'unix' | 'ps';
export type CcSwitchApp = 'claude' | 'codex' | 'gemini';

export interface McpEndpoint {
  name: string;
  url: string;
}

export interface McpInstallOptions {
  memberName: string;
  token: string;
  baseUrl: string;
  memberCode: boolean;
  memberProd: boolean;
  memberAdmin?: boolean;
  includeGitnexus: boolean;
  tokenMode: McpTokenMode;
  os: McpOsMode;
  client: McpClientId;
  ccsApps: CcSwitchApp[];
}

export interface McpClientInstallPayload {
  client: McpClientId;
  clientLabel: string;
  primaryTitle: string;
  primaryBadge: string;
  primaryCode: string;
  secondaryTitle: string;
  configPath: string;
  secondaryCode: string;
  verify: string;
}

export const MCP_CLIENTS: ReadonlyArray<{ id: McpClientId; label: string }> = [
  { id: 'claude', label: 'Claude Code' },
  { id: 'codex', label: 'Codex' },
  { id: 'gemini', label: 'Gemini CLI' },
  { id: 'antigravity', label: 'Antigravity' },
  { id: 'ccswitch', label: 'CC Switch' },
  { id: 'cursor', label: 'Cursor' },
];

export const CCSWITCH_APPS: ReadonlyArray<{ id: CcSwitchApp; label: string }> = [
  { id: 'claude', label: 'Claude Code' },
  { id: 'codex', label: 'Codex' },
  { id: 'gemini', label: 'Gemini' },
];

export function toBase64Utf8(input: string): string {
  const bytes = new TextEncoder().encode(input);
  let binary = '';
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary);
}

export function cleanBaseUrl(raw: string, fallbackOrigin = ''): string {
  const cleaned = raw.trim().replace(/\/+$/, '');
  if (cleaned) return cleaned;
  const fallback = fallbackOrigin.trim().replace(/\/+$/, '');
  return fallback || 'https://elk-mcp.example.com';
}

export interface McpBaseUrlCheck {
  isNonPublic: boolean;
  warning: string;
}

export function inspectMcpBaseUrl(raw: string): McpBaseUrlCheck {
  const cleaned = raw.trim().replace(/\/+$/, '');
  if (!cleaned) {
    return {
      isNonPublic: true,
      warning: '请输入对外可访问的宿主机 IP 或域名，否则成员端无法连接。',
    };
  }
  try {
    const parsed = new URL(cleaned);
    const host = parsed.hostname.toLowerCase().replace(/^\[|\]$/g, '');
    if (
      !host ||
      host === 'localhost' ||
      host.endsWith('.localhost') ||
      host === '::1' ||
      host === '::' ||
      host === '0.0.0.0' ||
      host.startsWith('127.') ||
      host.startsWith('169.254.')
    ) {
      return {
        isNonPublic: true,
        warning:
          '当前地址为本机回环或不可路由地址（localhost / 127.0.0.1），发给其他成员设备将无法连接，请改为宿主机 IP 或域名。',
      };
    }
    if (/^172\.17\.\d+\.\d+$/.test(host)) {
      return {
        isNonPublic: false,
        warning:
          '当前地址属于 Docker 默认网桥段（172.17.x.x），请确认这是宿主机对外 IP，切勿使用容器内部 IP。',
      };
    }
    if (host === 'elk-mcp.example.com' || host.endsWith('.example.com')) {
      return {
        isNonPublic: true,
        warning: '当前为示例占位域名，请修改为实际的宿主机 IP 或域名。',
      };
    }
  } catch {
    return {
      isNonPublic: true,
      warning: 'MCP 服务地址格式无效，请填写如 http://192.168.1.10:8765 或 https://域名。',
    };
  }
  return { isNonPublic: false, warning: '' };
}

export function pickDefaultMcpBaseUrl(
  serverMcpBaseUrl: string,
  windowOrigin = '',
): string {
  const serverCleaned = serverMcpBaseUrl.trim().replace(/\/+$/, '');
  if (serverCleaned && !inspectMcpBaseUrl(serverCleaned).isNonPublic) {
    return serverCleaned;
  }
  const originCleaned = windowOrigin.trim().replace(/\/+$/, '');
  if (originCleaned && !inspectMcpBaseUrl(originCleaned).isNonPublic) {
    return originCleaned;
  }
  return cleanBaseUrl(serverCleaned || originCleaned, originCleaned);
}

export function formatMemberPermsSummary(
  code: boolean,
  prod: boolean,
  admin?: boolean,
): string {
  const perms: string[] = [];
  if (code) perms.push('code');
  if (prod) perms.push('prod');
  if (admin) perms.push('admin');
  return perms.length > 0 ? perms.join(' · ') : '只读日志';
}

export function authHeaderValue(
  token: string,
  tokenMode: McpTokenMode,
  client: McpClientId,
): string {
  if (tokenMode === 'inline') {
    return `Bearer ${token}`;
  }
  if (client === 'cursor') {
    return 'Bearer ${env:ELK_MCP_TOKEN}';
  }
  return 'Bearer ${ELK_MCP_TOKEN}';
}

export function makeEndpoints(
  baseUrl: string,
  includeGitnexus: boolean,
  memberCode: boolean,
): McpEndpoint[] {
  const base = cleanBaseUrl(baseUrl);
  const endpoints: McpEndpoint[] = [{ name: 'elk', url: `${base}/mcp` }];
  if (includeGitnexus && memberCode) {
    endpoints.push({ name: 'gitnexus-remote', url: `${base}/gitnexus/mcp` });
  }
  return endpoints;
}

export function buildEnvSetupCommand(token: string, os: McpOsMode): string {
  if (os === 'ps') {
    return `setx ELK_MCP_TOKEN "${token}"`;
  }
  return `echo 'export ELK_MCP_TOKEN="${token}"' >> ~/.zshrc && source ~/.zshrc`;
}

export function buildCcSwitchLink(opts: McpInstallOptions): string {
  const endpoints = makeEndpoints(opts.baseUrl, opts.includeGitnexus, opts.memberCode);
  const auth = authHeaderValue(opts.token, opts.tokenMode, 'ccswitch');
  const servers: Record<string, { type: string; url: string; headers: { Authorization: string } }> = {};
  for (const ep of endpoints) {
    servers[ep.name] = {
      type: 'http',
      url: ep.url,
      headers: { Authorization: auth },
    };
  }
  const b64 = toBase64Utf8(JSON.stringify({ mcpServers: servers }));
  const apps = (opts.ccsApps.length > 0 ? opts.ccsApps : ['claude', 'codex', 'gemini']).join(',');
  return `ccswitch://v1/import?resource=mcp&apps=${encodeURIComponent(apps)}&config=${encodeURIComponent(b64)}`;
}

function buildPythonMergeCmd(
  filePath: string,
  payload: Record<string, unknown>,
  os: McpOsMode,
): string {
  const b64 = toBase64Utf8(JSON.stringify(payload));
  const py =
    `import base64,json,os;p=os.path.expanduser("${filePath}");` +
    `os.makedirs(os.path.dirname(p),exist_ok=True);` +
    `d=json.load(open(p,encoding="utf-8")) if os.path.exists(p) else {};` +
    `d.setdefault("mcpServers",{}).update(json.loads(base64.b64decode("${b64}")));` +
    `open(p,"w",encoding="utf-8").write(json.dumps(d,indent=2,ensure_ascii=False)+"\\n");` +
    `print("OK ->",p)`;
  return os === 'ps' ? `python -c '${py}'` : `python3 -c '${py}'`;
}

export function generateClientPayload(opts: McpInstallOptions): McpClientInstallPayload {
  const endpoints = makeEndpoints(opts.baseUrl, opts.includeGitnexus, opts.memberCode);
  const auth = authHeaderValue(opts.token, opts.tokenMode, opts.client);

  if (opts.client === 'claude') {
    const cmds = endpoints
      .map(
        (ep) =>
          `claude mcp add --transport http -s user ${ep.name} ${ep.url} --header 'Authorization: ${auth}'`,
      )
      .join('\n');
    const mcpServers: Record<string, unknown> = {};
    for (const ep of endpoints) {
      mcpServers[ep.name] = {
        type: 'http',
        url: ep.url,
        headers: { Authorization: auth },
      };
    }
    return {
      client: 'claude',
      clientLabel: 'Claude Code',
      primaryTitle: '一键终端安装命令（Claude Code）',
      primaryBadge: 'CLI 直装',
      primaryCode: cmds,
      secondaryTitle: '或手动合并到 .mcp.json / ~/.claude.json',
      configPath: '~/.claude.json  或项目根目录 .mcp.json',
      secondaryCode: JSON.stringify({ mcpServers }, null, 2),
      verify: '安装后运行 claude mcp list，确认状态显示 ✔ Connected。',
    };
  }

  if (opts.client === 'codex') {
    const tomlBlocks = endpoints
      .map((ep) => {
        if (opts.tokenMode === 'env') {
          return `[mcp_servers.${ep.name}]\nurl = ${JSON.stringify(ep.url)}\nbearer_token_env_var = "ELK_MCP_TOKEN"`;
        }
        return `[mcp_servers.${ep.name}]\nurl = ${JSON.stringify(ep.url)}\nhttp_headers = { Authorization = ${JSON.stringify(`Bearer ${opts.token}`)} }`;
      })
      .join('\n\n');
    const script = toBase64Utf8(codexInstaller);
    const payload = toBase64Utf8(JSON.stringify({ names: endpoints.map(ep => ep.name), toml: tomlBlocks }));
    const python = opts.os === 'ps' ? 'python' : 'python3';
    const cmd = `${python} -c 'import base64,sys;exec(base64.b64decode(sys.argv.pop(1)))' ${script} ${payload}`;
    return {
      client: 'codex',
      clientLabel: 'Codex',
      primaryTitle: '一键写入 ~/.codex/config.toml 命令（Codex）',
      primaryBadge: '自动更新',
      primaryCode: cmd,
      secondaryTitle: '或手动粘贴到 ~/.codex/config.toml',
      configPath:
        opts.os === 'ps' ? '%USERPROFILE%\\.codex\\config.toml' : '~/.codex/config.toml',
      secondaryCode: tomlBlocks,
      verify: '写入后重启 Codex 或运行 codex mcp list 确认已加载。',
    };
  }

  if (opts.client === 'gemini') {
    const cmds = endpoints
      .map(
        (ep) =>
          `gemini mcp add --transport http ${ep.name} ${ep.url} --header 'Authorization: ${auth}'`,
      )
      .join('\n');
    const mcpServers: Record<string, unknown> = {};
    for (const ep of endpoints) {
      mcpServers[ep.name] = {
        httpUrl: ep.url,
        headers: { Authorization: auth },
      };
    }
    return {
      client: 'gemini',
      clientLabel: 'Gemini CLI',
      primaryTitle: '一键终端安装命令（Gemini CLI）',
      primaryBadge: 'CLI 直装',
      primaryCode: cmds,
      secondaryTitle: '或手动合并到 ~/.gemini/settings.json',
      configPath:
        opts.os === 'ps' ? '%USERPROFILE%\\.gemini\\settings.json' : '~/.gemini/settings.json',
      secondaryCode: JSON.stringify({ mcpServers }, null, 2),
      verify: '安装后在 Gemini CLI 中输入 /mcp 查看已连接的工具列表。',
    };
  }

  if (opts.client === 'antigravity') {
    const mcpServers: Record<string, unknown> = {};
    for (const ep of endpoints) {
      mcpServers[ep.name] = {
        url: ep.url,
        headers: { Authorization: auth },
      };
    }
    return {
      client: 'antigravity',
      clientLabel: 'Antigravity',
      primaryTitle: '一键安全合并到 Antigravity（不覆盖已有 MCP）',
      primaryBadge: '推荐',
      primaryCode: buildPythonMergeCmd(
        '~/.gemini/config/mcp_config.json',
        mcpServers,
        opts.os,
      ),
      secondaryTitle: '或手动粘贴到 ~/.gemini/config/mcp_config.json',
      configPath:
        opts.os === 'ps'
          ? '%USERPROFILE%\\.gemini\\config\\mcp_config.json'
          : '~/.gemini/config/mcp_config.json',
      secondaryCode: JSON.stringify({ mcpServers }, null, 2),
      verify: '写入后在 Antigravity 右上角「... → MCP Servers」刷新即可看到 elk 工具。',
    };
  }

  if (opts.client === 'ccswitch') {
    const link = buildCcSwitchLink(opts);
    const mcpServers: Record<string, unknown> = {};
    for (const ep of endpoints) {
      mcpServers[ep.name] = {
        type: 'http',
        url: ep.url,
        headers: { Authorization: auth },
      };
    }
    return {
      client: 'ccswitch',
      clientLabel: 'CC Switch',
      primaryTitle: 'CC Switch 一键导入协议链接（Deep Link）',
      primaryBadge: '多端同步',
      primaryCode: link,
      secondaryTitle: '或在 CC Switch → MCP 手动粘贴 JSON',
      configPath: 'CC Switch → MCP → 新增（类型选 http）',
      secondaryCode: JSON.stringify({ mcpServers }, null, 2),
      verify: '在浏览器或终端打开该链接即可拉起 CC Switch 确认导入并一键分发到已选客户端。',
    };
  }

  // cursor
  const cursorAuth = authHeaderValue(opts.token, opts.tokenMode, 'cursor');
  const mcpServers: Record<string, unknown> = {};
  for (const ep of endpoints) {
    mcpServers[ep.name] = {
      url: ep.url,
      headers: { Authorization: cursorAuth },
    };
  }
  return {
    client: 'cursor',
    clientLabel: 'Cursor',
    primaryTitle: '一键安全合并到 Cursor（不覆盖已有 MCP）',
    primaryBadge: '自动合并',
    primaryCode: buildPythonMergeCmd('~/.cursor/mcp.json', mcpServers, opts.os),
    secondaryTitle: '或手动粘贴到 ~/.cursor/mcp.json',
    configPath:
      opts.os === 'ps' ? '%USERPROFILE%\\.cursor\\mcp.json' : '~/.cursor/mcp.json',
    secondaryCode: JSON.stringify({ mcpServers }, null, 2),
    verify: '写入后在 Cursor Settings → MCP 中确认 elk 为绿色在线状态。',
  };
}

export function buildMemberHandoffText(opts: McpInstallOptions): string {
  const data = generateClientPayload(opts);
  const perms = formatMemberPermsSummary(
    opts.memberCode,
    opts.memberProd,
    opts.memberAdmin,
  );
  const osLabel = opts.os === 'ps' ? 'Windows PowerShell' : 'macOS / Linux';
  const parts: string[] = [
    `【ELK MCP 接入指引 - ${opts.memberName}】`,
    `权限：${perms}`,
    `客户端：${data.clientLabel}（${osLabel}）`,
    `凭据模式：${opts.tokenMode === 'env' ? '环境变量（ELK_MCP_TOKEN）' : '开箱即用（含明文 Token）'}`,
    '',
  ];

  if (opts.tokenMode === 'env') {
    parts.push(
      '1) 先设置环境变量：',
      buildEnvSetupCommand(opts.token, opts.os),
      '',
      `2) ${data.primaryTitle}：`,
      data.primaryCode,
      '',
    );
  } else {
    parts.push(`1) ${data.primaryTitle}：`, data.primaryCode, '');
  }

  parts.push(`验证方式：${data.verify}`);
  parts.push('提示：以上配置包含你的个人访问密钥，请勿分享或提交到 Git 仓库。');
  return parts.join('\n');
}

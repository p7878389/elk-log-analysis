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
    const b64Toml = toBase64Utf8(`\n${tomlBlocks}\n`);
    const py =
      `import base64,os;p=os.path.expanduser("~/.codex/config.toml");` +
      `os.makedirs(os.path.dirname(p),exist_ok=True);` +
      `open(p,"a",encoding="utf-8").write(base64.b64decode("${b64Toml}").decode());` +
      `print("OK ->",p)`;
    const cmd = opts.os === 'ps' ? `python -c '${py}'` : `python3 -c '${py}'`;
    return {
      client: 'codex',
      clientLabel: 'Codex',
      primaryTitle: '一键写入 ~/.codex/config.toml 命令（Codex）',
      primaryBadge: '自动追加',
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

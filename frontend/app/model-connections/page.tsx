"use client";

import { CheckCircle2, KeyRound, RefreshCcw, Trash2, XCircle } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { api, ModelConnection, ModelConnectionTestResult, ProviderType } from "@/lib/api";

type ProviderPreset = {
  key: string;
  providerType: ProviderType;
  label: string;
  baseUrl: string;
  models: string[];
};

const providerPresets: ProviderPreset[] = [
  {
    key: "openai",
    providerType: "openai",
    label: "OpenAI",
    baseUrl: "https://api.openai.com/v1",
    models: ["gpt-5.5", "gpt-5.5-pro", "gpt-5.4", "gpt-5.4-pro", "gpt-5.4-mini", "gpt-5.4-nano", "gpt-5.2", "gpt-5.2-chat-latest", "gpt-5.2-pro"]
  },
  {
    key: "deepseek",
    providerType: "deepseek",
    label: "DeepSeek",
    baseUrl: "https://api.deepseek.com",
    models: ["deepseek-v4-pro", "deepseek-v4-flash", "deepseek-chat", "deepseek-reasoner"]
  },
  {
    key: "qwen_dashscope",
    providerType: "qwen_dashscope",
    label: "通义千问 / DashScope",
    baseUrl: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    models: ["qwen3.7-max", "qwen3.7-plus", "qwen3.6-flash", "qwen3-coder-plus", "qwen-plus", "qwen-long"]
  },
  {
    key: "moonshot",
    providerType: "moonshot",
    label: "Moonshot / Kimi",
    baseUrl: "https://api.moonshot.cn/v1",
    models: ["kimi-k2.7-code", "kimi-k2.7-code-highspeed", "kimi-k2.6", "kimi-latest"]
  },
  {
    key: "zhipu",
    providerType: "zhipu",
    label: "智谱 GLM",
    baseUrl: "https://api.z.ai/api/paas/v4",
    models: ["glm-5.2", "glm-4.7", "glm-4.6", "glm-4.5", "glm-4.5-air"]
  },
  {
    key: "anthropic",
    providerType: "anthropic",
    label: "Anthropic Claude",
    baseUrl: "https://api.anthropic.com/v1",
    models: ["claude-fable-5", "claude-opus-4-8", "claude-sonnet-4-6", "claude-haiku-4-5"]
  }
];

export default function ModelConnectionsPage() {
  const [connections, setConnections] = useState<ModelConnection[]>([]);
  const [providerKey, setProviderKey] = useState(providerPresets[0].key);
  const [apiKey, setApiKey] = useState("");
  const [defaultModelId, setDefaultModelId] = useState(providerPresets[0].models[0]);
  const [testResult, setTestResult] = useState<ModelConnectionTestResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [testing, setTesting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const provider = useMemo(
    () => providerPresets.find((item) => item.key === providerKey) ?? providerPresets[0],
    [providerKey]
  );
  const modelOptions = useMemo(() => {
    const discovered = testResult?.ok ? testResult.models : [];
    return Array.from(new Set([...(discovered ?? []), ...provider.models])).filter(Boolean);
  }, [provider.models, testResult]);

  async function loadConnections() {
    setConnections(await api.listModelConnections());
  }

  useEffect(() => {
    loadConnections().catch(() => setConnections([]));
  }, []);

  useEffect(() => {
    setTestResult(null);
    setDefaultModelId(provider.models[0] ?? "");
  }, [provider.key]);

  useEffect(() => {
    if (apiKey.trim().length < 8) {
      setTestResult(null);
      return;
    }
    const timer = window.setTimeout(() => {
      setTesting(true);
      api.testModelConnection({
        provider_type: provider.providerType,
        base_url: provider.baseUrl,
        api_key: apiKey.trim()
      })
        .then((result) => {
          setTestResult(result);
          if (result.models[0]) setDefaultModelId(result.models[0]);
        })
        .catch(() => setTestResult(null))
        .finally(() => setTesting(false));
    }, 700);
    return () => window.clearTimeout(timer);
  }, [apiKey, provider]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="min-h-screen bg-[#f2f4f7]">
      <header className="border-b border-line bg-white">
        <div className="mx-auto flex max-w-[1180px] items-center justify-between px-5 py-4">
          <div>
            <h1 className="text-xl font-semibold text-ink">模型连接</h1>
            <p className="text-sm text-slate-600">只需要选择供应商、选择模型型号、填写 API Key。</p>
          </div>
          <Link className="focus-ring border border-line bg-white px-3 py-2 text-sm" href="/">
            返回工作台
          </Link>
        </div>
      </header>

      <section className="mx-auto grid max-w-[1180px] grid-cols-1 gap-4 px-5 py-5 lg:grid-cols-[390px_1fr]">
        <section className="border border-line bg-panel">
          <div className="flex items-center gap-2 border-b border-line px-4 py-3 text-sm font-semibold">
            <KeyRound size={18} />
            配置 API Key
          </div>
          <div className="space-y-4 p-4">
            <label className="block text-sm font-medium">
              模型供应商
              <select
                className="focus-ring mt-1 w-full border border-line bg-white p-2"
                value={providerKey}
                onChange={(event) => setProviderKey(event.target.value)}
              >
                {providerPresets.map((preset) => (
                  <option key={preset.key} value={preset.key}>
                    {preset.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="block text-sm font-medium">
              模型型号
              <select
                className="focus-ring mt-1 w-full border border-line bg-white p-2"
                value={defaultModelId}
                onChange={(event) => setDefaultModelId(event.target.value)}
              >
                {modelOptions.map((model) => (
                  <option key={model} value={model}>
                    {model}
                  </option>
                ))}
              </select>
              <span className="mt-1 block text-xs text-slate-500">
                {testing ? "正在自动获取该供应商可用模型..." : "系统会自动填充接口地址并尝试获取模型列表。"}
              </span>
            </label>

            <label className="block text-sm font-medium">
              API Key
              <input
                className="focus-ring mt-1 w-full border border-line bg-white p-2"
                type="password"
                value={apiKey}
                onChange={(event) => setApiKey(event.target.value)}
                placeholder="粘贴供应商 API Key"
              />
            </label>

            {testResult ? (
              <div className={`border p-3 text-sm ${testResult.ok ? "border-green-200 bg-green-50 text-green-800" : "border-red-200 bg-red-50 text-red-800"}`}>
                <div className="flex items-center gap-2 font-medium">
                  {testResult.ok ? <CheckCircle2 size={16} /> : <XCircle size={16} />}
                  {testResult.ok ? `已自动获取 ${testResult.models.length} 个模型` : `自动获取失败：${testResult.error_code ?? testResult.status}，可继续保存所选推荐模型`}
                </div>
              </div>
            ) : null}

            <button
              className="focus-ring inline-flex w-full items-center justify-center gap-2 bg-ink px-3 py-2 text-sm font-medium text-white disabled:opacity-50"
              disabled={busy || !apiKey.trim() || !defaultModelId}
              onClick={() =>
                run(async () => {
                  await api.createModelConnection({
                    display_name: provider.label,
                    provider_type: provider.providerType,
                    base_url: provider.baseUrl,
                    api_key: apiKey.trim(),
                    is_temporary: false,
                    default_model_id: defaultModelId
                  });
                  setApiKey("");
                  setTestResult(null);
                  await loadConnections();
                })
              }
            >
              <CheckCircle2 size={15} />
              保存 API Key
            </button>

            {error ? <div className="border border-red-200 bg-red-50 p-3 text-sm text-red-700">{error}</div> : null}
          </div>
        </section>

        <section className="border border-line bg-panel">
          <div className="border-b border-line px-4 py-3 text-sm font-semibold">已保存 API</div>
          <div className="space-y-3 p-4">
            {connections.length ? (
              connections.map((connection) => (
                <article key={connection.id} className="border border-line bg-white p-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="font-semibold">{connection.display_name}</div>
                      <div className="mt-1 text-xs text-slate-500">
                        默认模型：{connection.default_model_id ?? "未设置"} · Key ****{connection.key_last_four}
                      </div>
                    </div>
                    <div className="flex gap-2">
                      <button
                        className="focus-ring inline-flex items-center gap-2 border border-line px-3 py-2 text-sm disabled:opacity-50"
                        disabled={busy}
                        onClick={() => run(async () => {
                          await api.refreshModelConnection(connection.id);
                          await loadConnections();
                        })}
                      >
                        <RefreshCcw size={15} />
                        刷新模型
                      </button>
                      <button
                        className="focus-ring inline-flex items-center gap-2 border border-red-200 px-3 py-2 text-sm text-red-700 disabled:opacity-50"
                        disabled={busy}
                        onClick={() => run(async () => {
                          await api.deleteModelConnection(connection.id);
                          await loadConnections();
                        })}
                      >
                        <Trash2 size={15} />
                        删除
                      </button>
                    </div>
                  </div>
                  <div className="mt-3 grid grid-cols-3 gap-2 text-sm">
                    <Metric label="供应商" value={providerLabel(connection.provider_type)} />
                    <Metric label="状态" value={connection.status} />
                    <Metric label="模型数" value={String(connection.models.length)} />
                  </div>
                  <div className="mt-3 flex flex-wrap gap-2">
                    {connection.models.slice(0, 16).map((model) => (
                      <span key={model.id} className="border border-line bg-panel px-2 py-1 text-xs">
                        {model.display_name}
                      </span>
                    ))}
                  </div>
                </article>
              ))
            ) : (
              <div className="border border-line bg-white p-4 text-sm text-slate-500">
                暂无 API Key。保存后，工作台会只从这里选择模型阵容。
              </div>
            )}
          </div>
        </section>
      </section>
    </main>
  );
}

function providerLabel(providerType: string) {
  return providerPresets.find((item) => item.providerType === providerType)?.label ?? providerType;
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="border border-line bg-panel p-2">
      <div className="text-xs text-slate-500">{label}</div>
      <div className="mt-1 truncate font-medium">{value}</div>
    </div>
  );
}

"""Provider profiles. Only the selected endpoint's credentials are loaded."""
import base64
import ctypes as ct
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

HOME = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
SETTINGS = HOME / "data/llm_settings.json"
PROTOCOLS = ("openai_compat", "anthropic_native", "gemini_native", "ollama_native")
MODES = ("快速复盘", "专家深度调参", "复飞对比归因")
REGISTRY = {}


def register(name, url="", models="", protocol=PROTOCOLS[0]):
    REGISTRY[name] = dict(url=url, models=models.split(), protocol=protocol)


register("offline")
register("DeepSeek", "https://api.deepseek.com/v1", "deepseek-reasoner deepseek-chat")
register("OpenAI", "https://api.openai.com/v1", "gpt-5 gpt-4.1 o3 o4-mini gpt-4o")
register("Gemini", "https://generativelanguage.googleapis.com/v1beta", "gemini-2.5-pro gemini-2.5-flash", PROTOCOLS[2])
register("Gemini-OpenAI", REGISTRY["Gemini"]["url"]+"/openai", "gemini-2.5-pro gemini-2.5-flash")
register("Claude", "https://api.anthropic.com/v1", "claude-sonnet-4-5 claude-opus-4-1 claude-3-7-sonnet-latest", PROTOCOLS[1])
for region, domain in [("", "cn"), ("-Intl", "ai")]:
    register("Kimi"+region, "https://api.moonshot."+domain+"/v1", "kimi-k2.5 kimi-k2-thinking moonshot-v1-128k")
register("Qwen", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-max qwen-plus qwq-plus qwen3-235b-a22b")
register("GLM", "https://open.bigmodel.cn/api/paas/v4", "glm-5 glm-4-plus glm-4.7-flash")
register("豆包", "https://ark.cn-beijing.volces.com/api/v3")
register("MiniMax", "https://api.minimaxi.com/v1", "MiniMax-M1 MiniMax-Text-01")
register("Grok", "https://api.x.ai/v1", "grok-4 grok-3 grok-3-mini")
register("SiliconFlow", "https://api.siliconflow.cn/v1", "deepseek-ai/DeepSeek-V3 Qwen/Qwen3-32B")
register("OpenRouter", "https://openrouter.ai/api/v1", "openai/gpt-4.1")
register("Groq", "https://api.groq.com/openai/v1", "llama-3.3-70b-versatile")
register("Ollama", "http://127.0.0.1:11434/v1", "", PROTOCOLS[3])
register("LM Studio", "http://127.0.0.1:1234/v1")
register("Custom")


class Blob(ct.Structure):
    _fields_ = [("size", ct.c_uint32), ("data", ct.c_void_p)]


def protect(data, decrypt=False):
    if os.name != "nt":
        raise ValueError("此系统不保存密钥，请使用环境变量")
    buffer = ct.create_string_buffer(data)
    source = Blob(len(data), ct.addressof(buffer))
    dest = Blob()
    fn = getattr(ct.windll.crypt32, "CryptUnprotectData" if decrypt else "CryptProtectData")
    if not fn(ct.byref(source), None, None, None, None, 1, ct.byref(dest)):
        raise ValueError("Windows 用户密钥保护失败，请重新配置")
    try:
        return ct.string_at(dest.data, dest.size)
    finally:
        ct.windll.kernel32.LocalFree(ct.c_void_p(dest.data))


def profiles():
    try:
        doc=json.loads(SETTINGS.read_text(encoding="utf8"))
    except FileNotFoundError:
        return {"active_provider":"offline","profiles":{}}
    if not isinstance(doc,dict):
        raise ValueError("模型设置格式错误")
    if "profiles" not in doc:
        name=doc.get("provider","offline")
        return {"active_provider":name,"profiles":{name:doc}}
    if not isinstance(doc["profiles"],dict):
        raise ValueError("模型档案不完整")
    return doc


def load(provider=None):
    try:
        doc=profiles()
    except (OSError,ValueError):
        doc={"profiles":{}}
    name=provider or doc.get("active_provider","offline")
    if name not in REGISTRY:
        name="offline"
    preset=REGISTRY[name]
    cfg=dict(provider=name,url=preset["url"],protocol=preset["protocol"],
             model=next(iter(preset["models"]),""),timeout=90,temperature=.2,
             mode=MODES[0],proxy="",headers={},key="",advanced=False,readonly=name!="offline",stream=False)
    raw=doc["profiles"].get(name,{})
    if name!="offline" and isinstance(raw,dict):
        cfg.update({k:raw[k] for k in cfg if k in raw and k not in ("key","headers","proxy","provider")})
        if raw.get("sealed"):
            try:
                secret=json.loads(protect(base64.b64decode(raw["sealed"]),True))
                for k in ("key","headers","proxy"):
                    cfg[k]=secret[k]
            except Exception:
                return load("offline")
    return cfg


def save(cfg):
    effective(cfg)
    data=dict(cfg)
    name=data.pop("provider")
    secret={k:data.pop(k) for k in ("key","headers","proxy")}
    if any(secret.values()):
        data["sealed"]=base64.b64encode(protect(json.dumps(secret).encode())).decode()
    doc=profiles()
    doc["active_provider"]=name
    doc["profiles"][name]=data
    SETTINGS.parent.mkdir(parents=True,exist_ok=True)
    tmp=SETTINGS.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc,ensure_ascii=False,indent=2),encoding="utf8")
    tmp.replace(SETTINGS)


def effective(cfg):
    cfg = dict(cfg)
    provider = cfg["provider"]
    if provider == "offline":
        return cfg
    u = urlsplit(cfg["url"])
    local = u.hostname in ("localhost", "127.0.0.1", "::1")
    if (not u.hostname or u.username is not None or u.query or u.fragment or "\\" in cfg["url"]
            or (u.scheme != "https" and not (local and u.scheme == "http"))):
        raise ValueError("仅支持 HTTPS 或本机 HTTP。地址不能包含密钥、账号或查询串。")
    if not cfg.get("isolated") and (cfg["url"].rstrip("/") == REGISTRY[provider]["url"] or provider == "Custom"):
        env = provider.upper().replace("-", "_").replace(" ", "_").replace("豆包", "ARK")
        cfg["key"] = os.getenv("FLIGHTREVIEW_"+env+"_API_KEY") or cfg["key"]
    if not isinstance(cfg["headers"],dict) or any(
        not isinstance(k,str) or not isinstance(v,str) or "\n" in k+v or "\r" in k+v
        or k.lower() in ("host","content-length","transfer-encoding","connection") for k,v in cfg["headers"].items()):
        raise ValueError("请求头应为 JSON 字符串键值对")
    if cfg["protocol"] not in PROTOCOLS or not (1 if cfg.get("diagnosis") else 3) <= cfg["timeout"] <= 300 or not 0 <= cfg["temperature"] <= 2:
        raise ValueError("请核对协议、超时（3–300 秒）与温度（0–2）")
    return cfg


def flags(parser):
    parser.add_argument("--provider", type=str.lower, choices=[p.lower() for p in REGISTRY])
    parser.add_argument("--ai-model")
    parser.add_argument("--ai-mode", choices=(*MODES,"quick","expert","compare"))
    parser.add_argument("--readonly-ai", action="store_true")


def options(args):
    if getattr(args,"model",None) and not args.provider:
        return dict(load("offline"),readonly=args.readonly_ai)
    cfg = load(next((p for p in REGISTRY if p.lower()==args.provider), None))
    if args.provider=="offline":
        cfg["force_offline"]=True
    if args.ai_model:
        cfg["model"] = args.ai_model
    if args.ai_mode:
        cfg["mode"] = dict(zip(("quick","expert","compare"),MODES)).get(args.ai_mode,args.ai_mode)
    if args.readonly_ai:
        cfg["readonly"] = True
    return cfg

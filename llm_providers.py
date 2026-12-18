"""Small HTTP adapters. No redirects, no raw HTTP bodies or keys in exceptions."""
from http.client import HTTPException as http_client_error
import json
import re
import ssl
import time
import urllib.request as http
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit

from llm_settings import effective

LIMIT = 2_000_000


class Failure(Exception):
    pass


class SameOrigin(http.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        old,new=urlsplit(req.full_url),urlsplit(newurl)
        if (old.scheme==new.scheme=="https" and old.hostname==new.hostname
                and (old.port or 443)==(new.port or 443) and new.username is None):
            return http.Request(newurl,req.data,dict(req.headers),method=req.get_method())
        raise Failure("已阻止跨域或不安全重定向")


def safe_message(exc,cfg):
    try:
        obj=json.loads(exc.read(4096))
        value=obj.get("error",obj).get("message")
        if not isinstance(value,str):
            return ""
        for secret in (cfg["key"],cfg["proxy"],*cfg["headers"].values()):
            if secret:
                value=value.replace(secret,"[已隐藏]")
        value=re.sub(r"(?i)(?:bearer\s+|sk-|api[_-]?key[=: ]+|https?://)\S+","[已隐藏]",value)
        return " · "+" ".join(value.split())[:200]
    except Exception:
        return ""


def build(cfg, system="", prompt="", listing=False, structured=True):
    url, kind, key, model = cfg["url"].rstrip("/"), cfg["protocol"], cfg["key"], cfg["model"]
    stream = cfg["stream"]
    headers = {"Content-Type":"application/json", **cfg["headers"]}
    if not listing and not re.fullmatch(r"[\w.:/@+-]{1,180}", model):
        raise Failure("请填写有效模型 ID")
    if kind=="ollama_native":
        url = url.removesuffix("/v1")
    if kind=="anthropic_native":
        headers.update({"anthropic-version":"2023-06-01", "x-api-key":key})
    elif kind=="gemini_native":
        headers["x-goog-api-key"]=key
    elif key:
        headers["Authorization"]="Bearer "+key
    if listing:
        return url+("/api/tags" if kind=="ollama_native" else "/models"), headers, None
    turns=[dict(role="user",content=prompt)]
    data=dict(model=model,stream=stream)
    if kind=="ollama_native":
        url+="/api/generate"
        data.update(system=system,prompt=prompt,options={"temperature":cfg["temperature"]})
        if structured:
            data["format"]="json"
    elif kind=="anthropic_native":
        url+="/messages"
        data.update(system=system,messages=turns,max_tokens=6144)
    elif kind=="gemini_native":
        url+="/models/"+quote(model.removeprefix("models/"),safe="")+(
            ":streamGenerateContent?alt=sse" if stream else ":generateContent")
        data={"systemInstruction":{"parts":[{"text":system}]},
              "contents":[{"role":"user","parts":[{"text":prompt}]}],
              "generationConfig":{"responseMimeType":"application/json","temperature":cfg["temperature"]}}
        if not structured:
            data["generationConfig"].pop("responseMimeType")
    else:
        if not url.endswith("/chat/completions"):
            url+="/chat/completions"
        if cfg.get("response_format"):
            data["response_format"]=cfg["response_format"]
        if re.search(r"(?i)(?:^|/)(?:o[134]|qwq|deepseek-reasoner)",model):
            turns[0]["content"]=system+"\n"+prompt
        else:
            turns.insert(0,dict(role="system",content=system))
        data["messages"]=turns
        budget="max_completion_tokens" if re.search(r"(?i)(?:^|/)(?:o[134]|gpt-5)",model) else "max_tokens"
        data[budget]=8192 if structured else 4096
        if not re.search(r"(?i)(?:^|/)(?:o\d|gpt-5|.*think|.*reason|qwq|kimi|glm-5|grok-4)",model):
            data["temperature"]=cfg["temperature"]
    return url,headers,data


def decode(obj):
    if not isinstance(obj,dict) or obj.get("error"):
        raise Failure("API 未返回有效内容，请核对模型和账户")
    usage=obj.get("usage") or obj.get("usageMetadata") or obj.get("message",{}).get("usage") or obj
    counts={}
    for dest,keys in [("input",("prompt_tokens","input_tokens","promptTokenCount","prompt_eval_count")),
                      ("output",("completion_tokens","output_tokens","candidatesTokenCount","eval_count"))]:
        for key in keys:
            if type(usage.get(key)) is int:
                counts[dest]=usage[key]
    parts=[]
    if obj.get("choices"):
        choice=obj["choices"][0]
        if choice.get("finish_reason") in ("length","content_filter") or (choice.get("message") or {}).get("refusal"):
            raise Failure("模型拒绝回答或响应不完整")
        parts=[choice.get("delta") or choice.get("message",{})]
    elif obj.get("candidates"):
        parts=obj["candidates"][0].get("content",{}).get("parts",[])
    elif "response" in obj or "thinking" in obj:
        parts=[obj]
    elif "content" in obj:
        parts=obj["content"]
    elif "delta" in obj:
        parts=[obj["delta"]]
    thought=False
    answer=[]
    for part in parts:
        if part.get("thinking") or part.get("reasoning_content") or part.get("thought"):
            thought=True
        if not part.get("thought") and part.get("type") not in ("thinking","thinking_delta","redacted_thinking"):
            answer.append(part.get("text") or part.get("content") or part.get("response") or "")
    return "".join(answer),thought,counts


def read(response, streaming, listing, progress, on_text=None):
    if listing or not streaming:
        raw=response.read(LIMIT+1)
        if len(raw)>LIMIT:
            raise Failure("接口回复过大")
        obj=json.loads(raw)
        if listing:
            return [v.removeprefix("models/") for x in obj.get("models",obj.get("data",[]))
                    if isinstance(v:=x.get("id") or x.get("name"),str) and len(v)<181]
        return decode(obj)
    size=0
    text=[]
    thought=False
    counts={}
    for line in response:
        size+=len(line)
        if size>LIMIT:
            raise Failure("流式回复过大")
        row=line.strip().removeprefix(b"data:").strip()
        if row==b"[DONE]":
            break
        if not row.startswith(b"{"):
            continue
        value,thinking,usage=decode(json.loads(row))
        text.append(value)
        thought |= thinking
        counts.update(usage)
        if on_text and value:
            on_text(value)
        if progress:
            progress("正在分析证据…" if thinking else f"接收中 · {size//1024} KB，完成后校验")
    return "".join(text),thought,counts


def request(settings, system="", prompt="", listing=False, progress=None, structured=True, on_text=None):
    if settings.get("provider")=="offline":
        raise Failure("离线模式不发送请求")
    started=time.monotonic()
    try:
        cfg=effective(settings)
        url,headers,data=build(cfg,system,prompt,listing,structured)
        proxy=cfg["proxy"]
        local=urlsplit(url).hostname in ("localhost","127.0.0.1","::1")
        handler=http.ProxyHandler({} if local else {"https":proxy,"http":proxy} if proxy else None)
        client=http.build_opener(handler,SameOrigin())
        req=http.Request(url,None if listing else json.dumps(data,ensure_ascii=False).encode(),headers)
    except Failure:
        raise
    except Exception:
        raise Failure("请核对接口地址、协议、超时与请求头") from None
    for attempt in range(3):
        try:
            with client.open(req,timeout=cfg["timeout"]) as response:
                result=read(response,cfg["stream"],listing,progress,on_text)
            if listing:
                return result
            answer,thinking,usage=result
            for secret in (cfg["key"], *cfg["headers"].values()):
                if secret:
                    answer=answer.replace(secret,"[已隐藏]")
            if not isinstance(answer,str):
                raise Failure("无有效正文")
            return answer,dict(seconds=round(time.monotonic()-started,2),tokens=usage,
                               reasoning_detected=thinking,retries=attempt)
        except HTTPError as exc:
            code=exc.code
            detail="" if cfg.get("diagnosis") else safe_message(exc,cfg)
            exc.close()
            if code in (400,422) and data and "response_format" in data and attempt<2:
                # Older gateways may only accept JSON mode or prompt-only constraints.
                if data["response_format"]["type"]=="json_schema":
                    data["response_format"]={"type":"json_object"}
                else:
                    del data["response_format"]
                req=http.Request(url,json.dumps(data,ensure_ascii=False).encode(),headers)
                continue
            msg={400:"参数或协议不兼容",401:"鉴权失败",402:"余额不足",403:"无访问权限",
                 404:"模型或接口不存在",407:"代理认证失败",429:"超过限额或请求过快"}.get(code,"接口请求失败")
            error=f"{msg}（HTTP {code}）"+detail
            if code!=429 and not 500<=code<600:
                raise Failure(error) from None
        except (OSError,URLError,http_client_error) as exc:
            cause=getattr(exc,"reason",exc)
            if isinstance(cause,ssl.SSLError):
                raise Failure("TLS 证书检查失败") from None
            error="请求超时" if isinstance(cause,TimeoutError) else "网络或代理连接异常"
        except Failure:
            raise
        except Exception:
            raise Failure("无法解析响应，请检查协议或流式设置") from None
        if attempt<2:
            time.sleep(.5*2**attempt)
    raise Failure(error)

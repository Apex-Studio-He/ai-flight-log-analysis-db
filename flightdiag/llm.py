"""Strict diagnosis protocol over the existing standard-library urllib transport."""

import json
import math
import re

import llm_providers

HARDWARE = {
    "frame": "断电卸桨，检查裂纹、松动、飞控减震与压迫飞控的线束。",
    "drive": "检查桨叶、轴承、绕组和固定螺丝长度，核实电机转向和转速反馈。",
    "power": "核对电池串数、接插件、电压标定和负载压降。",
    "position": "核对重心、定位质量、罗盘干扰和估计器告警。",
}
VERIFY = {
    "bench": "卸桨读回原值，确认载具、固件、配置组和回滚脚本。",
    "flight": "排除停飞项后再短时试飞。异常立即安全降落，断电检查温升并回滚。",
    "log": "以相同载荷和动作复录日志，逐轴比较跟踪、高频噪声及动力余量。",
}


def schema(causes, evidence):
    def obj(**fields):
        return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)

    def array(item):
        return dict(type="array", items=item)

    def choice(values):
        return dict(type="string", enum=list(values))

    text = dict(type="string")
    number = dict(type="number")
    common = dict(cause=choice(causes), refs=array(choice(evidence)))
    return obj(
        craft_summary=text,
        consistency_checks=array(text),
        root_cause_analysis=array(obj(**common, kind=choice(["measured", "prior", "hypothesis"]))),
        hardware_checks_first=array(choice(HARDWARE)),
        parameter_changes=array(
            obj(
                **common,
                firmware=choice(["bf", "ap"]),
                profile=dict(type=["integer", "null"]),
                stage=dict(type="integer", enum=[1, 2, 3]),
                param=text,
                old_value=number,
                new_value=number,
                unit=text,
                reason=text,
                expected_effect=text,
                risk_level=choice(["low", "medium", "high"]),
                rollback_hint=text,
            )
        ),
        verification_plan=array(choice(VERIFY)),
    )


def validate(value, rule):
    """Validate the same restricted schema even on gateways that ignore response_format."""
    kind = rule["type"]
    if kind == "object":
        fields = rule["properties"]
        if type(value) != dict or set(value) != set(fields):
            raise ValueError
        for k, v in value.items():
            validate(v, fields[k])
    elif kind == "array":
        if type(value) != list or len(value) > 16:
            raise ValueError
        for item in value:
            validate(item, rule["items"])
    elif kind == "string":
        if not isinstance(value, str) or not value.strip() or len(value) > 1200:
            raise ValueError
    elif kind == "number":
        if type(value) not in (int, float) or abs(value) > 1e9 or not math.isfinite(value):
            raise ValueError
    elif kind == "integer":
        if type(value) != int:
            raise ValueError
    elif value is not None and type(value) != int:
        raise ValueError
    if "enum" in rule and value not in rule["enum"]:
        raise ValueError


def prior(key):
    return key.startswith("kb") or key in {"airframe", "params", "presets", "search", "prior"}


def parse(raw, evidence, causes):
    if not isinstance(raw, str) or len(raw) > 32000:
        raise ValueError
    obj = json.loads(raw, object_pairs_hook=unique)
    validate(obj, schema(causes, evidence))
    for item in obj["root_cause_analysis"]:
        refs = item["refs"]
        if not 1 <= len(refs) <= 5:
            raise ValueError
        if item["kind"] != "hypothesis" and any(prior(k) != (item["kind"] == "prior") for k in refs):
            raise ValueError
    return obj


def proposals(obj):
    # Never render free-form model strings, including rollback instructions.
    for item in obj["parameter_changes"]:
        key = item["param"]
        if not re.fullmatch("[a-zA-Z0-9_]{1,48}", key):
            yield {"param": "[非法名称]", "error": "参数名包含非法字符"}
            continue
        yield dict(
            param=key,
            old=item["old_value"],
            new=item["new_value"],
            **{
                k: item[k]
                for k in ("cause", "refs", "profile", "firmware", "stage", "risk_level", "unit")
            },
        )


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def diagnose(options, system, body, evidence, causes):
    config = dict(options, stream=False)
    if config["protocol"] == "openai_compat":
        config["response_format"] = dict(
            type="json_schema",
            json_schema=dict(name="flight_diagnosis", strict=True, schema=schema(causes, evidence)),
        )
    for attempt in range(2):
        raw, _ = llm_providers.request(config, system, body)
        try:
            return parse(raw, evidence, causes)
        except (ValueError, OverflowError, RecursionError):
            if attempt:
                raise ValueError("模型响应未通过 JSON 校验") from None
            system += "\n上次回答格式无效，请严格使用上述结构，证据不足时使用空数组。"

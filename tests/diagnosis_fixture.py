"""Valid Stage D wire responses for integration tests."""

import json


def answer(changes=(), roots=()):
    proposals = []
    for item in changes:
        item = dict(item)
        item.update(old_value=item.pop("old"), new_value=item.pop("new"))
        proposals.append(
            dict(
                {
                    "reason": "模型自由文本",
                    "expected_effect": "改善",
                    "risk_level": "medium",
                    "unit": "原生单位",
                    "rollback_hint": "恢复原值",
                },
                **item,
            )
        )
    return json.dumps(
        dict(
            craft_summary="测试机型",
            consistency_checks=[],
            root_cause_analysis=[dict(kind="hypothesis", **x) for x in roots],
            hardware_checks_first=["frame", "drive"],
            parameter_changes=proposals,
            verification_plan=["bench", "flight", "log"],
        )
    )

import pytest

from app.schemas.recruitment_authoring import AuthoredToolInput, DataToolPlan
from app.services import hr_data_tools as rules
from app.services.agent_runtime.model_step_service import _runtime_workset_entry
from app.services.agent_runtime.tool_registry import RUNTIME_TOOL_BINDING_KEY


def test_rule_reads_snapshot_and_branch_sample_checks():
    plan = DataToolPlan.model_validate({
        "label": "工单查询", "description": "按工单返回物料数量",
        "steps": [{"name": "record", "value": ["get", ["ref", "data"], "orders", ["ref", "id"]]}],
        "result": ["if", ["eq", ["ref", "record"], None], {"status": "NOT_FOUND"},
                   {"status": "FOUND", "units": ["get", ["ref", "record"], "units"]}],
    })
    inputs = AuthoredToolInput.model_validate({
        "input_key": "record_id", "data_contract": "按编号取得 orders 内的 units",
        "dataset": {"orders": {"W1": {"units": 3}}},
        "samples": [
            {"label": "有记录", "arguments": {"record_id": "W1"}, "expected": {"units": 3}},
            {"label": "故意写错的预期", "arguments": {"record_id": "W0"}, "expected": {"status": "FOUND"}},
        ],
    })
    rules.validate_plan(plan)
    checks = rules.preview_checks(plan, inputs)
    assert [check.passed for check in checks] == [True, False]
    assert checks[-1].actual == {"status": "NOT_FOUND"}
    assert inputs.dataset == {"orders": {"W1": {"units": 3}}}
    with pytest.raises(ValueError, match="单据编号"):
        rules.run_tool(plan, inputs.dataset, inputs.input_key, {"record_id": "W1", "other": "x"})


@pytest.mark.parametrize("expression", [
    ["get_url", "https://example.invalid"], ["ref", "env"], ["get", "data"], ["collect", ["list"], ["ref", "missing"], "x"],
])
def test_unapproved_operations_fail_validation_even_in_unreached_branch(expression):
    plan = DataToolPlan(label="测试规则", description="测试边界", steps=[],
                        result=["if", True, {"status": "OK"}, expression])
    with pytest.raises(ValueError):
        rules.validate_plan(plan)


def test_result_limits_bound_reused_large_values():
    plan = DataToolPlan(label="测试规则", description="检查输出上限",
                        steps=[], result={"record_id": ["ref", "id"],
                                          "first": ["get", ["ref", "data"], "payload"],
                                          "second": ["get", ["ref", "data"], "payload"]})
    rules.validate_plan(plan)
    with pytest.raises(ValueError, match="大小"):
        rules.run_tool(plan, {"payload": "x" * 4500}, "id", {"id": "Example"})


@pytest.mark.parametrize("result", [
    {"status": "OK"},
    {"record_id": ["ref", "id"], "status": "OK"},
    {"count": ["len", ["get", ["ref", "data"], "orders"]]},
])
def test_rule_result_must_transitively_depend_on_identifier_and_snapshot(result):
    plan = DataToolPlan(label="测试规则", description="检查查询范围",
                        steps=[], result=result)
    with pytest.raises(ValueError, match="输入单号读取快照数据"):
        rules.validate_plan(plan)


@pytest.mark.parametrize("result", [
    {"record_id": ["ref", "id"], "snapshot": ["ref", "snapshot"]},
    {"record_id": ["ref", "id"], "record": ["ref", "record"]},
])
def test_runtime_rejects_raw_snapshot_container_aliases_even_when_nested(result):
    plan = DataToolPlan.model_validate({
        "label": "测试规则", "description": "禁止返回原始集合",
        "steps": [
            {"name": "snapshot", "value": ["ref", "data"]},
            {"name": "record", "value": ["get", ["ref", "data"], "orders", ["ref", "id"]]},
        ],
        "result": result,
    })
    rules.validate_plan(plan)
    with pytest.raises(ValueError, match="原始数据集合"):
        rules.run_tool(plan, {"orders": {"A": {"lines": [1, 2]}}}, "id", {"id": "A"})


def test_runtime_allows_computed_arrays_and_identifier_scoped_fields():
    plan = DataToolPlan.model_validate({
        "label": "测试规则", "description": "返回整理后的记录字段",
        "steps": [
            {"name": "record", "value": ["get", ["ref", "data"], "orders", ["ref", "id"]]},
            {"name": "lines", "value": ["get", ["ref", "record"], "lines"]},
            {"name": "parts", "value": [
                "collect", ["ref", "lines"], True,
                ["get", ["ref", "item"], "part"],
            ]},
        ],
        "result": {"record_id": ["ref", "id"],
                   "owner": ["get", ["ref", "record"], "owner"],
                   "parts": ["ref", "parts"]},
    })
    dataset = {"orders": {"A": {"owner": "计划员", "lines": [
        {"part": "M12"}, {"part": "M15"},
    ]}}}
    rules.validate_plan(plan)
    assert rules.run_tool(plan, dataset, "id", {"id": "A"}) == {
        "record_id": "A", "owner": "计划员", "parts": ["M12", "M15"],
    }


def test_registered_hr_rule_is_a_frozen_read_only_workset_entry():
    name = "hr_tool_0123456789abcdef"
    entry = _runtime_workset_entry({
        "type": "function", "function": {"name": name, "parameters": rules.parameters("record_id")},
        RUNTIME_TOOL_BINDING_KEY: {"kind": rules.TOOL_TYPE, "handler_key": name,
                                   "target": {"tool_id": "id", "digest": "version"}, "credential_ref": "assignment"},
    })
    assert entry.binding.kind == rules.TOOL_TYPE
    assert entry.binding.target["digest"] == "version"
    assert (entry.effect, entry.retry_policy) == ("read", "safe")

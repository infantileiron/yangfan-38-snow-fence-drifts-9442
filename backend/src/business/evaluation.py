"""盲测评测的分阶段流水线。

阶段边界对应业务规则：

1. ``prepare`` 只做口径校验与「拟合样线」建模，全程不读取盲测读数；
   此阶段失败属于「没读取盲测读数就失败」，批次的盲测机会释放，可换方案。
2. 执行器在进入 ``evaluate_blind`` 前先持久化「盲测读数已取」标记；
   此后中断只能恢复原计算单、沿用原方案，不能换方案重评同一批。
3. ``evaluate_blind`` 消费盲测读数并裁决门槛；未过线也返回完整评测结果，
   但 ``publish_forecast`` 只在过线后生成候选点预测。
"""
from dataclasses import dataclass

from .priorities import prioritize
from .schemes import DEFAULT_SCHEME_KEY, Scheme, get_scheme, fit_scheme
from .surface import blind_gate, predict_intervals
from .survey import map_points, locations


class PreBlindFailure(ValueError):
    """在读取盲测读数之前发生的失败：不消耗该批次的唯一盲测机会。"""


@dataclass
class PreparedEvaluation:
    rows: list[dict]
    parameter: float
    scheme: Scheme
    training: list[dict]
    holdout: list[dict]
    candidates: list[dict]
    model: object


def prepare_evaluation(rows, parameter, scheme_key=None):
    scheme = get_scheme(scheme_key)
    try:
        training, holdout, candidates = map_points(rows)
    except ValueError as exc:
        raise PreBlindFailure(str(exc)) from exc
    fit_transects = {row["transect"] for row in training}
    if len(training) < scheme.min_fit_points or len(fit_transects) < scheme.min_fit_transects:
        raise PreBlindFailure(
            f"拟合方案「{scheme.label}」要求至少 {scheme.min_fit_points} 个拟合点、"
            f"{scheme.min_fit_transects} 条拟合样线；当前为 {len(training)} 点、{len(fit_transects)} 条。"
        )
    try:
        model = fit_scheme(training, scheme)
    except Exception as exc:  # 方案在拟合阶段不可用，且尚未触碰盲测读数
        raise PreBlindFailure(f"拟合方案「{scheme.label}」无法在拟合样线上建模：{exc}") from exc
    return PreparedEvaluation(rows, parameter, scheme, training, holdout, candidates, model)


def evaluate_blind(prepared: PreparedEvaluation):
    """第一次消费「实测盲测」读数，返回门槛裁决与逐点盲测明细。"""
    gate = blind_gate(prepared.model, prepared.holdout, prepared.training)
    intervals = list(predict_intervals(prepared.model, prepared.holdout))
    detail = []
    for row, interval in zip(prepared.holdout, intervals):
        estimated, lower, upper = map(float, interval)
        observed = float(row["depth_cm"])
        detail.append({
            "sample_id": row["sample_id"],
            "transect": row["transect"],
            "along_fence_m": row["along_fence_m"],
            "downwind_m": row["downwind_m"],
            "depth_cm": observed,
            "pred_mean_cm": round(estimated, 3),
            "p95_low_cm": round(lower, 3),
            "p95_high_cm": round(upper, 3),
            "abs_error_cm": round(abs(observed - estimated), 3),
            "within_95_interval": bool(lower <= observed <= upper),
        })
    return gate, detail


def _metric_rows(gate, prepared, published_count=None):
    metrics = [
        {"label": "独立样线盲测 MAE（cm）", "value": gate["mae"]},
        {"label": "中位数基线 MAE（cm）", "value": gate["median_mae"]},
        {"label": "盲测 MAE 门槛上限（基线×0.9）", "value": gate["mae_limit"]},
        {"label": "独立样线 95% 区间覆盖率", "value": gate["coverage"]},
        {"label": "区间覆盖率门槛", "value": gate["coverage_min"]},
        {"label": "使用的拟合方案", "value": prepared.scheme.key},
    ]
    if published_count is not None:
        metrics.append({"label": "拟合与盲测通过后汇入的实测点", "value": len(prepared.training) + len(prepared.holdout)})
        metrics.append({"label": "深雪下界达到阈值的候选点", "value": published_count})
    return metrics


def blind_only_result(prepared: PreparedEvaluation, gate: dict, blind_rows: list[dict]):
    """未过线：评测结果可查，但不发布候选点预测。"""
    return {
        "kind": "blind_evaluation",
        "gate_passed": False,
        "scheme": prepared.scheme.key,
        "parameter": prepared.parameter,
        "rows": [],
        "blind_rows": blind_rows,
        "metrics": _metric_rows(gate, prepared),
        "gate": gate,
        "summary": (
            f"方案「{prepared.scheme.label}」盲测未过线：MAE {gate['mae']} cm、"
            f"覆盖率 {gate['coverage']:.2f}。候选点预测未发布，可查看盲测明细与指标。"
        ),
        "notes": [
            "同一批观测只有一次盲测机会；本次评测已读取盲测读数并终结该批次的盲测资格。",
            "未过线不发布候选点预测；如需调整，请改用新的观测批次重新登记。",
            "先在独立样线评价误差与区间覆盖，过门槛后才以全体实测点重建雪深图。",
        ],
    }


def publish_forecast(prepared: PreparedEvaluation, gate: dict):
    """过线后用同轮全体实测点重建雪深场并生成候选点预测（发布物）。"""
    surface_model = fit_scheme(prepared.training + prepared.holdout, prepared.scheme)
    output = [
        prioritize(row, interval, prepared.parameter)
        for row, interval in zip(prepared.candidates, predict_intervals(surface_model, prepared.candidates))
    ]
    prioritized = sum(point["decision"] != "常规巡点" for point in output)
    confirmed = sum(point["decision"] == "深雪走廊核验" for point in output)
    return {
        "kind": "published_forecast",
        "gate_passed": True,
        "scheme": prepared.scheme.key,
        "parameter": prepared.parameter,
        "rows": output,
        "metrics": _metric_rows(gate, prepared, published_count=confirmed)
        + [{"label": "候选网格点数", "value": len(output)}, {"label": "需要走廊核验或补测的候选点", "value": prioritized}],
        "gate": gate,
        "summary": f"{len(output)} 个网格候选中 {prioritized} 个需要走廊核验或补测。",
        "notes": [
            "盲测门槛通过后，已用同轮全体实测点（拟合+盲测）重建此轮雪深图并发布候选点预测。",
            "输出 95% 模型区间包括拟设测量噪声，雪深显示截断至零。阈值跨越与宽区间优先做实测补充。",
            "同轮模拟导雪栅数据用于演示。现场走线只消费已签的排程样点。",
        ],
    }


def run_staged_analysis(rows, parameter, scheme_key=DEFAULT_SCHEME_KEY):
    """同步便捷入口（测试与兼容调用使用）：返回 (result, gate, blind_rows)。"""
    prepared = prepare_evaluation(rows, parameter, scheme_key)
    gate, blind_rows = evaluate_blind(prepared)
    if gate["passed"]:
        return publish_forecast(prepared, gate), gate, blind_rows
    return blind_only_result(prepared, gate, blind_rows), gate, blind_rows

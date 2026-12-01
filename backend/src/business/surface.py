import numpy as np
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import ConstantKernel, Matern, WhiteKernel

from .survey import locations


def fit_surface(rows):
    # Meter-scale covariance is different across stake lines and behind the fence.
    kernel = ConstantKernel(1.0, "fixed") * Matern(
        length_scale=[19.0, 11.0], length_scale_bounds="fixed", nu=1.5,
    ) + WhiteKernel(noise_level=0.008, noise_level_bounds="fixed")
    return GaussianProcessRegressor(
        kernel=kernel, normalize_y=True, optimizer=None, alpha=1e-8,
    ).fit(locations(rows), [row["depth_cm"] for row in rows])


def predict_intervals(model, rows):
    means, deviation = model.predict(locations(rows), return_std=True)
    return zip(np.maximum(0, means), np.maximum(0, means - 1.96 * deviation),
               np.maximum(0, means + 1.96 * deviation))


GATE_MAE_RATIO = 0.90
GATE_COVERAGE_MIN = 0.5


def blind_gate(model, holdout, training):
    """在独立盲测样线上评分并给出门槛裁决（不抛异常，便于留存未过线结果）。"""
    observations = np.asarray([row["depth_cm"] for row in holdout])
    intervals = np.asarray(list(predict_intervals(model, holdout)))
    predicted = intervals[:, 0]  # predict_intervals 已对均值做非负截断
    mean_error = float(np.mean(np.abs(observations - predicted)))
    coverage = float(np.mean((intervals[:, 1] <= observations) & (observations <= intervals[:, 2])))
    baseline = float(np.mean(np.abs(observations - np.median([row["depth_cm"] for row in training]))))
    mae_limit = baseline * GATE_MAE_RATIO
    reasons = []
    if baseline <= 1e-6:
        reasons.append("中位数基线为 0，无法证明相对基线的改进。")
    elif mean_error > mae_limit:
        reasons.append(f"盲测 MAE {mean_error:.2f} cm 未比中位数基线低 10%（上限 {mae_limit:.2f} cm）。")
    if coverage < GATE_COVERAGE_MIN:
        reasons.append(f"95% 区间覆盖率 {coverage:.2f} 低于 50%。")
    return {
        "mae": round(mean_error, 4),
        "median_mae": round(baseline, 4),
        "mae_limit": round(mae_limit, 4),
        "mae_ratio": round(mean_error / baseline, 4) if baseline > 1e-6 else None,
        "coverage": round(coverage, 4),
        "coverage_min": GATE_COVERAGE_MIN,
        "mae_improvement_required": GATE_MAE_RATIO,
        "passed": not reasons,
        "reasons": reasons,
    }


def audit_surface(model, holdout, training):
    gate = blind_gate(model, holdout, training)
    if not gate["passed"]:
        raise ValueError("按整样线盲测时，雪深曲面或区间覆盖未达门槛。" + "；".join(gate["reasons"]))
    return gate["mae"], gate["median_mae"], gate["coverage"]

"""雪深拟合方案注册表。

方案只描述「用哪些拟合样线、什么核与超参数建模」，不接触盲测样线的读数。
站里先在拟合样线上做留样线交叉比较选定方案，同一批观测的盲测只送一次。
"""
from dataclasses import dataclass

import numpy as np
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import ConstantKernel, Matern, RBF, WhiteKernel

from .survey import locations


DEFAULT_SCHEME_KEY = "mat32-aniso-19-11"


@dataclass(frozen=True)
class Scheme:
    key: str
    label: str
    description: str
    family: str
    length_scale: tuple[float, float] | float
    nu: float | None
    noise: float
    default: bool = False
    # 方案自身的拟合门槛（不得低于 survey.map_points 的通用门槛）。
    min_fit_points: int = 20
    min_fit_transects: int = 3

    def kernel(self):
        scale = list(self.length_scale) if isinstance(self.length_scale, tuple) else self.length_scale
        if self.family == "rbf":
            base = RBF(length_scale=scale, length_scale_bounds="fixed")
        else:
            base = Matern(
                length_scale=scale,
                length_scale_bounds="fixed",
                nu=self.nu if self.nu is not None else 1.5,
            )
        return (
            ConstantKernel(1.0, "fixed") * base
            + WhiteKernel(noise_level=self.noise, noise_level_bounds="fixed")
        )

    def build(self):
        return GaussianProcessRegressor(
            kernel=self.kernel(), normalize_y=True, optimizer=None, alpha=1e-8,
        )

    def view(self):
        return {
            "key": self.key,
            "label": self.label,
            "description": self.description,
            "family": self.family,
            "length_scale_m": list(self.length_scale) if isinstance(self.length_scale, tuple) else self.length_scale,
            "nu": self.nu,
            "noise_variance": self.noise,
            "default": self.default,
            "min_fit_points": self.min_fit_points,
            "min_fit_transects": self.min_fit_transects,
        }


SCHEMES: dict[str, Scheme] = {
    scheme.key: scheme
    for scheme in (
        Scheme(
            key="mat32-aniso-19-11",
            label="各向异性 Matérn 3/2（沿栅 19 m / 下风 11 m）",
            description="站里既定方案：沿栅与下风向使用不同缩放距离，标准化后加入 0.008 噪声方差。",
            family="matern32",
            length_scale=(19.0, 11.0),
            nu=1.5,
            noise=0.008,
            default=True,
        ),
        Scheme(
            key="mat32-iso-15",
            label="等向 Matérn 3/2（尺度 15 m）",
            description="不区分沿栅与下风向变化速率的对照方案，用于检验各向异性是否必要。",
            family="matern32",
            length_scale=15.0,
            nu=1.5,
            noise=0.008,
        ),
        Scheme(
            key="mat52-aniso-19-11",
            label="各向异性 Matérn 5/2（沿栅 19 m / 下风 11 m）",
            description="更平滑的 Matérn 5/2 核，其余尺度与噪声与既定方案一致。",
            family="matern52",
            length_scale=(19.0, 11.0),
            nu=2.5,
            noise=0.008,
        ),
        Scheme(
            key="rbf-aniso-19-11",
            label="各向异性 RBF（沿栅 19 m / 下风 11 m）",
            description="无限光滑的径向基核对照方案，峰区形状更圆滑。",
            family="rbf",
            length_scale=(19.0, 11.0),
            nu=None,
            noise=0.008,
        ),
        Scheme(
            key="mat32-aniso-26-16",
            label="宽尺度 Matérn 3/2（沿栅 26 m / 下风 16 m）",
            description="更大相关尺度与 0.02 噪声的稳健对照方案，适合测点稀疏的轮次。",
            family="matern32",
            length_scale=(26.0, 16.0),
            nu=1.5,
            noise=0.02,
        ),
    )
}

SCHEME_ORDER = tuple(SCHEMES.keys())


class UnknownSchemeError(ValueError):
    """提交了注册表中不存在的拟合方案。"""


def get_scheme(key: str | None) -> Scheme:
    if not key:
        return SCHEMES[DEFAULT_SCHEME_KEY]
    scheme = SCHEMES.get(key)
    if scheme is None:
        choices = "、".join(SCHEME_ORDER)
        raise UnknownSchemeError(f"未知拟合方案「{key}」。可选方案：{choices}。")
    return scheme


def list_scheme_views():
    return [SCHEMES[key].view() for key in SCHEME_ORDER]


def fit_scheme(rows, scheme: Scheme):
    return scheme.build().fit(locations(rows), [row["depth_cm"] for row in rows])


def fit_transect_cv(rows, scheme: Scheme):
    """只使用拟合样线的留整条样线交叉验证，返回平均 MAE（cm）。

    每折留出一条拟合样线，用其余拟合样线建模并预测被留出的整条样线；
    全程不读取「实测盲测」样线的读数。
    """
    transects = sorted({row["transect"] for row in rows})
    errors = []
    for transect in transects:
        train = [row for row in rows if row["transect"] != transect]
        held = [row for row in rows if row["transect"] == transect]
        if not train or not held:
            continue
        model = fit_scheme(train, scheme)
        predicted = model.predict(locations(held))
        observed = np.asarray([row["depth_cm"] for row in held], dtype=float)
        errors.extend(np.abs(predicted - observed).tolist())
    if not errors:
        raise ValueError("拟合样线不足以做留样线比较。")
    return float(np.mean(errors))


def compare_schemes(training):
    """返回各方案在拟合样线上的比较结果，按 CV MAE 升序，默认方案同分时优先。"""
    results = []
    for key in SCHEME_ORDER:
        scheme = SCHEMES[key]
        item = {"scheme": scheme.view(), "cv_mae_cm": None, "error": None}
        try:
            if len(training) < scheme.min_fit_points or len({r["transect"] for r in training}) < scheme.min_fit_transects:
                raise ValueError(
                    f"方案「{scheme.label}」至少需要 {scheme.min_fit_points} 个拟合点、"
                    f"{scheme.min_fit_transects} 条拟合样线。"
                )
            item["cv_mae_cm"] = round(fit_transect_cv(training, scheme), 4)
        except Exception as exc:  # 单个方案不可用不应拖垮整组比较
            item["error"] = str(exc)
        results.append(item)
    scored = [item for item in results if item["cv_mae_cm"] is not None]
    scored.sort(key=lambda item: (item["cv_mae_cm"], 0 if item["scheme"]["default"] else 1, item["scheme"]["key"]))
    recommended = scored[0]["scheme"]["key"] if scored else DEFAULT_SCHEME_KEY
    return {"schemes": results, "ranking": [item["scheme"]["key"] for item in scored], "recommended": recommended}

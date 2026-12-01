from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints
from typing import Annotated

from src.constants.workflow import Decision

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Request):
    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=200)]


class Import(Request):
    name: Name
    csv: Annotated[str, StringConstraints(min_length=1, max_length=1_000_000)]


class RunRequest(Request):
    dataset_id: Annotated[str, StringConstraints(min_length=36, max_length=36)]
    label: Name
    parameter: FiniteFloat
    # 可选：指定本次盲测评测使用的拟合方案；省略时取该批次在拟合样线上
    # 选定的方案，再否则取站里默认方案。方案一旦受理即与计算单绑定。
    scheme: Annotated[str | None, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)] = None
    # 兼容 scheme_key 命名的调用方。
    scheme_key: Annotated[str | None, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)] = None


class SchemeSelectRequest(Request):
    scheme: Annotated[str | None, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)] = None
    scheme_key: Annotated[str | None, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)] = None

    def chosen(self) -> str | None:
        return self.scheme or self.scheme_key


class ReviewRequest(Request):
    decision: Decision
    samples: Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=120)]], Field(max_length=500)]
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=1000)]

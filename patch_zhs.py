#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""给 zhs 打补丁：修 AI 课程资源列表解析崩溃

问题现象
    zhs play --type ai 时大量报：
        ERROR zhs.ai.course - 获取资源列表失败:
        1 validation error for Resource
        resourcesDetail.resourcesUrl  Input should be a valid string, input_value=None
        resourcesDetail.resourcesFileId  unable to parse string as an integer, input_value=''
    结果这些知识点的资源被整段跳过，进度永远刷不动。

原因
    zhs/ai/models.py 里 ResourceDetail 的 resourcesUrl 声明成 str、
    resourcesFileId 声明成 int，但接口对 PPT / 文本 / 文章类资源会返回
    null 和 ""，pydantic v2 直接抛 ValidationError。

修复
    给这两个字段各加一个 mode="before" 的 field_validator 做兜底转换。

用法
    python patch_zhs.py          # 打补丁（幂等，重复跑安全）
    python patch_zhs.py --check  # 只看状态
    python patch_zhs.py --revert # 从 .orig 备份还原
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

VALIDATORS = '''
    @field_validator("resources_url", mode="before")
    @classmethod
    def _none_url(cls, v: object) -> object:
        # 接口对 PPT/文本等资源会返回 null，统一转成空串
        return "" if v is None else v

    @field_validator("resources_file_id", mode="before")
    @classmethod
    def _blank_file_id(cls, v: object) -> object:
        # 接口对非视频资源返回 "" / None，统一转成 0
        if v is None or v == "":
            return 0
        try:
            return int(v)
        except (TypeError, ValueError):
            return 0
'''

MARK = "_blank_file_id"


def models_path() -> Path:
    try:
        import zhs
    except ImportError:
        raise SystemExit("没装 zhs，先 pip install zhs")
    p = Path(zhs.__file__).resolve().parent / "ai" / "models.py"
    if not p.exists():
        raise SystemExit(f"找不到 {p}，zhs 版本可能不匹配（需要 0.1.4.x）")
    return p


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--revert", action="store_true")
    a = ap.parse_args()

    p = models_path()
    bak = p.with_suffix(".py.orig")
    src = p.read_text(encoding="utf-8")

    if a.check:
        print(f"文件: {p}")
        print(f"已打补丁: {'是' if MARK in src else '否'}")
        print(f"备份存在: {'是' if bak.exists() else '否'} ({bak})")
        return

    if a.revert:
        if not bak.exists():
            raise SystemExit(f"没有备份 {bak}")
        shutil.copy2(bak, p)
        print(f"已还原 {p}")
        return

    if MARK in src:
        print(f"已经打过补丁了，跳过。\n  {p}")
        return

    if "class Resource(BaseModel):" not in src:
        raise SystemExit("models.py 结构和预期不同，放弃自动打补丁（可手动参考 VALIDATORS 改）")

    if not bak.exists():
        shutil.copy2(p, bak)
        print(f"已备份 -> {bak}")

    out = src
    # 1) 确保导入了 field_validator
    if "field_validator" not in out.split("class ")[0]:
        out = out.replace(
            "from pydantic import BaseModel, Field",
            "from pydantic import BaseModel, Field, field_validator",
            1,
        )
    # 2) 把 validator 插到 Resource 类之前（也就是 ResourceDetail 类体末尾）
    anchor = "class Resource(BaseModel):"
    idx = out.index(anchor)
    out = out[:idx].rstrip("\n") + "\n" + VALIDATORS + "\n\n" + out[idx:]

    p.write_text(out, encoding="utf-8")
    print(f"补丁已写入 {p}")
    print("验证：python -c \"import zhs.ai.course\" 不报错即可")


if __name__ == "__main__":
    main()

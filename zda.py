#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""zda — 知到(智慧树) AI 智慧课程 一键刷课 + 作业工具

典型用法（全部命令都在本目录执行）：

    python zda.py install                 # 装依赖 + 给 zhs 打补丁
    python zda.py login                   # 扫码登录（自动弹出二维码）
    python zda.py courses                 # 列出账号下的 AI 课程
    python zda.py scan                    # 看进度 + 哪些知识点有作业
    python zda.py play                    # 刷课：先把进度干到 100%
    python zda.py list                    # 列出待做的作业
    python zda.py pull   <知识点ID>        # 拉题 -> work/<ID>.json / <ID>.md
    python zda.py push   <知识点ID>        # 交卷 -> 自动查分、逐题对错
    python zda.py report                  # 生成 work/REPORT.md

课程 ID 默认从 .zhs/execution.json 自动读，也可用 --course / --class 指定。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

if getattr(sys, "frozen", False):
    _BASE = Path(sys.executable).resolve().parent  # PyInstaller 打包后
else:
    _BASE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("ZDA_HOME") or _BASE).resolve()
DATA = ROOT / ".zhs"
WORK = ROOT / "work"
LOGS = ROOT / "logs"
BANK = ROOT / "bank"

QT_NAME = {1: "单选", 2: "多选", 3: "填空", 14: "判断"}
CLI = "zda.exe" if getattr(sys, "frozen", False) else "python zda.py"

def _console_enc() -> str:
    """跟随控制台代码页输出（bat 里不 chcp，避免 cmd 读 bat 时行偏移错乱）"""
    try:
        if sys.platform == "win32":
            import ctypes

            cp = ctypes.windll.kernel32.GetConsoleOutputCP()
            if cp:
                return f"cp{cp}"
    except Exception:
        pass
    return "utf-8"


_ENC = _console_enc()
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding=_ENC, errors="replace")
        sys.stderr.reconfigure(encoding=_ENC, errors="replace")
    except Exception:
        pass


# ---------------------------------------------------------------- 基础设施


def _quiet() -> None:
    """关掉 loguru，只保留自己的输出"""
    try:
        from loguru import logger

        logger.remove()
    except Exception:
        pass


def _need_zhs() -> None:
    try:
        import zhs  # noqa: F401
    except ImportError:
        raise SystemExit(f"没装 zhs，先跑：{CLI} install")


def _cfg():
    from zhs.config import ConfigManager

    return ConfigManager().load()


def session():
    """恢复登录态；cookies 不存在时提示先 login"""
    _need_zhs()
    from zhs.session import ZhsSession
    from zhs.utils.cookie import list_to_cookies

    p = DATA / "cookies.json"
    if not p.exists():
        raise SystemExit(f"还没有登录态（{p} 不存在），先跑：{CLI} login")
    s = ZhsSession(_cfg())
    s.cookies = list_to_cookies(json.loads(p.read_text(encoding="utf-8")))
    return s


def _auto_courses() -> None:
    """execution.json 不存在时自动扫一次课程列表，省得用户先跑 courses"""
    from zhs.ai.course import AiCourseManager

    print("第一次用，自动识别课程……")
    s = session()
    rows = AiCourseManager(s).get_ai_course_list()
    out: list[dict[str, Any]] = []
    for c in rows or []:
        get = c.get if hasattr(c, "get") else lambda k, d=None, _c=c: getattr(_c, k, d)
        out.append({"name": get("courseName", ""), "courseId": get("courseId"), "classId": get("classId")})
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "execution.json").write_text(
        json.dumps({"zhidao": [], "hike": [], "ai": out}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if not out:
        raise SystemExit("这个账号下没识别到 AI 智慧课程，去网页确认一下课程是否已开通")

def _course_ids(args) -> tuple[int, int]:
    """拿 courseId / classId：命令行优先，其次 execution.json"""
    if getattr(args, "course", None) and getattr(args, "klass", None):
        return int(args.course), int(args.klass)
    p = DATA / "execution.json"
    if not p.exists():
        _auto_courses()
    if p.exists():
        rows = json.loads(p.read_text(encoding="utf-8-sig")).get("ai") or []
        if rows:
            for r in rows:
                if args.course and str(r.get("courseId")) != str(args.course):
                    continue
                return int(r["courseId"]), int(r["classId"])
    raise SystemExit(f"不知道要操作哪门课。先跑 `{CLI} courses` 看课程 ID，再补 --course --class")


def _sort_key(kid: int) -> str:
    return str(kid)


def _bank_path() -> Path:
    BANK.mkdir(exist_ok=True)
    return BANK / "answers.json"


def bank_load() -> dict[str, list]:
    p = _bank_path()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def bank_save(b: dict[str, list[int]]) -> None:
    _bank_path().write_text(json.dumps(b, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- 登录


def _open_file(p: Path) -> None:
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(p))  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.run(["open", str(p)], check=False)
        else:
            subprocess.run(["xdg-open", str(p)], check=False)
    except Exception:
        pass


def cmd_login(args) -> None:
    """进程内扫码登录（打包成 exe 后同样可用）"""
    _need_zhs()
    from zhs.config import ConfigManager
    from zhs.login import LoginManager
    from zhs.session import ZhsSession
    from zhs.utils.cookie import cookies_to_list

    DATA.mkdir(exist_ok=True)
    LOGS.mkdir(exist_ok=True)
    cfg = ConfigManager().load()
    s = ZhsSession(cfg)
    img = LOGS / "qrcode.png"
    if img.exists():
        img.unlink()

    def qr_callback(b: bytes) -> None:
        img.write_bytes(b)
        print(f"\n二维码 -> {img}")
        print("（已尝试自动打开，没弹出来就手动双击这个文件）")
        _open_file(img)

    def on_scanned() -> None:
        print("已扫码，请在手机上点确认……")

    print("正在获取登录二维码……")
    res = LoginManager(s, cfg).login_with_qr(qr_callback, on_scanned=on_scanned)
    if not res.success:
        raise SystemExit("登录失败或超时，重跑：zda login")
    rows = cookies_to_list(res.cookies)
    (DATA / "cookies.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"登录成功，已保存 {len(rows)} 条 cookie -> {DATA / 'cookies.json'}")


# ---------------------------------------------------------------- 课程


def cmd_courses(args) -> None:
    from zhs.ai.course import AiCourseManager

    s = session()
    rows = AiCourseManager(s).get_ai_course_list()
    if not rows:
        print("账号下没有 AI 智慧课程")
        return
    print(f"共 {len(rows)} 门 AI 课程：\n")
    out = []
    for r in rows:
        out.append({"name": r.get("courseName", ""), "courseId": r.get("courseId"), "classId": r.get("classId")})
        print(f"  {r.get('courseName')}")
        print(f"    courseId={r.get('courseId')}  classId={r.get('classId')}\n")
    DATA.mkdir(exist_ok=True)
    p = DATA / "execution.json"
    old = {}
    if p.exists():
        try:
            old = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            old = {}
    old["ai"] = out
    old.setdefault("zhidao", [])
    old.setdefault("hike", [])
    p.write_text(json.dumps(old, ensure_ascii=False, indent=4), encoding="utf-8")
    print(f"已写入 {p}，后面的命令会自动用第一门课")


def _knowledge_all(mgr, cid: int, cls: int) -> tuple[str, list[dict[str, Any]]]:
    info = mgr.get_knowledge_points(cid, cls)
    rows = []
    for theme in info.cake_theme_list:
        for kp in theme.knowledge_list:
            rows.append(
                {
                    "theme": theme.theme_name,
                    "kid": int(kp.knowledge_id),
                    "name": kp.knowledge_name,
                    "progress": kp.study_progress,
                }
            )
    return info.course_name, rows


def cmd_scan(args) -> None:
    from zhs.ai.course import AiCourseManager

    s = session()
    cid, cls = _course_ids(args)
    mgr = AiCourseManager(s)
    name, rows = _knowledge_all(mgr, cid, cls)
    done = [r for r in rows if r["progress"] >= 100]
    todo = [r for r in rows if r["progress"] < 100]
    print(f"课程：{name}")
    print(f"知识点 {len(rows)} 个，已满 {len(done)} 个，未满 {len(todo)} 个\n")
    if todo:
        print("未满的知识点：")
        for r in todo:
            print(f"  {r['progress']:>3}%  {r['kid']}  {r['name']}")
    WORK.mkdir(exist_ok=True)
    (WORK / "scan.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n明细已存 {WORK / 'scan.json'}")


def _fill_videos(mgr, s, cid: int, cls: int, kids: list[int], speed: float) -> int:
    """对指定知识点重播未完成的视频，返回实际处理的资源数"""
    from zhs.ai.video import AiVideoPlayer

    vp = AiVideoPlayer(s, speed=speed)
    n = 0
    for kid in kids:
        try:
            res = mgr.list_knowledge_resources(cid, cls, kid)
        except Exception as e:
            print(f"  kid {kid} 取资源失败: {type(e).__name__} {e}")
            continue
        todo = []
        for r in res:
            d = r.resources_detail
            is_video = (d.resources_type == 1 and d.resources_distribute_type == 3) or (
                d.resources_type == 2 and d.resources_distribute_type == 2
            )
            if is_video and r.study_status != 1:
                todo.append(r)
        for r in todo:
            d = r.resources_detail
            print(f"    重播 {d.resources_name[:34]} (从 {r.schedule}%)")
            try:
                vp.play_video(cid, cls, d.resources_file_id, kid, schedule=r.schedule, speed=speed, threshold=100)
                n += 1
            except Exception as e:
                print(f"      FAIL {type(e).__name__} {e}")
            time.sleep(0.6)
        time.sleep(0.6)
    return n


def cmd_play(args) -> None:
    from zhs.ai.course import AiCourseManager

    s = session()
    cid, cls = _course_ids(args)
    cfg = _cfg()
    mgr = AiCourseManager(s)
    name, rows = _knowledge_all(mgr, cid, cls)
    print(f"课程：{name}｜知识点 {len(rows)} 个")

    # 第 1 轮：全量快刷（只刷没动过的）
    if not args.no_fast:
        print(f"\n=== 第一轮：全量快刷 speed={args.speed} ===")
        try:
            mgr.run_course(cid, cls, cfg.ai, cfg.homework, video_config=cfg.video, no_homework=True, speed=args.speed)
        except Exception as e:
            print(f"快刷中断（可继续）：{type(e).__name__} {e}")

    # 后续轮：只补没满的，用慢速让服务端认时长
    for i in range(args.rounds):
        _, rows = _knowledge_all(mgr, cid, cls)
        todo = [r["kid"] for r in rows if r["progress"] < 100]
        if not todo:
            print(f"\n全部知识点已满（{len(rows)}/{len(rows)}）")
            break
        print(f"\n=== 补刷第 {i + 1} 轮：{len(todo)} 个知识点 speed={args.fill_speed} ===")
        for r in rows:
            if r["progress"] < 100:
                print(f"  {r['progress']:>3}%  {r['kid']}  {r['name'][:38]}")
        _fill_videos(mgr, s, cid, cls, todo, args.fill_speed)

    _, rows = _knowledge_all(mgr, cid, cls)
    done = sum(1 for r in rows if r["progress"] >= 100)
    print(f"\n结果：{done}/{len(rows)} 个知识点 100%")
    left = [r for r in rows if r["progress"] < 100]
    if left:
        print("仍没满（可以再跑一次 play，或调低 --fill-speed）：")
        for r in left:
            print(f"  {r['progress']:>3}%  {r['kid']}  {r['name']}")


def cmd_fill(args) -> None:
    """只补刷指定知识点（不给 ID 就补全部未满的）"""
    from zhs.ai.course import AiCourseManager

    s = session()
    cid, cls = _course_ids(args)
    mgr = AiCourseManager(s)
    if args.kids:
        kids = [int(x) for x in args.kids]
    else:
        _, rows = _knowledge_all(mgr, cid, cls)
        kids = [r["kid"] for r in rows if r["progress"] < 100]
    print(f"补刷 {len(kids)} 个知识点，speed={args.fill_speed}")
    n = _fill_videos(mgr, s, cid, cls, kids, args.fill_speed)
    print(f"处理了 {n} 个视频资源")
    _, rows = _knowledge_all(mgr, cid, cls)
    done = sum(1 for r in rows if r["progress"] >= 100)
    print(f"结果：{done}/{len(rows)} 个知识点 100%")


# ---------------------------------------------------------------- 作业


def paper_of(s, cid: int, cls: int, kid: int) -> dict[str, Any] | None:
    """查这个知识点有没有作业；有就返回 examTestId/paperId/masteryScore"""
    from zhs.ai.course import AiCourseManager

    url = f"{s.urls.ai}/run/gateway/t/stu/exam/questions-paper"
    data = {"scMapId": cid, "courseId": cls, "classId": cls, "knowledgeId": kid}
    try:
        r = AiCourseManager(s)._ai_query(url, data)
    except Exception:
        return None
    d = r.get("data") if isinstance(r, dict) else None
    if not d or not d.get("examTestId"):
        return None
    return d


def _q(s, url: str, data: dict[str, Any], method: str = "POST") -> dict[str, Any]:
    return s.ai_exam_query(url, data, method=method)


def _open(s, cid: int, eid: int, pid: int) -> None:
    _q(s, f"{s.urls.exam}/gateway/t/v1/exam/user/openExam", {"examTestId": eid, "examPaperId": pid, "courseId": cid})


def _sheet(s, eid: int, pid: int) -> list[dict[str, Any]]:
    r = _q(s, f"{s.urls.exam}/gateway/t/v1/exam/user/getExamSheetInfo", {"examTestId": eid, "examPaperId": pid}, "GET")
    return r["data"]["partSheetVos"][0]["questionSheetVos"]


def _qinfo(s, eid: int, pid: int, qid: int, ver: int) -> dict[str, Any]:
    r = _q(
        s,
        f"{s.urls.exam}/gateway/t/v1/question/getExamQuestionInfo",
        {"examTestId": eid, "examPaperId": pid, "questionId": qid, "version": ver},
        "GET",
    )
    return r["data"]


def cmd_list(args) -> None:
    """扫一遍全部知识点，列出谁有作业、已得多少分"""
    from zhs.ai.course import AiCourseManager

    s = session()
    cid, cls = _course_ids(args)
    mgr = AiCourseManager(s)
    name, rows = _knowledge_all(mgr, cid, cls)
    print(f"课程：{name}\n")
    print(f"{'知识点':<40}{'题数':>4}{'掌握度':>7}  知识点ID")
    hit = 0
    for r in rows:
        d = paper_of(s, cid, cls, r["kid"])
        if not d:
            continue
        hit += 1
        print(f"{r['name'][:38]:<40}{d['questionNum']:>4}{d['masteryScore']:>7}  {r['kid']}")
    if not hit:
        print("（当前没有待做的作业）")
    else:
        print(f"\n共 {hit} 个知识点有作业")


def cmd_pull(args) -> None:
    from zhs.utils.html import extract_text

    s = session()
    cid, cls = _course_ids(args)
    kid = int(args.kid)
    d = paper_of(s, cid, cls, kid)
    if not d:
        raise SystemExit(f"知识点 {kid} 没有作业")
    eid, pid = d["examTestId"], d["paperId"]
    _open(s, cid, eid, pid)
    questions = []
    for sh in _sheet(s, eid, pid):
        time.sleep(0.5)
        c = _qinfo(s, eid, pid, sh["questionId"], sh["version"])
        opts = [
            {"id": o.get("id"), "text": extract_text(o.get("content") or ""), "is_correct": o.get("is_correct")}
            for o in (c.get("optionVos") or [])
        ]
        questions.append(
            {
                "questionId": sh["questionId"],
                "version": sh["version"],
                "type": c.get("questionType"),
                "stem": extract_text(c.get("content") or ""),
                "options": opts,
            }
        )
    out = {"meta": {"knowledge_id": kid, "exam_test_id": eid, "exam_paper_id": pid, "paper": d}, "questions": questions}
    WORK.mkdir(exist_ok=True)
    jp = WORK / f"{kid}.json"
    jp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    # 同时输出一份给人和 AI 看的 Markdown
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    lines = [f"# 作业 {kid}", "", f"- examTestId: {eid}", f"- paperId: {pid}", f"- 题数: {len(questions)}", ""]
    for i, q in enumerate(questions, 1):
        t = QT_NAME.get(q["type"], str(q["type"]))
        lines.append(f"## 第 {i} 题（{t}）id={q['questionId']}")
        lines.append("")
        lines.append(q["stem"])
        lines.append("")
        for j, o in enumerate(q["options"]):
            lines.append(f"- **{letters[j]}**. {o['text']}")
        if not q["options"]:
            lines.append("> 填空题，答案请直接给文本；多空用 `/` 分隔")
        lines.append("")
    mp = WORK / f"{kid}.md"
    mp.write_text("\n".join(lines), encoding="utf-8")

    print(f"{len(questions)} 题 -> {jp}")
    print(f"           -> {mp}")
    print()
    for i, q in enumerate(questions, 1):
        print(f"[{i}] {QT_NAME.get(q['type'], q['type'])} {q['stem'][:60]}")
        for j, o in enumerate(q["options"]):
            print(f"     {letters[j]}. {o['text'][:60]}   (id={o['id']})")
    print(f"\n把答案写成 {WORK / f'{kid}_answers.json'}，然后：{CLI} push {kid}")


def _normalize(ans: Any, options: list[dict[str, Any]]) -> list[str]:
    """把 AI/人给的答案转成选项 id 列表。支持 id、字母、文本三种写法"""
    if ans is None:
        return []
    if isinstance(ans, (int, str)) and not isinstance(ans, bool):
        ans = [ans]
    ids: list[str] = []
    by_id = {str(o["id"]): o for o in options}
    by_text = {str(o["text"]).strip(): o for o in options}
    for a in ans:
        a = str(a).strip()
        if not a:
            continue
        if a in by_id:
            ids.append(a)
            continue
        if a.upper() in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" and len(a) == 1:
            idx = "ABCDEFGHIJKLMNOPQRSTUVWXYZ".index(a.upper())
            if idx < len(options):
                ids.append(str(options[idx]["id"]))
                continue
        if len(a) > 1 and all(c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" for c in a.upper()):
            for idx, ch in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
                if ch in a.upper() and idx < len(options):
                    ids.append(str(options[idx]["id"]))
            continue
        if a in by_text:
            ids.append(str(by_text[a]["id"]))
            continue
        if a.isdigit():
            ids.append(a)
    # 去重保序
    return list(dict.fromkeys(ids))


def cmd_push(args) -> None:
    from zhs.utils.html import extract_text

    s = session()
    cid, cls = _course_ids(args)
    kid = int(args.kid)
    jp = WORK / f"{kid}.json"
    ap = WORK / f"{kid}_answers.json"
    if not jp.exists():
        raise SystemExit(f"没拉过题，先：{CLI} pull {kid}")
    if not ap.exists():
        raise SystemExit(f"没有答案文件 {ap}")
    data = json.loads(jp.read_text(encoding="utf-8-sig"))
    meta, questions = data["meta"], data["questions"]
    try:
        raw = json.loads(ap.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError:
        raise SystemExit(f"{ap} 不是合法 JSON（别用记事本存成带 BOM 的也行，我会兼容；检查括号/逗号）")
    eid, pid = meta["exam_test_id"], meta["exam_paper_id"]

    by_q = {str(q["questionId"]): q for q in questions}
    _open(s, cid, eid, pid)
    sent = 0
    for qid, ans in raw.items():
        q = by_q.get(str(qid))
        if q is None:
            print(f"  跳过 {qid}：本次试卷里没有这道题")
            continue
        if q["options"]:
            ids = _normalize(ans, q["options"])
        else:
            ids = [str(x) for x in (ans if isinstance(ans, list) else [ans]) if str(x).strip()]
        if not ids:
            print(f"  跳过 {qid}：答案是空的")
            continue
        payload = {
            "recruitId": cid,
            "examTestId": eid,
            "examPaperId": pid,
            "questionId": int(qid),
            "dataVos": None,
            "answer": "#@#".join(ids),
        }
        try:
            _q(s, f"{s.urls.exam}/gateway/t/v1/answer/saveAnswer", payload)
            sent += 1
            print(f"  已填 {qid} = {'#@#'.join(ids)}")
        except Exception as e:
            print(f"  填失败 {qid}: {type(e).__name__} {e}")
        time.sleep(0.6)

    print(f"\n交卷（已填 {sent} 题）……")
    r = _q(
        s,
        f"{s.urls.exam}/gateway/t/v1/exam/user/submit",
        {"examTestId": eid, "courseId": cid, "courseType": 8, "examPaperId": pid, "aiKnlowledgeId": kid},
    )
    print(f"submit: {json.dumps(r, ensure_ascii=False)[:300]}")
    time.sleep(2)

    d = paper_of(s, cid, cls, kid)
    print(f"\n掌握度：{d['masteryScore'] if d else '?'}")

    # 逐题对错（提交后服务端会回正确选项）
    bank = bank_load()
    print()
    for sh in _sheet(s, eid, pid):
        c = _qinfo(s, eid, pid, sh["questionId"], sh["version"])
        ua = c.get("userAnswerVos") or []
        ok = bool(ua) and ua[0].get("is_correct") == 1
        right = [str(o["id"]) for o in (c.get("optionVos") or []) if o.get("is_correct") == 1]
        stem = extract_text(c.get("content") or "")
        opts = c.get("optionVos") or []
        if opts:
            rtexts = [extract_text(o.get("content") or "") for o in opts if o.get("is_correct") == 1]
        else:
            rtexts = [ua[0].get("answer")] if ua and ua[0].get("answer") else []
        if stem and rtexts:
            bank[_qkey(stem)] = rtexts
        mine = [a.get("answer") for a in ua]
        print(f"  {'✓' if ok else '✗'} {extract_text(c.get('content') or '')[:40]} | 我={mine} | 正确={right}")
        time.sleep(0.4)
    bank_save(bank)
    print(f"\n题库已更新（{len(bank)} 题）-> {_bank_path()}")


def _ask_one(q: dict[str, Any], letters: str) -> tuple[str, Any]:
    """问一道题。返回 (ok|skip|quit, value)"""
    while True:
        try:
            raw = input("答> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return ("quit", None)
        if raw.lower() == "q":
            return ("quit", None)
        if not raw or raw.lower() == "s":
            return ("skip", None)
        if q["options"]:
            ids = _normalize(raw, q["options"])
            if ids:
                return ("ok", ids)
            print("  ! 没对上选项，再试（字母 / 选项原文 / 选项 id 都行）")
            continue
        parts = [x.strip() for x in raw.replace("，", "/").replace("、", "/").split("/") if x.strip()]
        return ("ok", parts)


def cmd_quiz(args) -> None:
    """交互式答题：终端里逐题显示，你自己选。全程不需要任何 AI"""
    kid = int(args.kid)
    jp = WORK / f"{kid}.json"
    if not jp.exists():
        raise SystemExit(f"没拉过题，先：{CLI} pull {kid}")
    data = json.loads(jp.read_text(encoding="utf-8-sig"))
    questions = data["questions"]
    ap = WORK / f"{kid}_answers.json"
    answers: dict[str, Any] = {}
    if ap.exists():
        try:
            answers = json.loads(ap.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError:
            answers = {}

    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    print(f"共 {len(questions)} 题。")
    print("  选择题填字母，多选写成 AB 或 A,B")
    print("  填空题直接打答案，多空用 / 隔开")
    print("  回车 = 跳过这题，q = 保存退出\n")

    quit_now = False
    for i, q in enumerate(questions, 1):
        qid = str(q["questionId"])
        t = QT_NAME.get(q["type"], str(q["type"]))
        print("=" * 62)
        tag = f"  （上次答过: {answers.get(qid)}，直接回车会保留）" if qid in answers else ""
        print(f"[{i}/{len(questions)}] {t}{tag}")
        print(q["stem"])
        for j, o in enumerate(q["options"]):
            print(f"  {letters[j]}. {o['text']}")
        if not q["options"]:
            print("  （填空题）")
        st, val = _ask_one(q, letters)
        if st == "quit":
            quit_now = True
            break
        if st == "skip":
            continue
        answers[qid] = val
        print(f"  ✓ 记下了：{val}")

    WORK.mkdir(exist_ok=True)
    ap.write_text(json.dumps(answers, ensure_ascii=False, indent=2), encoding="utf-8")
    done = sum(1 for q in questions if str(q["questionId"]) in answers)
    print(f"\n已保存 {done}/{len(questions)} 题 -> {ap}")
    if quit_now or done < len(questions):
        print(f"未完待续：再跑 {CLI} quiz {kid} 接着答，答完跑 {CLI} push {kid} 交卷")
        return
    try:
        go = input("\n全部答完，现在交卷？(y/N) ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        go = ""
    if go == "y":
        cmd_push(argparse.Namespace(kid=kid, course=getattr(args, "course", None), klass=getattr(args, "klass", None)))
    else:
        print(f"好，随时跑 {CLI} push {kid} 交卷")


_UI_HTML = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>答题</title>
<style>
*{box-sizing:border-box}
body{margin:0;font:15px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;background:#f4f5f7;color:#1f2329;padding-bottom:90px}
header{position:sticky;top:0;background:#fff;border-bottom:1px solid #e5e6eb;padding:12px 20px;display:flex;align-items:center;gap:12px;z-index:9}
h1{font-size:16px;margin:0;font-weight:600}
#cnt{margin-left:auto;color:#86909c;font-size:13px}
main{max-width:780px;margin:0 auto;padding:16px}
.q{background:#fff;border-radius:10px;padding:16px 18px;margin-bottom:12px;box-shadow:0 1px 3px rgba(0,0,0,.05)}
.tag{display:inline-block;font-size:12px;color:#165dff;background:#e8f3ff;border-radius:4px;padding:1px 8px;margin-bottom:8px}
.stem{font-weight:600;margin-bottom:10px;white-space:pre-wrap}
.o{display:flex;gap:10px;align-items:flex-start;padding:10px 12px;border:1px solid #e5e6eb;border-radius:8px;margin-bottom:8px;cursor:pointer}
.o:hover{border-color:#94bfff;background:#f7faff}
.o.sel{border-color:#165dff;background:#e8f3ff}
.o input{margin-top:4px;flex:0 0 auto;width:16px;height:16px;accent-color:#165dff}
.o .lt{font-weight:700;color:#165dff;flex:0 0 18px}
textarea{width:100%;min-height:66px;border:1px solid #e5e6eb;border-radius:8px;padding:10px;font:inherit;resize:vertical}
textarea:focus{outline:none;border-color:#165dff}
footer{position:fixed;left:0;right:0;bottom:0;background:#fff;border-top:1px solid #e5e6eb;padding:12px 20px;display:flex;gap:12px;align-items:center}
button{border:0;border-radius:8px;padding:10px 24px;font:inherit;font-weight:600;cursor:pointer}
#go{background:#165dff;color:#fff}
#go:disabled{background:#c9cdd4;cursor:not-allowed}
#all{background:#f2f3f5}
.hint{color:#86909c;font-size:13px}
#res{white-space:pre-wrap;font:13px/1.55 Consolas,Menlo,monospace;background:#1f2329;color:#e5e6eb;border-radius:10px;padding:14px;margin-top:14px;display:none;max-height:420px;overflow:auto}
#mask{position:fixed;inset:0;background:rgba(255,255,255,.75);display:none;align-items:center;justify-content:center;font-weight:600;color:#165dff;z-index:99}
</style></head><body>
<header><h1>__TITLE__</h1><span id=cnt></span><span class=hint>点选项，选完点交卷</span></header>
<main><div id=qs></div><div id=res></div></main>
<footer><span class=hint id=tip>没选的题会空着交</span>
<button id=all class=hint>全部选 A</button><button id=go disabled>交卷</button></footer>
<div id=mask>正在交卷，别关页面…</div>
<script>
const DATA=__DATA__;
const TYPE={1:'单选',2:'多选',3:'填空',14:'判断'};
const L='ABCDEFGHIJKLMNOPQRSTUVWXYZ';
const ans={},box=document.getElementById('qs'),go=document.getElementById('go'),cnt=document.getElementById('cnt');
DATA.questions.forEach((q,i)=>{
  const d=document.createElement('div');d.className='q';
  const tag=document.createElement('div');tag.className='tag';
  tag.textContent=(TYPE[q.type]||'题')+' · 第'+(i+1)+'题';
  const stem=document.createElement('div');stem.className='stem';stem.textContent=q.stem;
  d.appendChild(tag);d.appendChild(stem);
  if(q.options.length){
    const multi=q.type===2;
    q.options.forEach((o,j)=>{
      const lab=document.createElement('label');lab.className='o';
      const inp=document.createElement('input');
      inp.type=multi?'checkbox':'radio';inp.name='q'+q.questionId;inp.value=String(o.id);
      const lt=document.createElement('span');lt.className='lt';lt.textContent=L[j];
      const tx=document.createElement('span');tx.textContent=o.text;
      lab.appendChild(inp);lab.appendChild(lt);lab.appendChild(tx);d.appendChild(lab);
    });
    d.addEventListener('change',e=>{
      const g=[...d.querySelectorAll('input')];
      g.forEach(x=>x.closest('.o').classList.toggle('sel',x.checked));
      const v=g.filter(x=>x.checked).map(x=>x.value);
      if(v.length)ans[q.questionId]=v;else delete ans[q.questionId];
      upd();
    });
  }else{
    const ta=document.createElement('textarea');
    ta.placeholder='填空题答案，多个空用 / 隔开';
    ta.addEventListener('input',()=>{
      const v=ta.value.trim();
      if(v)ans[q.questionId]=v.split('/').map(x=>x.trim()).filter(Boolean);
      else delete ans[q.questionId];
      upd();
    });
    d.appendChild(ta);
  }
  box.appendChild(d);
});
function upd(){
  const n=Object.keys(ans).length,t=DATA.questions.length;
  cnt.textContent='已答 '+n+' / '+t;
  go.disabled=n===0;
  document.getElementById('tip').textContent=n<t?('还有 '+(t-n)+' 题没答'):'全答完了';
}
document.getElementById('all').onclick=()=>{
  const a=document.querySelectorAll('.q');let k=0;
  DATA.questions.forEach((q,i)=>{
    if(!q.options.length)return;
    const first=a[i].querySelector('input');
    if(first&&!first.checked){first.checked=true;k++;
      a[i].querySelectorAll('input').forEach(x=>x.closest('.o').classList.toggle('sel',x.checked));
      ans[q.questionId]=[first.value];}
  });
  upd();
};
go.onclick=()=>{
  go.disabled=true;document.getElementById('mask').style.display='flex';
  fetch('/submit',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(ans)})
  .then(()=>poll());
};
function poll(){
  fetch('/status').then(r=>r.json()).then(s=>{
    if(!s.done){setTimeout(poll,1200);return;}
    document.getElementById('mask').style.display='none';
    const res=document.getElementById('res');res.style.display='block';res.textContent=s.log;
    go.textContent='再交一次';go.disabled=false;
    window.scrollTo({top:document.body.scrollHeight,behavior:'smooth'});
  }).catch(()=>setTimeout(poll,1500));
}
upd();
</script></body></html>
"""


def cmd_ui(args) -> None:
    """开一个本地网页答题：鼠标点选项，点交卷就提交并出分。不给 kid 自动挑下一个待做的"""
    import contextlib
    import http.server
    import io
    import threading
    import webbrowser

    cid, cls = _course_ids(args)
    kid = int(args.kid) if getattr(args, "kid", None) else None
    title = ""

    if kid is None:
        from zhs.ai.course import AiCourseManager

        s = session()
        mgr = AiCourseManager(s)
        name, rows = _knowledge_all(mgr, cid, cls)
        print(f"课程：{name}")
        print(f"扫描 {len(rows)} 个知识点，找还没满分的作业……")
        for r in rows:
            d = paper_of(s, cid, cls, r["kid"])
            if d and (d.get("masteryScore") or 0) < 97:
                kid, title = r["kid"], r["name"]
                print(f"→ 选中：{title}（当前 {d.get('masteryScore')} 分）")
                break
        if kid is None:
            raise SystemExit("没有待做的作业了，全部已达 97 分")

    jp = WORK / f"{kid}.json"
    if not jp.exists():
        print(f"没拉过题，先拉一份 {kid} ……\n")
        cmd_pull(argparse.Namespace(kid=kid, course=getattr(args, "course", None), klass=getattr(args, "klass", None)))
        print()

    data = json.loads(jp.read_text(encoding="utf-8-sig"))
    questions = data["questions"]
    meta = data["meta"]
    if not title:
        title = f"作业 {kid}"

    print(f"{title} · {len(questions)} 题")

    state = {"done": False, "log": "", "busy": False}
    lock = threading.Lock()

    def do_submit(answer_map: dict[str, Any]) -> None:
        with lock:
            ap = WORK / f"{kid}_answers.json"
            ap.write_text(json.dumps(answer_map, ensure_ascii=False, indent=2), encoding="utf-8")
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    cmd_push(argparse.Namespace(kid=kid, course=getattr(args, "course", None), klass=getattr(args, "klass", None)))
            except BaseException as e:
                buf.write(f"\n\n出错：{type(e).__name__}: {e}")
            state["log"] = buf.getvalue()[-8000:]
            state["done"] = True
            state["busy"] = False
            print(buf.getvalue())

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a) -> None:  # noqa: ANN002
            pass

        def _send(self, code: int, body: str, ctype: str = "application/json; charset=utf-8") -> None:
            b = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            try:
                self.wfile.write(b)
            except Exception:
                pass

        def do_GET(self) -> None:
            if self.path.startswith("/status"):
                self._send(200, json.dumps(state, ensure_ascii=False))
            else:
                self._send(200, page, "text/html; charset=utf-8")

        def do_POST(self) -> None:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n).decode("utf-8", "replace")
            if state["busy"]:
                self._send(409, '{"ok":false,"msg":"busy"}')
                return
            try:
                answer_map = json.loads(raw)
                if not isinstance(answer_map, dict):
                    raise ValueError
            except Exception:
                self._send(400, '{"ok":false}')
                return
            state["busy"] = True
            state["done"] = False
            state["log"] = ""
            threading.Thread(target=do_submit, args=(answer_map,), daemon=True).start()
            self._send(200, '{"ok":true}')

    payload = json.dumps(
        {
            "questions": [
                {
                    "questionId": q["questionId"],
                    "type": q["type"],
                    "stem": q["stem"],
                    "options": [{"id": o["id"], "text": o["text"]} for o in q["options"]],
                }
                for q in questions
            ]
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")
    page = _UI_HTML.replace("__DATA__", payload).replace("__TITLE__", title)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    print(f"\n浏览器已打开：{url}")
    print("点选项 → 点「交卷」。这个窗口别关，关掉就停了。\n")
    if not getattr(args, "no_browser", False):
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        srv.server_close()


def _qkey(stem: str) -> str:
    """题干指纹：只留汉字/字母/数字，去空格、去标点、全角转半角，跨试卷认同一道题"""
    import hashlib
    import unicodedata

    t = unicodedata.normalize("NFKC", stem or "")
    t = "".join(ch for ch in t if ch.isalnum())
    return hashlib.md5(t.encode("utf-8")).hexdigest()[:16]


def _guess(q: dict[str, Any], bank: dict[str, Any]) -> tuple[list[str], str]:
    """给一道题出答案。题库优先，没有就按题型猜。返回 (答案, 依据)"""
    stem = q.get("stem") or ""
    opts = q.get("options") or []
    hit = bank.get(_qkey(stem)) or []
    if hit:
        if opts:
            want = {str(x).strip() for x in hit}
            ids = [str(o["id"]) for o in opts if str(o["text"]).strip() in want]
            if ids:
                return ids, "题库"
        else:
            return [str(x) for x in hit], "题库"
    if not opts:
        return [], "不会"
    t = q.get("type")
    if t == 2:
        return [str(o["id"]) for o in opts], "多选→全选"
    if t == 14:
        for o in opts:
            if any(k in str(o["text"]) for k in ("正确", "对", "√", "是")):
                return [str(o["id"])], "判断→选「正确」"
        return [str(opts[0]["id"])], "判断→选首个"
    best = max(opts, key=lambda o: len(str(o["text"]).strip()))
    return [str(best["id"])], "单选→选最长"


def cmd_auto(args) -> None:
    """全自动：不用你答、也不用 AI。题库 + 规则先猜，交卷后把正确项记进题库，反复做到满分"""
    from zhs.utils.html import extract_text

    s = session()
    cid, cls = _course_ids(args)
    target = args.target
    rounds = max(1, args.rounds)

    kids = [int(x) for x in args.kids] if args.kids else None
    if kids is None:
        from zhs.ai.course import AiCourseManager

        mgr = AiCourseManager(s)
        _, rows = _knowledge_all(mgr, cid, cls)
        print(f"扫描 {len(rows)} 个知识点，找没到 {target} 分的作业……")
        kids = []
        for r in rows:
            d = paper_of(s, cid, cls, r["kid"])
            if d and (d.get("masteryScore") or 0) < target:
                kids.append(r["kid"])
    if not kids:
        print(f"没有低于 {target} 分的作业，全部已完成")
        return
    print(f"有 {len(kids)} 个作业要做，目标 {target} 分，每个最多试 {rounds} 轮\n")

    bank = bank_load()
    print(f"本地题库已有 {len(bank)} 题\n")
    results: list[tuple[int, int]] = []

    for idx, kid in enumerate(kids, 1):
        print(f"=== [{idx}/{len(kids)}] 知识点 {kid} ===")
        best = 0
        for rd in range(1, rounds + 1):
            d = paper_of(s, cid, cls, kid)
            if not d:
                print("  没有作业，跳过")
                break
            best = d.get("masteryScore") or 0
            if best >= target:
                print(f"  已达标 {best} 分，不用做")
                break
            eid, pid = d["examTestId"], d["paperId"]
            _open(s, cid, eid, pid)
            qs: list[dict[str, Any]] = []
            for sh in _sheet(s, eid, pid):
                time.sleep(0.4)
                c = _qinfo(s, eid, pid, sh["questionId"], sh["version"])
                qs.append(
                    {
                        "questionId": sh["questionId"],
                        "version": sh["version"],
                        "type": c.get("questionType"),
                        "stem": extract_text(c.get("content") or ""),
                        "options": [
                            {"id": o.get("id"), "text": extract_text(o.get("content") or "")}
                            for o in (c.get("optionVos") or [])
                        ],
                    }
                )
            print(f"  第 {rd} 轮：{len(qs)} 题")
            for q in qs:
                ans, how = _guess(q, bank)
                if not ans:
                    print(f"    - {q['stem'][:26]} … 跳过（{how}）")
                    continue
                _q(
                    s,
                    f"{s.urls.exam}/gateway/t/v1/answer/saveAnswer",
                    {
                        "recruitId": cid,
                        "examTestId": eid,
                        "examPaperId": pid,
                        "questionId": q["questionId"],
                        "dataVos": None,
                        "answer": "#@#".join(ans),
                    },
                )
                print(f"    - {q['stem'][:26]} … {how}")
                time.sleep(0.5)
            _q(
                s,
                f"{s.urls.exam}/gateway/t/v1/exam/user/submit",
                {"examTestId": eid, "courseId": cid, "courseType": 8, "examPaperId": pid, "aiKnlowledgeId": kid},
            )
            time.sleep(2)
            d2 = paper_of(s, cid, cls, kid)
            best = (d2 or {}).get("masteryScore") or 0
            print(f"  → 得分 {best}")

            # 把服务端回传的正确答案记进题库（按题干存，换卷也认）
            for sh in _sheet(s, eid, pid):
                c = _qinfo(s, eid, pid, sh["questionId"], sh["version"])
                stem = extract_text(c.get("content") or "")
                opts = c.get("optionVos") or []
                if opts:
                    texts = [extract_text(o.get("content") or "") for o in opts if o.get("is_correct") == 1]
                else:
                    ua = c.get("userAnswerVos") or []
                    texts = [ua[0].get("answer")] if ua and ua[0].get("answer") else []
                if stem and texts:
                    bank[_qkey(stem)] = texts
                time.sleep(0.3)
            bank_save(bank)
            print(f"  题库累计 {len(bank)} 题")
            if best >= target:
                break
        results.append((kid, best))
        print()

    print("=" * 50)
    ok = sum(1 for _, sc in results if sc >= target)
    for kid, sc in results:
        print(f"  {'✓' if sc >= target else '·'} {kid}  {sc} 分")
    print(f"\n达标 {ok}/{len(results)}。没满分就再跑一次 {CLI} auto —— 题库会越来越准")


def cmd_solve(args) -> None:
    """题库 + 规则自动答卷（auto 的单轮版，题库不够时也能猜）"""
    args.rounds = 1
    if not getattr(args, "target", None):
        args.target = 97
    cmd_auto(args)


# ---------------------------------------------------------------- 报告


def cmd_report(args) -> None:
    from zhs.ai.course import AiCourseManager

    s = session()
    cid, cls = _course_ids(args)
    mgr = AiCourseManager(s)
    name, rows = _knowledge_all(mgr, cid, cls)
    themes: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        themes.setdefault(r["theme"], []).append(r)
    done = sum(1 for r in rows if r["progress"] >= 100)

    hw = []
    for r in rows:
        d = paper_of(s, cid, cls, r["kid"])
        if d:
            hw.append({"name": r["name"], "kid": r["kid"], "num": d["questionNum"], "score": d["masteryScore"]})

    lines = [
        f"# {name} · 刷课报告",
        "",
        f"- courseId: `{cid}` / classId: `{cls}`",
        f"- 知识点：**{done}/{len(rows)}** 达到 100%",
        f"- 作业：**{len(hw)}** 份",
        "",
        "## 学习进度",
        "",
        "| 主题 | 完成 |",
        "|---|---|",
    ]
    for t, rs in themes.items():
        ok = sum(1 for x in rs if x["progress"] >= 100)
        lines.append(f"| {t} | {ok}/{len(rs)} |")
    if hw:
        lines += ["", "## 作业成绩", "", "| 知识点 | 题数 | 掌握度 |", "|---|---|---|"]
        for h in hw:
            lines.append(f"| {h['name']} | {h['num']} | {h['score']} |")
        avg = sum(h["score"] for h in hw) / len(hw)
        lines += ["", f"平均掌握度 **{avg:.1f}**"]
    left = [r for r in rows if r["progress"] < 100]
    if left:
        lines += ["", "## 还没满的知识点", "", "| 知识点 | 进度 | ID |", "|---|---|---|"]
        for r in left:
            lines.append(f"| {r['name']} | {r['progress']}% | {r['kid']} |")

    WORK.mkdir(exist_ok=True)
    p = WORK / "REPORT.md"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:40]))
    print(f"\n完整报告 -> {p}")


# ---------------------------------------------------------------- 安装


def cmd_install(args) -> None:
    frozen = getattr(sys, "frozen", False)
    if not frozen:
        print("== 1/3 安装/升级 zhs ==")
        subprocess.run([sys.executable, "-m", "pip", "install", "-U", "zhs"], check=False)
        print("\n== 2/3 给 zhs 打补丁（修 ResourceDetail 校验 bug）==")
        subprocess.run([sys.executable, str(ROOT / "patch_zhs.py")], check=False)
        print("\n== 3/3 初始化配置 ==")
    else:
        print("== 免安装版：zhs 与补丁已内置，跳过 pip ==")
        print("== 初始化配置 ==")

    _need_zhs()
    from zhs.config import ConfigManager

    DATA.mkdir(exist_ok=True)
    cm = ConfigManager()
    cfg = cm.load()
    cfg.homework.threshold = 100
    cfg.homework.max_submit = 3
    try:
        cm.save(cfg)
        print(f"配置已写入 {DATA / 'config.toml'}")
    except Exception as e:
        print(f"写配置失败（不影响使用）：{type(e).__name__} {e}")
    print("\n完成。下一步：python zda.py login" if not frozen else "\n完成。下一步：zda.exe login")


# ---------------------------------------------------------------- 入口


def build() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="zda", description="知到 AI 课程刷课 + 作业工具")
    p.add_argument("--course", help="courseId（默认从 .zhs/execution.json 读）")
    p.add_argument("--class", dest="klass", help="classId")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("install", help="装依赖 + 打补丁 + 初始化")
    sub.add_parser("login", help="扫码登录")
    sub.add_parser("courses", help="列出 AI 课程")
    sub.add_parser("scan", help="看进度总览")

    sp = sub.add_parser("play", help="刷课到 100%%")
    sp.add_argument("--speed", type=float, default=8.0, help="快刷倍速，默认 8")
    sp.add_argument("--fill-speed", type=float, default=2.0, help="补刷倍速，默认 2")
    sp.add_argument("--rounds", type=int, default=3, help="补刷轮数，默认 3")
    sp.add_argument("--no-fast", action="store_true", help="跳过第一轮全量快刷")

    sp = sub.add_parser("fill", help="只补刷未满的知识点")
    sp.add_argument("kids", nargs="*", help="知识点 ID，不给就补全部")
    sp.add_argument("--fill-speed", type=float, default=2.0)

    sub.add_parser("list", help="列出有作业的知识点")

    sp = sub.add_parser("pull", help="拉题")
    sp.add_argument("kid")

    sp = sub.add_parser("push", help="交卷")
    sp.add_argument("kid")

    sp = sub.add_parser("auto", help="全自动做完所有作业：不用你答，也不用 AI（推荐）")
    sp.add_argument("kids", nargs="*", help="知识点 ID，不给就做全部没满分的")
    sp.add_argument("--target", type=int, default=97, help="目标分数，默认 97")
    sp.add_argument("--rounds", type=int, default=3, help="每个作业最多试几轮，默认 3")

    sp = sub.add_parser("ui", help="网页答题：鼠标点选项，点交卷就交（想自己点就用这个）")
    sp.add_argument("kid", nargs="?", help="知识点 ID，不给就自动挑一个待做的")
    sp.add_argument("--no-browser", action="store_true", help="不自动开浏览器，只打印地址")

    sp = sub.add_parser("quiz", help="交互式答题，终端里自己选，不用 AI")
    sp.add_argument("kid")

    sp = sub.add_parser("solve", help="用本地题库自动交卷")
    sp.add_argument("kids", nargs="*")
    sp.add_argument("--target", type=int, default=97, help="低于这个分才做，默认 97")

    sub.add_parser("report", help="生成报告")
    return p


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding=_ENC, errors="replace", line_buffering=True)
        except Exception:
            pass
    _quiet()
    try:
        os.chdir(ROOT)  # 让 zhs 的 get_data_dir() 指向本目录的 .zhs
    except Exception:
        pass
    args = build().parse_args()
    if not args.cmd:
        print(__doc__)
        return
    fn = {
        "install": cmd_install,
        "login": cmd_login,
        "courses": cmd_courses,
        "scan": cmd_scan,
        "play": cmd_play,
        "fill": cmd_fill,
        "list": cmd_list,
        "pull": cmd_pull,
        "push": cmd_push,
        "auto": cmd_auto,
        "ui": cmd_ui,
        "quiz": cmd_quiz,
        "solve": cmd_solve,
        "report": cmd_report,
    }.get(args.cmd)
    if fn is None:
        print(__doc__)
        return
    fn(args)


if __name__ == "__main__":
    main()

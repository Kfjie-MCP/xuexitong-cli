# -*- coding: utf-8 -*-
"""MCP 工具层：把 ChaoxingClient 的结构化数据渲染成可读文本。

工具与旧版单文件版完全同名同参，已注册过的 MCP 客户端配置无需改动。
"""

from __future__ import annotations

import functools
import json
import os
from datetime import datetime, timedelta
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .client import (_TZ_CN, ChaoxingClient, strip_tags, week_in_schedule, ms_to_date)
from . import __version__

mcp = FastMCP("xuexitong", instructions=(
    "学习通（超星）MCP：课表、课程、作业、考试、通知、资料区、章节任务点内嵌课件。"
    "【重要：给 ChatGPT 直接读取课件】用户提出“打开、获取、下载到聊天、上传给 GPT、讲解、"
    "总结、阅读某节 PPT/PPTX/PDF”等请求时，已知课程名和章节名就直接调用 "
    "read_chapter_original(course, chapter)，不必先查询 objectid；"
    "工具会本地缓存优先，自动定位该章节唯一的原始文件，并向聊天返回 MCP 原生文件附件。"
    "若同章节有多个候选，按工具报错用 file_keyword（文件名）消歧；章节不清楚时才先调用 "
    "list_chapter_resources。工具提供的 resource_link 由 ChatGPT 通过已连接的 MCP "
    "resources/read 读取原始字节。读取完成后直接回答用户对文件内容的请求。"
    "不要把服务端路径、内部资源 URI、外部下载 URL 当作文件交付方式展示给用户，"
    "更不要建议用户自己用 curl/浏览器下载。"
    "新会话需要熟悉工具先调用 get_mcp_capabilities；"
    "同名课程先用 search_courses 确定 clazzid:数字 以免选错课程。"
    "跨模块快速浏览与检索请用 get_course_snapshot 或 search_course_content。"
    "课程资料区的 PDF/PPTX 即使超过 20 MiB，也优先调用 "
    "read_material_original(course,file_keyword或data_id) 提供完整原件；"
    "ChatGPT 演示文稿标称上限 512MB，但 MCP 实际接收仍取决于客户端。"
    "只有客户端无法读取完整资源时，才用 read_material_text 按页获取正文，"
    "或 read_material_slide_part(course,data_id,start_slide) 获取较小的原格式分片。"
    "不要仅因为文件超过 20 MiB 就提前分片或只凭文件名总结。"
    "复杂数学公式与图片应尽量依据完整课件。"
    "课程资料区原文件接口为 read_material_original(course,file_keyword或data_id)，"
    "章节内嵌 PPT 仍用 read_chapter_original，均通过资源接口直接读文件；"
    "download_chapter_resource 和 download_material 仅保存到 MCP 服务器，"
    "不能让 ChatGPT 直接阅读，除非用户明确要求“保存到服务器”才用。"
    "章节教学视频旁的 PPT 属于章节任务点，不属于课程资料区。"
    "个人云盘文件先 list_pan_files(folder_id)，再 read_pan_file(file_name或file_id,folder_id)；"
    "read_pan_file 通过 MCP resource_link + resources/read 直接完整交付 GPT，"
    "不只是保存到服务器，不要默认分页或转换。"

    "用户询问作业题目时先 list_homework(course)。待做简答题用 read_pending_homework(course, work_id)。草稿和正式提交分开，先 preview_homework 核对，再按用户明确的写入意图使用票据。"
    "用户询问某门课程已完成考试、查看试卷详情、自己的答案或解析时，"
    "先调用 list_course_exams(course)，再调用 read_exam_paper(course,index)；"
    "试卷中标有公式图片时用 read_exam_image(course,index,question_no) 获取原图；"
    "原 list_exams 仅为旧全校聚合，不能代替课程考试。"

    "用 read_homework_questions(course,index) 阅读可见已批阅试卷，"
    "不要把作业列表显示的题目标题当作完整题干。"
    "用户要求查询课上的答题、问卷、随堂练习、主题讨论活动标题时，"
    "优先调用 list_classroom_activities(course,kind)，不用进入作业系统；"
    "此接口只提供活动标题与日期，不代表拿到了题干、选项或答案。"
    "课堂活动在12月20日等日期发布的PPT/附件使用 "
    "list_classroom_files(course,date) → read_classroom_file(course,date,file_keyword)，"
    "它不同于资料区 read_material_original，优先整份原件经 resources/read 交付。"

    "阅读章节讨论题原文请调用 list_chapter_tasks(course,chapter,kind=讨论) "
    "或 read_task_content(course,chapter)，支持直接填第六章；"
    "可见的是题干和作答要求，未开放回帖和测验选项接口。"
    "用户希望阅读某条学校或老师通知的完整正文时，用 "
    "read_notice_full_text(keyword,index)，不要只给 160 字摘要；"
    "课程独立讨论区与课堂活动里的主题讨论不同。"
    "用户询问临期通知、即将截止、近期待办、快到期任务时，"
    "优先调用 list_near_deadline_tasks() 读取学习通官方学习规划；"
    "官方聚合约每四小时刷新，不代表实时完整的所有任务；"
    "无签到或刷课功能。服务端已配置学习通登录凭据。"
))


# ChatGPT 文件实体化应走 MCP 连接本身，不能依赖其沙箱直接解析公网域名。
# 工具调用仅返回短资源 URI；模型/客户端需要原始字节时才调用 resources/read。
def _register_original_file_resources() -> None:
    """为各文件格式注册带独立 MIME 类型的资源模板。"""
    from pathlib import Path
    from urllib.parse import unquote
    from .native_files import _MIME_TYPES
    from .resource_cache import read_download_ticket

    for suffix, mime in _MIME_TYPES.items():
        def make_reader(expected_suffix: str):
            def read_original_resource(ticket: str, filename: str) -> bytes:
                name = unquote(filename)
                if Path(name).suffix.lower() != expected_suffix:
                    raise ValueError("请求文件格式与资源 URI 不一致")
                return read_download_ticket(ticket, name)
            return read_original_resource

        mcp.resource(
            "xuexitong-file:///attachments/" + suffix[1:] +
            "/{ticket}/{filename}",
            name="xuexitong_original_" + suffix[1:],
            description="从服务器已验证的 72 小时缓存读取原始课程附件",
            mime_type=mime,
        )(make_reader(suffix))


_register_original_file_resources()

_WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


@functools.lru_cache(maxsize=1)
def _client() -> ChaoxingClient:
    """进程内共享一个客户端（连接复用 + cookie 持久化）。"""
    return ChaoxingClient()


def _fmt(exc: Exception) -> str:
    """缩短异常并抹去请求签名参数，避免敏感查询串进入聊天。"""
    import re

    message = " ".join(str(exc).split()) or exc.__class__.__name__

    def redact_url(match):
        url = match.group(0)
        return url.partition("?")[0] + "?[redacted]" if "?" in url else url

    message = re.sub(r"https?://\S+", redact_url, message)
    message = re.sub(
        r"(?i)\b(enc|openc|stuenc|token|password|signature|key)=\S+",
        r"\1=[redacted]", message,
    )
    return message[:450]


# ---------------------------------------------------------------- 登录 / 资料 / 课表 / 课程

@mcp.tool()
def login(phone: str = "", password: str = "") -> str:
    """登录学习通（手机号+密码），成功后会话持久化到本地，供其他工具使用。
    不传参数时自动使用 config.json 或环境变量 CHAOXING_PHONE/CHAOXING_PASSWORD 中的凭据。"""
    s = _client()
    res = s.login(phone or None, password or None)
    if not res.ok:
        return "登录失败：" + res.msg
    name = ""
    try:
        profile = s.fetch_profile()
        name = profile.get("name") or ""
    except Exception:
        pass
    return f"登录成功：{name or phone or '已配置账号'}"


@mcp.tool()
def get_profile() -> str:
    """查询个人资料：姓名、学校、uid、fid、当前学年学期。
    学习通个人中心的学号字段接口已停用，故不含学号。"""
    s = _client()
    lg = s.ensure_login()
    if not lg.ok:
        return lg.msg
    try:
        p = s.fetch_profile()
        lines = [f"姓名: {p['name']}", f"学校: {p['school']}",
                 f"uid:  {p['uid']}", f"fid:  {p['fid']}"]
        if p.get("schoolYear"):
            lines.append(f"课表学期: {p['schoolYear']} 学年第 {p['semester']} 学期")
        return "\n".join(lines)
    except Exception as e:
        return f"查询个人资料失败: {_fmt(e)}"


@mcp.tool()
def get_schedule(week: int = 0) -> str:
    """查询本学期课表。week 不传或传 0 返回全学期汇总（同一节课合并成
    周次区间；首次需逐周拉取，稍慢，结果缓存 10 分钟）；传周数（如 3）
    只返回第 3 周的课，并给出每个安排的真实日期。
    星期按服务端协议"周一=1"解释（用下发 day 字段交叉验证过）。"""
    s = _client()
    lg = s.ensure_login()
    if not lg.ok:
        return lg.msg
    try:
        data = s.fetch_schedule(week) if week else s.fetch_schedule_full()
    except Exception as e:
        return f"课表接口请求失败: {_fmt(e)}"
    cur = data["curriculum"]
    week_now = cur.get("realCurrentWeek") or cur.get("currentWeek")
    head = (f"学期 {cur.get('schoolYear')} 第 {cur.get('semester')} 学期 | "
            f"当前第 {week_now} 周 | 学号用户 {cur.get('userName')}")
    first_monday = None
    try:
        if cur.get("firstWeekDate"):
            first_monday = ms_to_date(cur["firstWeekDate"])
    except Exception:
        pass
    if first_monday and week_now:
        span0 = first_monday + timedelta(days=(int(week_now) - 1) * 7)
        head += f" | 本周 {span0:%m-%d} ~ {span0 + timedelta(days=6):%m-%d}"
    if week:
        head += f" | 筛选：第 {week} 周"
        if not first_monday:
            head += "（缺学期起始日，无法显示日期）"
    else:
        head += " | 全学期汇总"
    lines = [head]
    rows = []
    for les in data["lessons"]:
        weeks_str = str(les.get("weeks") or "")
        if week and not week_in_schedule(weeks_str, week):
            continue
        begin = int(les.get("beginNumber") or 0)
        length = int(les.get("length") or 1)
        dow = int(les.get("dayOfWeek") or 1)  # 1=周一 … 7=周日
        weekday = _WEEKDAYS[(dow - 1) % 7]
        when = ""
        if week and first_monday:
            when = f"{first_monday + timedelta(days=(week - 1) * 7 + dow - 1):%m-%d} "
        rows.append({
            "课名": les.get("name") or les.get("displayCourseName") or "?",
            "星期": weekday,
            "节次": (f"第{begin}-{begin + length - 1}节" if length > 1 else f"第{begin}节"),
            "教室": les.get("location") or "",
            "老师": les.get("teacherName") or "",
            "周次": weeks_str,
            "when": when,
        })
    rows.sort(key=lambda x: (_WEEKDAYS.index(x["星期"]),
                             int("".join(ch for ch in x["节次"] if ch.isdigit()) or 0)))
    for r in rows:
        lines.append(f"{r['when']}{r['星期']} {r['节次']:>8} | {r['课名']} | "
                     f"{r['教室']} | {r['老师']} | 周{r['周次']}")
    if not rows:
        lines.append(f"（第 {week} 周无课）" if week else "（本学期课表为空）")
    return "\n".join(lines)


@mcp.tool()
def export_schedule_ics(save_dir: str, filename: str = "课表.ics") -> str:
    """把本学期课表导出为 .ics 日历文件（可导入手机/电脑日历 App），
    覆盖全学期所有周次的课。日期与上下课钟点均取自学校在服务端配置的
    学期起始日与真实节次表，每节课自带 30 分钟前提醒。save_dir 为绝对路径。"""
    s = _client()
    lg = s.ensure_login()
    if not lg.ok:
        return lg.msg
    try:
        from .client import build_ics
        data = s.fetch_schedule_full()
        ics = build_ics(data["lessons"], data["curriculum"],
                        cal_name=f"课表-{data['curriculum'].get('schoolYear', '')}")
    except Exception as e:
        return f"生成日历失败: {_fmt(e)}"
    try:
        os.makedirs(save_dir, exist_ok=True)
        path = os.path.join(save_dir, filename)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(ics)
    except Exception as e:
        return f"写入文件失败: {_fmt(e)}"
    events = ics.count("BEGIN:VEVENT")
    return (f"已导出: {path}\n共 {events} 节课（含 30 分钟前提醒）。"
            f"导入日历 App 时选择该文件即可；时间为学校节次表的真实上下课时间。")


@mcp.tool()
def list_courses() -> str:
    """列出我学的全部课程（含课程ID/班级ID/cpi，供资料与作业工具使用）。"""
    s = _client()
    lg = s.ensure_login()
    if not lg.ok:
        return lg.msg
    try:
        courses = s.fetch_courses()
    except Exception as e:
        return f"课程列表请求失败: {_fmt(e)}"
    lines = [f"共 {len(courses)} 门课（课名 | 老师 | courseid/clazzid/cpi）"]
    for c in sorted(courses, key=lambda c: -int(c["courseid"])):
        lines.append(f"{c['name']} | {c['teacher']} | {c['courseid']}/{c['clazzid']}/{c['cpi']}")
    return "\n".join(lines)




@mcp.tool()
def search_courses(
    keyword: str = "", teacher: str = "", limit: int = 30,
    refresh: bool = False,
) -> str:
    """检索学习通已加入的课程及教学班，并帮助 AI 正确选择课程身份。

    keyword 可填课名/课程ID/班级ID，teacher 可筛选教师，refresh=True 刷新课程。
    同名多教学班不再任意选择第一门，后续课程工具可用
    course="clazzid:数字" 精确指定相应课程，避免读错班级。
    """
    from .course_resolver import search_courses as choose
    try:
        cli = _client()
        login = cli.ensure_login()
        if not login.ok:
            raise RuntimeError(login.msg)
        courses = cli.fetch_courses(refresh=refresh)
        matched = choose(courses, keyword, teacher, limit)
        lines = [
            f"学习通课程匹配 {len(matched)} 项"
            f"（账号课程共 {len(courses)} 项；"
            f"关键词={keyword or '不限'}，老师={teacher or '不限'}）。"
        ]
        for item in matched:
            lines.append(
                f"《{item['name']}》 | 老师：{item.get('teacher') or '未知'} | "
                f"courseid={item['courseid']} | clazzid={item['clazzid']} | cpi={item['cpi']}"
            )
        if not matched:
            lines.append("没有匹配课程，请换关键词或 refresh=True 刷新。")
        lines.append("重名时，后续工具用 course=\"clazzid:具体数字\" 精确选择。")
        return "\n".join(lines)
    except Exception as exc:
        return "检索课程失败：" + _fmt(exc)


@mcp.tool()
def list_material_tree(
    course: str, file_keyword: str = "", max_depth: int = 3,
    limit: int = 60, folder_data_id: int = 0, folder_enc: str = "",
    refresh: bool = False,
) -> str:
    """一次性列出课程资料区子文件夹中的文件和 data_id，适合后续直接读取。

    默认递归 3 层；file_keyword 可按文件名筛选，max_depth 最大 4。
    文件夹元数据缓存 10 分钟，refresh=True 强制重新获取。
    返回匹配文件的完整相对路径和 data_id；
    要交给 GPT 直接阅读时，用 read_material_original(course,data_id)。
    不会下载文件、不会使用写入接口；遇无权文件夹明确报错而非误报为空。
    """
    from .material_native import scan_materials
    try:
        cli = _client()
        login = cli.ensure_login()
        if not login.ok:
            raise RuntimeError(login.msg)
        found = cli.find_course(course)
        if not found:
            raise ValueError("没有找到课程")
        hits = scan_materials(
            cli, found, keyword=file_keyword, max_depth=max_depth,
            folder_data_id=folder_data_id, folder_enc=folder_enc,
            refresh=refresh)
        n = max(1, min(100, int(limit)))
        lines = [
            f"《{found['name']}》资料树，扫描深度≤{max(1,min(4,int(max_depth)))}，"
            f"命中 {len(hits)} 个文件，展示 {min(n,len(hits))} 个。"
        ]
        for item in hits[:n]:
            lines.append(
                f"{item['path']} | 类型={item['type']} | data_id={item['data_id']}"
            )
        if not hits:
            lines.append("指定范围没有文件；若文件在更深层，请加大 max_depth 或指定子目录。")
        lines.append(
            "直接读取文件请使用 read_material_original(course, data_id=上述ID)，"
            "无需用户自行下载。"
        )
        return "\n".join(lines)
    except Exception as exc:
        return "查询课程资料树失败：" + _fmt(exc)


@mcp.tool()
def get_course_snapshot(
    course: str, sources: str = "homework,activities,materials",
    limit: int = 6, refresh: bool = False,
) -> str:
    """批量查询一门课程的作业、课堂活动、资料、章节与临期任务概况。

    用户说“概览某门课有哪些东西”“看看这门课的更新”时优先用此工具。
    sources 逗号分隔，允许 homework,materials,activities,chapters,near,exams，
    默认仅三个轻量来源（资料区只取第一层）；每项限制展示数量。
    多来源独立失败隔离，失败不能解释为没有作业；缓存完整结果 5 分钟。
    """
    from .toolkit import get_course_snapshot as gather, render_snapshot
    try:
        cli = _client()
        login = cli.ensure_login()
        if not login.ok:
            raise RuntimeError(login.msg)
        found = cli.find_course(course)
        if not found:
            raise ValueError("未找到课程，请先使用 search_courses")
        return render_snapshot(
            gather(cli, found, sources=sources, limit=limit, refresh=refresh))
    except Exception as exc:
        return "课程概览查询失败：" + _fmt(exc)


@mcp.tool()
def search_course_content(
    course: str, keyword: str,
    sources: str = "homework,activities,materials,chapters",
    limit: int = 30, max_depth: int = 3,
) -> str:
    """跨课程作业标题、课堂活动、资料区文件和章节目录检索关键词。

    例如查找“实验报告”“申论”“Decision Tree”；sources 可按需调整为
    homework,activities,materials,chapters,near,exams 的任意最多四种来源。
    返回来源、标题、ID 供 read_homework_questions/read_material_original/
    read_task_content 等进一步阅读全文。不会扫描全部章节详细卡片，
    也不会推测未公开试卷内容。课程资料区深度搜索可能较慢。
    """
    from .toolkit import search_course_content as retrieve, render_search
    try:
        cli = _client()
        login = cli.ensure_login()
        if not login.ok:
            raise RuntimeError(login.msg)
        found = cli.find_course(course)
        if not found:
            raise ValueError("未找到课程，请先使用 search_courses")
        return render_search(retrieve(
            cli, found, keyword, sources=sources,
            limit=limit, max_depth=max_depth))
    except Exception as exc:
        return "跨来源检索失败：" + _fmt(exc)


@mcp.tool()
def get_mcp_capabilities() -> str:
    """列出当前学习通 MCP 的真实可用工具、入口规则、支持格式和已知缺口。

    不联网，不触碰账号；适合全新 GPT 会话快速了解如何读课件、课上题、
    通知全文、原生临期任务、已批阅作业与课程资料，不需要看 README。
    """
    from .native_files import _MIME_TYPES
    names = {t.name for t in mcp._tool_manager.list_tools()}
    workflows = [
        ("查课程/消歧", "search_courses → course='clazzid:数字'"),
        ("课程概览/关键词", "get_course_snapshot / search_course_content"),
        ("章节文件直接读", "read_chapter_original(course,chapter)"),
        ("资料区文件直接读", "read_material_original(course,file_keyword或data_id)"),
        ("个人云盘文件直接读", "list_pan_files(folder_id) → read_pan_file(file_name或file_id,folder_id)"),
        ("课堂活动附件直接读", "list_classroom_files(course,date) → read_classroom_file(course,date,file_keyword)"),
        ("原件读取失败时回退到正文", "read_material_text(course,data_id,start_page)"),
        ("原件读取失败时回退到分片", "read_material_slide_part(course,data_id,start_slide)"),
        ("课程考试及已完成试卷", "list_course_exams → read_exam_paper → 可选 read_exam_image"),
        ("章节讨论完整题干", "read_task_content(course,chapter)"),
        ("待做纯文字简答", "list_homework → read_pending_homework(course,work_id)"),
        ("作业写入", "preview_homework → 明确确认后 save_homework_draft 或 submit_homework，远程需 xuexitong:homework:write"),
        ("已批阅作业题干", "list_homework → read_homework_questions"),
        ("通知全文", "list_notices → read_notice_full_text"),
        ("临期任务", "list_near_deadline_tasks()"),
        ("资料树", "list_material_tree(course)"),
        ("本地状态", "get_mcp_health()"),
    ]
    lines = [
        f"学习通 MCP：已注册 {len(names)} 个工具（普通简答作业写入需授权）；",
        "主要使用流程：",
    ]
    for label, path in workflows:
        lines.append(f"- {label}：{path}")
    lines.extend([
        "优先完整原件：MCP resource_link + resources/read；"
        "仅在客户端无法读取完整文件时，使用 read_material_text 按页读文字"
        "或 read_material_slide_part 读取分片，不提供公网 URL 或文档转换。",
        "支持文件后缀：" + ", ".join(sorted(_MIME_TYPES)),
        "文件大小策略：文档/演示文稿最高 512 MiB，表格约 50 MiB，"
        "图片 20 MiB；这是服务端对照 ChatGPT 上传规格的配置，"
        "并不证明所有 MCP 客户端都能接收该大小。"
        "备用分片≤19 MiB；目录扫描≤4 层；课程同名需 clazzid；",
        "未实现：混合题型或附件作业写入、讨论区学生回帖、被限制的成绩接口；"
        "不提供签到、刷课、自动答题或发帖。",
    ])
    return "\n".join(lines)


@mcp.tool()
def get_mcp_health() -> str:
    """无需联网检查 MCP 内部缓存与协议版本；返回无敏感信息的只读诊断。

    适用于排查缓存是否存在、资源格式/大小上限、SQLite 表是否可读。
    只检查服务器内部就绪状态，不代表学习通在线 API 当前可用；
    不输出 Cookie、帐号密码、下载票据或服务器绝对路径。
    """
    from .toolkit import diagnostic_status
    try:
        status = diagnostic_status()
        lines = [
            "学习通 MCP 本地诊断：存储正常",
            "版本：" + status["version"],
            "协议：" + status["mcp_transport"] + " / " + status["file_transport"],
            f"文档/演示文稿：{status['file_limit_mib']} MiB；"
            "表格约 50 MiB，图片 20 MiB（MCP 客户端仍需实测），"
            f"原始文件缓存：{status['file_cache_hours']} 小时，"
            f"元数据缓存：{status['metadata_cache_hours']} 小时。",
        ]
        for name, n in status["cache_records"].items():
            lines.append(f"本地缓存 {name}：{n} 条")
        lines.append(
            "该工具不请求学习通网络；如需检查真实内容请调用相应只读业务工具。")
        return "\n".join(lines)
    except Exception as exc:
        return "学习通 MCP 本地诊断失败：" + _fmt(exc)


# ---------------------------------------------------------------- 资料

@mcp.tool()
def list_materials(course: str, folder_data_id: int = 0, folder_enc: str = "") -> str:
    """列出某门课的资料区文件。course 为课名关键词（如 "实践设计课"）。
    不传 folder 参数返回第一层；返回中每个 [文件夹] 带 dataId/enc，
    再以这两个值调用本工具即可进入该文件夹。"""
    s = _client()
    lg = s.ensure_login()
    if not lg.ok:
        return lg.msg
    try:
        found = s.find_course(course)
        if not found:
            return f"未找到包含「{course}」的课程，请用 list_courses 查看课名"
        items = s.fetch_materials(found, folder_data_id, folder_enc)
    except Exception as e:
        return f"查询资料失败: {_fmt(e)}"
    where = "第一层" if not folder_data_id else f"文件夹 {folder_data_id}"
    lines = [f"《{found['name']}》资料区（{where}）:"]
    for it in items:
        if it["type"] == "afolder":
            lines.append(f"[文件夹] {it['name']} → 再调本工具: "
                         f"folder_data_id={it['data_id']}, folder_enc={it['enc']}")
        else:
            lines.append(f"[{it['type']}] {it['name']} → "
                         f"read_material_original(course=课名, data_id={it['data_id']})")
    if not items:
        lines.append("（此层无内容）")
    return "\n".join(lines)


@mcp.tool()
def find_materials(course: str, keyword: str, max_depth: int = 2) -> str:
    """在课程资料区按关键词递归搜索文件/文件夹名（不分大小写），
    最多下钻 max_depth 层。返回相对路径与下载提示，省去一层层翻文件夹。"""
    s = _client()
    lg = s.ensure_login()
    if not lg.ok:
        return lg.msg
    try:
        found = s.find_course(course)
        if not found:
            return f"未找到包含「{course}」的课程，请用 list_courses 查看课名"
        hits = s.fetch_materials_recursive(found, keyword, max(1, max_depth))
    except Exception as e:
        return f"搜索资料失败: {_fmt(e)}"
    lines = [f"《{found['name']}》资料区搜索「{keyword}」: 命中 {len(hits)} 项"]
    for it in hits:
        if it["type"] == "afolder":
            lines.append(f"[文件夹] {it['path']} → 可用 list_materials 进入后逐个下载")
        else:
            lines.append(f"[{it['type']}] {it['path']} → "
                         f"read_material_original(course=课名, data_id={it['data_id']})")
    if not hits:
        lines.append("（无命中，可加大 max_depth 或换关键词）")
    return "\n".join(lines)


@mcp.tool()
def download_material(course: str, data_id: int, save_dir: str, filename: str = "") -> str:
    """仅下载课程“资料区”文件到 MCP 服务器磁盘，**不直接上传 ChatGPT**。

    用户明确要保存到服务器时使用；course 为课程关键词，data_id 来自
    list_materials，save_dir 为服务器绝对路径。章节视频旁的 PPT
    不在资料区，用户要直接阅读该 PPT 请调用 read_chapter_original。
    """
    s = _client()
    lg = s.ensure_login()
    if not lg.ok:
        return lg.msg
    try:
        found = s.find_course(course)
        if not found:
            return f"未找到包含「{course}」的课程"
        res = s.download_material(found, data_id, save_dir, filename)
    except Exception as e:
        return f"下载失败: {_fmt(e)}"
    return f"已保存: {res['path']} ({res['size']} 字节)"






@mcp.tool()
def read_material_text(
    course: str, data_id: int = 0, file_keyword: str = "",
    start_page: int = 1, max_pages: int = 6, max_chars: int = 18000,
    char_offset: int = 0, max_depth: int = 3,
    folder_data_id: int = 0, folder_enc: str = "",
) -> str:
    """直接读取学习通“资料区”PDF/PPTX 原件的逐页正文，供 GPT 学习或讲解。

    这是文字抽取入口：用户只需要逐页文字，或 MCP 客户端不能接受完整原件时使用。
    用户要求 PPTX/PDF 原始课件时，请先 read_material_original。
    course 可用课程名；如有同名班级，用 course="clazzid:数字"。
    data_id 来自 list_materials/list_material_tree；也可填 file_keyword 自动定位
    唯一文件。重复读取优先命中本地 72 小时原文件缓存，不联网。
    start_page 从 1 开始，max_pages 每次 1~12 页；正文较长时依照结果给出的
    start_page/char_offset 继续读取，直至最后一页。另支持 DOCX 和纯文本。
    PDF 通过已有 pdftotext 抽取文字层，PPTX 直接读取 Office XML，
    不安装 LibreOffice、不转 PDF、不修改原文件。支持服务器缓存大于 20 MiB
    的 PDF/PPTX 原件，单次仅返回指定页文字，避免文件过大导致无法复习。
    复杂公式、图片、动画可能无法完整提取；需要视觉核对时另调用
    read_material_original 获取原始文件，经 MCP resources/read 读取。
    仅只读 GET，不会修改课程学习进度或提交作业。
    """
    from .material_text import read_course_material_text

    try:
        return read_course_material_text(
            course, data_id, file_keyword, max_depth,
            folder_data_id, folder_enc, _client,
            start_page=start_page, max_pages=max_pages,
            max_chars=max_chars, char_offset=char_offset,
        )
    except Exception as exc:
        return (
            "资料区课件正文读取失败：" + _fmt(exc) +
            "。如是课程重名，请用 search_courses 获取 clazzid；"
            "如有多份候选，请用 list_material_tree 查看 data_id。"
        )




@mcp.tool(structured_output=False)
def read_material_slide_part(
    course: str, data_id: int = 0, file_keyword: str = "",
    start_slide: int = 1, max_slides: int = 12,
    max_depth: int = 3, folder_data_id: int = 0, folder_enc: str = "",
):
    """大 PPTX 分片直读：将课件拆成可独立打开、单片低于 20 MiB 的幻灯片子集。

    仅当 read_material_original 的完整 PPTX 在客户端无法接收时才使用。
    大课件原件可在 MCP 服务器缓存至 512 MiB，本工具提供备用小分片。
    start_slide 从 1 开始，max_slides 默认 12，最多 30；如文件太大自动减少
    本次实际张数。结果含 start_slide/end_slide/next_slide/total_slides，
    后续以 next_slide 继续，直到读取全套课件。分片最多 19 MiB，
    用内部资源链接经 MCP resources/read 读取，可查看原幻灯片图片/公式。
    如果客户端无法接收原件且只需要文字，可用 read_material_text。
    不使用 LibreOffice、不把 PPT 转 PDF；分片不是原始整套文件，仍保留原件。
    全程只读学习通，不提交课程作业。
    """
    from mcp.types import CallToolResult, TextContent
    from .material_chunks import read_material_slide_part as make_part
    try:
        return make_part(
            course, data_id, file_keyword, max_depth,
            folder_data_id, folder_enc, _client,
            start_slide=start_slide, max_slides=max_slides,
        )
    except Exception as exc:
        return CallToolResult(
            content=[TextContent(
                type="text",
                text="课程 PPTX 分片读取失败：" + _fmt(exc) +
                "。请核对 data_id/课名；若原课件含超大视频或单张"
                "幻灯片超限，可先用 read_material_text 按页读取正文。"
            )], isError=True,
        )


@mcp.tool(structured_output=False)
def read_material_original(
    course: str, data_id: int = 0, file_keyword: str = "",
    max_depth: int = 3, folder_data_id: int = 0, folder_enc: str = "",
    refresh: bool = False,
):
    """直接读取课程“资料区”的原始 PDF/PPTX/DOCX/CSV/代码等文件，交给 ChatGPT。

    用户说“阅读/获取/分析课程资料区的文件”时优先使用本工具。
    只需 course 和 file_keyword（文件名关键词），自动递归目录定位唯一文件；
    或直接传入 list_materials/find_materials 返回的 data_id。
    若存在多个同名文件，会返回候选和 data_id 而不是随机选择。
    优先使用经过课程归属验证的 72 小时本地缓存，未命中才联网下载；
    原始文件不转换、MCP resource_link + resources/read 实体化，不输出公网 URL。
    max_depth 最多 4 层；文档/PPTX 按 ChatGPT 官方上传规格配置 512 MiB 上限。
    无论原件是否超过 20 MiB，都优先完整读取；只有客户端无法接收时，
    才改用 read_material_text 按页或 read_material_slide_part 分片。
    refresh=True 强制重新查目录并下载原文件。
    仅 GET，无学习进度或作业写入。
    章节视频旁的 PPT 属于任务点，请改用 read_chapter_original。
    """
    from mcp.types import CallToolResult, TextContent
    from .material_native import read_material_as_resource
    try:
        return read_material_as_resource(
            course, data_id, file_keyword, max_depth,
            folder_data_id, folder_enc, _client, refresh=refresh,
        )
    except Exception as exc:
        return CallToolResult(
            content=[TextContent(
                type="text",
                text="课程资料原文件读取失败：" + _fmt(exc) +
                     "。若客户端无法接收完整文件，可改用 read_material_text "
                     "或 read_material_slide_part；若无法定位文件请用 list_material_tree。"
            )], isError=True,
        )


# ---------------------------------------------------------------- 作业 / 考试 / 章节

def _homework_result(fn, *args):
    """避免将签名、验证字段、答案或网络异常原文写入错误消息。"""
    from .homework_edit import HomeworkError
    try:
        return json.dumps(fn(_client(), *args), ensure_ascii=False)
    except HomeworkError as exc:
        return str(exc)
    except Exception:
        return "作业操作未获确认，请在学习通检查状态，勿重复写入。"


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def read_pending_homework(course: str, work_id: str) -> str:
    """查看本人新版待做的纯文字简答作业。用 list_homework 的 work_id，不是序号。
    访问作答页可能记录打开状态。不暂存、不提交。返回题目 id、已有草稿和 revision。
    """
    from .homework_edit import dispatch
    return _homework_result(dispatch, course, work_id)


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def preview_homework(course: str, work_id: str, revision: str, answers: dict[str, str],
                     action: Literal["draft", "submit"]) -> str:
    """仅预览，不向学习通写入。先 read_pending_homework，再按题目 id 提供全卷非空纯文本答案。
    draft 是暂存，submit 为正式提交。向用户展示标题和本次全部改动，核实意图后再写入。
    ticket 仅供对应操作使用，十分钟内有效。不要向用户显示票据。
    """
    from .homework_edit import dispatch
    return _homework_result(dispatch, course, work_id, (revision, answers, action))


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True,
                                      idempotentHint=False, openWorldHint=True))
def save_homework_draft(ticket: str, confirm: bool = False) -> str:
    """覆盖学习通整份作业草稿，不正式提交。需本人明确要求暂存、draft 预览票据、confirm=true。
    结果不明时先查看平台状态，不自动重试。
    """
    from .homework_edit import execute
    return _homework_result(execute, ticket, "draft", confirm)


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True,
                                      idempotentHint=False, openWorldHint=True))
def submit_homework(ticket: str, confirm: bool = False) -> str:
    """正式提交学习通作业，可能无法撤回。仅在本人确认预览内容并明确要求提交后，
    使用 submit 预览票据及 confirm=true。不得将暂存或撰写请求当作提交授权。不得自动重试。
    """
    from .homework_edit import execute
    return _homework_result(execute, ticket, "submit", confirm)


@mcp.tool()
def list_homework(course: str) -> str:
    """查询某门课的作业列表（序号/作业名/提交状态/完成进度）。
    course 为课名关键词（如 "数字电路"）。要看某份作业的截止时间和得分，
    用返回的序号调用 get_homework_detail。"""
    s = _client()
    lg = s.ensure_login()
    if not lg.ok:
        return lg.msg
    try:
        found = s.find_course(course)
        if not found:
            return f"未找到包含「{course}」的课程，请用 list_courses 查看课名"
        data = s.fetch_homework(found)
    except Exception as e:
        return f"查询作业失败: {_fmt(e)}"
    lines = [f"《{found['name']}》作业列表:"]
    if data["progress"]:
        lines.append(f"完成进度: {data['progress'][0]}/{data['progress'][1]}")
    for it in data["items"]:
        extra = f" | work_id={it['work_id']}" if it.get('work_id') else ""
        if it.get("deadline"):
            extra += f" | 截止 {it['deadline']}"
        lines.append(f"{it['index']:>2}. {it['title']} | {it['status'] or '状态未知'}{extra}")
    if not data["items"]:
        lines.append("（本课程暂无作业）")
    else:
        lines.append("提示：截止时间/得分使用 get_homework_detail(course, index)；"
                     "已批阅作业用 read_homework_questions(course, index)，待做简答题用 read_pending_homework(course, work_id)。")
    return "\n".join(lines)


def _past_deadline(value):
    """只在学习通截止时间明确早于当前北京时间时标注已截止。"""
    try:
        end = datetime.fromisoformat(str(value))
    except ValueError:
        return False
    if end.tzinfo is None:
        end = end.replace(tzinfo=_TZ_CN)
    return end <= datetime.now(_TZ_CN)


@mcp.tool()
def get_homework_detail(course: str, index: int) -> str:
    """查询单份作业的详情：题量 / 满分 / 作答起止时间（含截止时间）/ 得分。
    course 为课名关键词；index 为 list_homework 返回的作业序号（从 1 起）。"""
    s = _client()
    lg = s.ensure_login()
    if not lg.ok:
        return lg.msg
    try:
        found = s.find_course(course)
        if not found:
            return f"未找到包含「{course}」的课程，请用 list_courses 查看课名"
        items = s.fetch_homework(found)["items"]
        if 1 <= index <= len(items):
            item = items[index - 1]
            if item.get("source") == "vc1" and not item.get("reviewed"):
                return (f"《{found['name']}》作业 {index}：{item['title']}\n"
                        f"状态：{item['status']} | work_id={item['work_id']}\n"
                        f"作答时间：{item['start_time'] or '?'} 至 {item['deadline'] or '?'}\n"
                        "待做纯文字简答可用 read_pending_homework(course, work_id)。")
        d = s.fetch_homework_detail(found, index)
    except IndexError as e:
        return str(e) + "，请先调用 list_homework 查看有效序号"
    except Exception as e:
        return f"查询作业详情失败: {_fmt(e)}"
    lines = [f"《{found['name']}》作业 {index}: {d['title'] or '?'}",
             f"状态: {d['status'] or '未知'}"]
    if d["question_count"] is not None:
        lines.append(f"题量: {d['question_count']}")
    if d["full_score"] is not None:
        lines.append(f"满分: {d['full_score']}")
    if d["start_time"] or d["deadline"]:
        lines.append(f"作答时间: {d['start_time'] or '?'} 至 {d['deadline'] or '?'}"
                     + ("（已截止）" if _past_deadline(d["deadline"]) else ""))
    if d["score"] is not None:
        lines.append(f"得分: {d['score']}")
    if d.get("question_text"):
        lines.append("完整题干已可用：调用 read_homework_questions(course, index)。")
    return "\n".join(lines)



@mcp.tool()
def list_near_deadline_tasks(course: str = "", limit: int = 20,
                             refresh: bool = False) -> str:
    """查询学习通官方「学习规划」原生临期待办：近期作业、考试和课程任务。

    用户说“临期通知、即将截止、近期待办、这周要交什么”时，优先调用本工具。
    一次只读 GET 获取 allNearTasks，避免逐课扫 workEnc；无需指定课程。
    course 可过滤课程名，limit 最多 50；refresh=True 刷新 MCP 的10分钟缓存。
    注意：平台端缓存约每 4 小时生成一次，提供其生成时间，非秒级实时。
    这是查询工具，不会自行推送提醒、提交作业或开始考试。
    """
    from .near_tasks import get_native_near_tasks, format_near_tasks
    try:
        data = get_native_near_tasks(_client(), refresh=refresh)
        return format_near_tasks(data, course=course, limit=limit)
    except Exception as exc:
        return (
            "官方临期任务读取失败：" + _fmt(exc) +
            "。不要据此断言没有待办；稍后重试，或用 get_homework_deadlines 逐课检查。"
        )




@mcp.tool()
def read_homework_questions(course: str, index: int) -> str:
    """直接阅读学习通已批阅作业的完整题目、题型和平台可见的评分。

    先调用 list_homework(course) 查看序号，再调用本工具；对新版
    /work/getAllWork 列表内已完成/已批阅的作业，用官方
    selectWorkQuestionYiPiYue 的 GET 页面提取真实题干，不需旧 workEnc。
    待做简答请另用 read_pending_homework(course, work_id)。
    全程只读、不领卷、不提交、不暂存、不更改学习进度。
    """
    try:
        i = int(index)
        if i < 1:
            raise ValueError("作业序号从 1 开始")
        c = _client()
        login = c.ensure_login()
        if not login.ok:
            raise RuntimeError(login.msg)
        found = c.find_course(course)
        if not found:
            raise ValueError("未找到课程")
        d = c.fetch_homework_detail(found, i)
        body = d.get("question_text") or ""
        if not body:
            return (
                "这份作业的当前详情页未返回可识别题干。"
                "已批阅作业请检查老师是否允许查看，待做简答题请用 read_pending_homework(course, work_id)。"
            )
        head = [
            f"《{found['name']}》作业 {i}：{d['title']}",
            f"状态：{d.get('status') or '未知'} | "
            f"题数：{d.get('question_count') if d.get('question_count') is not None else '未知'} | "
            f"满分：{d.get('full_score') or '未知'} | "
            f"得分：{d.get('score') or '未显示'}",
            "学习通已批阅页面可见的原始题目及作答区文字：",
            body,
        ]
        return "\n".join(head)
    except Exception as exc:
        return "读取作业题目失败：" + _fmt(exc)


@mcp.tool()
def get_homework_deadlines(course: str = "", horizon_days: int = 90) -> str:
    """待完成作业截止看板：扫全部课程（或 course 指定一门）里尚未提交的作业，
    逐份取截止时间，按「未来（近→远）→ 已过期 → 截止未知」排序。
    已完成/已提交（待批阅）的不计入；horizon_days 只看未来 N 天内截止的。
    需要逐份请求详情页，课程多时耗时较长。"""
    s = _client()
    lg = s.ensure_login()
    if not lg.ok:
        return lg.msg
    try:
        rows = s.fetch_deadline_overview(course or None, horizon_days)
    except Exception as e:
        return f"查询截止看板失败: {_fmt(e)}"
    today = datetime.now().date()
    lines = [f"待完成作业 {len(rows)} 项"
             + (f"（课程筛选：{course}）" if course else "（全部课程）") + ":"]
    for r in rows:
        if r["deadline_dt"] is not None:
            delta = (r["deadline_dt"].date() - today).days
            when = (f"{r['deadline']}（剩 {delta} 天）" if delta >= 0
                    else f"{r['deadline']}（已过期 {-delta} 天）")
        elif r["deadline"]:
            when = f"{r['deadline']}（截止时间解析失败）"
        else:
            when = "截止未知（详情页未给出）"
        lines.append(f"{when} | {r['course']} | {r['title']} | {r['status']}")
    if not rows:
        lines.append("（没有未完成的作业）")
    return "\n".join(lines)


@mcp.tool()
def get_progress_overview() -> str:
    """全部课程的章节任务点完成进度一览，按未完成任务点数从多到少排序，
    快速发现哪门课还剩任务没完成。单门课的逐章明细用 list_chapters。
    需逐课请求章节页，课程多时耗时较长。"""
    s = _client()
    lg = s.ensure_login()
    if not lg.ok:
        return lg.msg
    try:
        rows = s.fetch_progress_overview()
    except Exception as e:
        return f"查询进度总览失败: {_fmt(e)}"
    rows.sort(key=lambda r: (r["total"] - r["done"]) if r["done"] is not None else -1,
              reverse=True)
    lines = [f"全课程任务点进度（{len(rows)} 门课，未完成多的在前）:"]
    ok_cnt = 0
    for r in rows:
        if r["done"] is None:
            lines.append(f"{r['course']} | {r['error'] or '无进度数据'}")
        else:
            done, total = r["done"], r["total"]
            pct = f"{done * 100 // total}%" if total else "-"
            mark = "✓" if done == total else " "
            lines.append(f"{mark}{r['course']} | {done}/{total}（{pct}）未完成 {total - done}")
            ok_cnt += 1
    if ok_cnt == 0:
        lines.append("（没有任何课程返回进度数据）")
    return "\n".join(lines)


@mcp.tool()
def list_exams() -> str:
    """旧版全校考试聚合：不保证包含所有课程考试。按课程请用 list_course_exams(course)。"""
    s = _client()
    lg = s.ensure_login()
    if not lg.ok:
        return lg.msg
    try:
        rows = s.fetch_exams()
    except Exception as e:
        return f"查询考试列表失败: {_fmt(e)}"
    lines = [f"共 {len(rows)} 场考试（名称 | 时间 | 时长min | 考试状态 | 作答状态 | 分数 | 方式）"]
    for tds in rows:
        lines.append(f"{tds[1]} | {tds[2]} | {tds[3]} | {tds[4]} | {tds[5]} | {tds[6]} | {tds[7]}")
    if not rows:
        lines.append("（无考试安排）")
    lines.append("此列表是旧版全校聚合，可能遗漏新课程考试；"
                 "要查看课程考试和已完成试卷，请用 list_course_exams(course)。")
    return "\n".join(lines)






@mcp.tool()
def list_course_exams(course: str, refresh: bool = False) -> str:
    """查询指定课程自己的考试，包括已完成试卷（不是全校旧考试聚合）。

    需要 course 课程名，例如“最优化理论与方法”，或 course="clazzid:数字"。
    读取课程“考试”页的已完成/待批阅/未交考试列表，返回试卷名称、时间、
    状态、得分和是否允许本人查看详情。refresh=True 刷新，默认5分钟缓存。
    只有已完成且学习通展示“查看”的试卷才能用 read_exam_paper 获取题干。
    全程只读 GET，不开始考试，不提交试卷，不触发考试阅读标记。
    """
    from .exam_review import fetch_course_exams, render_exam_list

    try:
        cli = _client()
        login = cli.ensure_login()
        if not login.ok:
            return login.msg
        found = cli.find_course(course)
        if not found:
            return "没有找到该课程，请先调用 search_courses 确定课程名或 clazzid"
        result = fetch_course_exams(cli, found, refresh=refresh)
        return render_exam_list(found["name"], result)
    except Exception as exc:
        return "课程考试列表读取失败：" + _fmt(exc)


@mcp.tool()
def read_exam_paper(
    course: str, index: int = 1, start_question: int = 1,
    max_questions: int = 50, max_chars: int = 35000,
    char_offset: int = 0, refresh: bool = False,
) -> str:
    """直接读取某门课程已经完成且本人可查看的考试试卷详情和作答。

    先调用 list_course_exams(course) 得到试卷序号，再直接调用本工具。
    从官方已完成试卷 GET 页读取题干、选项、我的答案、正确答案、评分、
    答案解析，以及每道题是否包含图片。绝不捏造未加载的图像/公式。
    默认最多50个主问题、35000字符，通常足以完整读一份试卷；长试卷
    根据返回的 start_question/char_offset 继续读取。重复调用使用10分钟缓存。
    绝不访问未交卷答题/领卷页面，不会开始、提交、暂存或自动作答考试。
    """
    from .exam_review import (
        fetch_course_exams, fetch_exam_paper, render_exam_paper,
    )

    try:
        cli = _client()
        login = cli.ensure_login()
        if not login.ok:
            return login.msg
        found = cli.find_course(course)
        if not found:
            return "没有找到该课程，请使用 search_courses 选择正确的教学班"
        exams = fetch_course_exams(cli, found, refresh=refresh)
        if not 1 <= int(index) <= len(exams):
            return f"考试序号超出范围：本课程共 {len(exams)} 项"
        item = exams[int(index) - 1]
        paper = fetch_exam_paper(cli, found, item, refresh=refresh)
        return render_exam_paper(
            paper, start_question=start_question,
            max_questions=max_questions, max_chars=max_chars,
            char_offset=char_offset,
        )
    except Exception as exc:
        return "已完成考试详情读取失败：" + _fmt(exc)




@mcp.tool(structured_output=False)
def read_exam_image(
    course: str, index: int, question_no: int, image_index: int = 1,
):
    """查看本人已完成考试指定题目的原始图片或公式图。

    先调用 read_exam_paper(course,index)，如果某题标注含图片，调用
    read_exam_image(course,index,question_no,image_index=1)。
    仅获取本人已完成试卷 HTML 中实际引用的学习通官方图片；
    单图最多 4 MiB，最多两个受信重定向，不接收任意图片 URL。
    图片作为 MCP ImageContent 直接提供给 GPT，适合公式/图表题复习。
    不能读取未交卷试题，不会提交、暂存或启动考试。
    """
    import base64
    from mcp.types import CallToolResult, ImageContent, TextContent
    from .exam_review import fetch_course_exams, fetch_exam_paper, fetch_exam_image

    try:
        cli = _client()
        auth = cli.ensure_login()
        if not auth.ok:
            raise RuntimeError(auth.msg)
        course_data = cli.find_course(course)
        if not course_data:
            raise ValueError("未找到课程，请先 search_courses")
        entries = fetch_course_exams(cli, course_data)
        if not 1 <= int(index) <= len(entries):
            raise ValueError(f"考试序号超出范围：共有 {len(entries)} 场")
        paper = fetch_exam_paper(cli, course_data, entries[int(index) - 1])
        raw, mime = fetch_exam_image(cli, paper, question_no, image_index)
        return CallToolResult(content=[
            TextContent(
                type="text",
                text=f"已完成试卷《{paper['title']}》第 {question_no} 题"
                     f"第 {image_index} 张原始图片（{len(raw)} 字节）。"
                     "请结合 read_exam_paper 提供的题干与答案理解此图。"
            ),
            ImageContent(
                type="image", mimeType=mime,
                data=base64.b64encode(raw).decode("ascii"),
            ),
        ])
    except Exception as exc:
        return CallToolResult(
            content=[TextContent(
                type="text", text="试卷图片读取失败：" + _fmt(exc),
            )],
            isError=True,
        )


@mcp.tool()
def list_chapter_tasks(
    course: str, chapter: str, kind: str = "", refresh: bool = False,
) -> str:
    """读取学习通章节中的教学任务，包括视频、讨论题、测验/作业和文档。

    例如：list_chapter_tasks(course="大学实用写作", chapter="第六章", kind="讨论")
    可读取该章各小节老师发布的真实讨论题题干和作答要求；
    chapter 可填「第六章」或「概括材料能力与技巧」等具体小节。
    kind 可填“讨论”“视频”“测验”或留空；refresh=True 跳过15分钟缓存。
    只读原始卡片 iframe data，不提交、不中断学习进度、不打开视频。
    注意：讨论正文和答题要求可读，但同学的回帖尚未支持读取；
    测验目前只输出卡片元数据，不冒充完整试卷。
    """
    from .chapter_tasks import list_course_chapter_tasks, render_task
    try:
        c = _client()
        login = c.ensure_login()
        if not login.ok:
            raise RuntimeError(login.msg)
        found = c.find_course(course)
        if not found:
            raise ValueError("未找到课程，请用 list_courses 核对课程名")
        result = list_course_chapter_tasks(c, found, chapter, refresh=refresh)
        items = result["tasks"]
        if kind:
            items = [x for x in items if kind.casefold() in x["kind"].casefold()]
        lines = [
            f"《{found['name']}》{chapter}：匹配 {len(result['chapters'])} 个小节，"
            f"找到 {len(items)} 个可见任务" +
            (f"（类型：{kind}）" if kind else "") + "。"
        ]
        for i, item in enumerate(items, 1):
            lines.append(f"\n{i}. " + render_task(item))
        if result.get("errors"):
            lines.append("部分小节读取失败（不能认定这些小节没有任务）：" +
                         "；".join(result["errors"]))
        if not items:
            lines.append("当前成功读取的卡片中没有匹配任务；不代表其他章节或独立讨论区没有。")
        lines.append(
            "要按 task_id 查看某个任务可调用 read_task_content。"
            "讨论题正文已从原始卡片读取，无需下载文件；"
            "同学回帖与试卷选项需要另行适配，不能凭空补全。"
        )
        return "\n".join(lines)
    except Exception as exc:
        return "章节任务读取失败：" + _fmt(exc)


@mcp.tool()
def read_task_content(
    course: str, chapter: str, task_id: str = "", keyword: str = "",
    kind: str = "讨论", refresh: bool = False,
) -> str:
    """直接读取章节讨论题的原始题干、要求，或其他任务的可见元数据。

    只给 course、chapter 就会自动读取该章所有讨论题，包括第六章的两道申论讨论；
    task_id 可由 list_chapter_tasks 返回，keyword 可指定题目关键词。
    默认 kind="讨论"；若想查看视频/测验卡片可改为相应类型。
    讨论帖子回复和个人提交内容尚未支持，测验选项不在当前卡片接口。
    全程只读 GET，不替用户答题、提交或访问需要写入的接口。
    """
    from .chapter_tasks import list_course_chapter_tasks, render_task
    try:
        c = _client()
        login = c.ensure_login()
        if not login.ok:
            raise RuntimeError(login.msg)
        found = c.find_course(course)
        if not found:
            raise ValueError("未找到课程")
        result = list_course_chapter_tasks(c, found, chapter, refresh=refresh)
        candidates = result["tasks"]
        if task_id:
            candidates = [x for x in candidates if x["task_id"] == task_id]
        else:
            if kind:
                candidates = [x for x in candidates if kind.casefold() in x["kind"].casefold()]
            if keyword:
                candidates = [x for x in candidates
                              if keyword.casefold() in (x["title"] + x["detail"]).casefold()]
        if not candidates:
            if result.get("errors"):
                return "部分小节读取失败，无法确认是否没有任务：" + "；".join(result["errors"])
            return "此章节未找到匹配任务。请先调用 list_chapter_tasks 查看可用任务和 task_id。"
        if len(candidates) > 12:
            return f"匹配 {len(candidates)} 个任务，请用 keyword 或 task_id 缩小范围。"
        result_text = (
            f"《{found['name']}》{chapter}：{len(candidates)} 个任务的可见内容。\n\n"
            + "\n\n".join(f"{i}. {render_task(x)}" for i, x in enumerate(candidates, 1))
        )
        if result.get("errors"):
            result_text += "\n注意：部分小节读取失败，此结果可能不完整：" + "；".join(result["errors"])
        return result_text
    except Exception as exc:
        return "任务详情读取失败：" + _fmt(exc)


@mcp.tool()
def list_chapters(course: str) -> str:
    """查询某门课的章节列表与任务点完成进度（学习进度统计）。
    course 为课名关键词。返回章节树和每个小节的任务点状态。"""
    s = _client()
    lg = s.ensure_login()
    if not lg.ok:
        return lg.msg
    try:
        found = s.find_course(course)
        if not found:
            return f"未找到包含「{course}」的课程，请用 list_courses 查看课名"
        data = s.fetch_chapters(found)
    except Exception as e:
        return f"查询章节失败: {_fmt(e)}"
    lines = [f"《{found['name']}》章节与任务点进度:"]
    if data["progress"]:
        done, total = data["progress"]
        pct = f"（{done * 100 // total}%）" if total else ""
        lines.append(f"总进度: 已完成任务点 {done}/{total}{pct}")
    if data["nodes"]:
        lines.extend(text for _, text in data["nodes"])
    else:
        lines.append("（本课程无章节内容）")
    return "\n".join(lines)


# ---------------------------------------------------------------- 通知 / 云盘

@mcp.tool()
def list_notices(unread_only: bool = False, limit: int = 20, keyword: str = "") -> str:
    """查询通知中心（收件箱）：作业/考试/教师/学校通知。
    keyword 在客户端按标题+正文过滤（搜索范围=最近约 100 条，服务端
    不支持关键词参数）；unread_only=True 只看未读；limit 控制返回条数
    （每条含标题/发送人/时间/正文摘要，摘要 160 字）。
    用户要阅读完整通知请调用 read_notice_full_text(keyword, index)。"""
    s = _client()
    lg = s.ensure_login()
    if not lg.ok:
        return lg.msg
    try:
        items = s.fetch_notices(limit=limit, unread_only=unread_only, keyword=keyword)
    except Exception as e:
        return f"查询通知失败: {_fmt(e)}"
    lines = [f"通知中心（共取到 {len(items)} 条"
             + (", 仅未读" if unread_only else "")
             + (f", 关键词「{keyword}」" if keyword else "") + "）:"]
    for it in items:
        read_mark = "[未读] " if str(it.get("isread", "1")) == "0" else ""
        title = (it.get("title") or "").strip()
        content = strip_tags(it.get("content") or "")[:160]
        imgs = len(it.get("imgs") or [])
        lines.append(f"- {read_mark}{title} | {it.get('createrName')} | {it.get('completeTime')}"
                     + (f"（附图 {imgs} 张）" if imgs else "")
                     + (f"\n  摘要: {content}" if content else ""))
    if not items:
        lines.append("（无通知）")
    return "\n".join(lines)




@mcp.tool()
def read_notice_full_text(keyword: str = "", index: int = 1,
                          max_chars: int = 16000) -> str:
    """直接读取通知中心的完整正文，不再仅返回 160 字摘要。

    用户要求“阅读某条老师通知全文”“把关于期末考试的通知完整讲解”
    应调用本工具；keyword 按标题或正文筛选（为空取最新通知），
    index 是匹配结果中的序号，从 1 开始。输出原文段落和发送时间。
    使用原生通知列表里已携带的完整 content，不打开已读操作、不发通知、
    不进行其他写入，最多 30000 字。多条同名通知先用 list_notices 确认。
    """
    from .notice_content import format_notice_full
    try:
        i = int(index)
        if not 1 <= i <= 100:
            raise ValueError("index 必须在 1～100 之间")
        s = _client()
        login = s.ensure_login()
        if not login.ok:
            raise RuntimeError(login.msg)
        items = s.fetch_notices(limit=max(30, i), keyword=keyword)
        if i > len(items):
            raise ValueError(
                f"仅找到 {len(items)} 条匹配通知，请缩小关键词或使用 list_notices 查看")
        return format_notice_full(items[i - 1], i, max_chars=max_chars)
    except Exception as exc:
        return "通知全文读取失败：" + _fmt(exc)


@mcp.tool()
def list_pan_files(folder_id: str = "") -> str:
    """列出个人云盘文件及文件 ID。不传 folder_id 为根目录；文件夹条目带 ID，
    以该 ID 作为 folder_id 下钻。读取原件请用 read_pan_file。"""
    s = _client()
    lg = s.ensure_login()
    if not lg.ok:
        return lg.msg
    try:
        data = s.fetch_pan_files(folder_id)
    except Exception as e:
        return f"查询云盘失败: {_fmt(e)}"
    lines = [f"个人云盘（{data['where']}，共 {data['total']} 项）:"]
    for it in data["items"]:
        if it["kind"] == "file":
            lines.append(f"[文件] {it['name']} | {it['size']} | file_id={it['id']}")
        else:
            lines.append(f"[文件夹] {it['name']} → 再调本工具: folder_id={it['id']}")
    if not data["items"]:
        lines.append("（此层无内容）")
    return "\n".join(lines)







@mcp.tool(structured_output=False, annotations=ToolAnnotations(readOnlyHint=True))
def read_pan_file(
    file_name: str = "", file_id: str = "", folder_id: str = "",
):
    """从学习通个人云盘下载完整原件并直接交给 GPT（非仅保存到服务器）。

    例如 read_pan_file(file_name="第二章细胞.pptx")；
    也可通过 list_pan_files 取得 file_id，并调用 read_pan_file(file_id=...)。
    根目录不填 folder_id；子文件夹先用 list_pan_files(folder_id) 查看，
    读取时再传 folder_id 和文件名/ID。只允许读取当前账号云盘目录树中
    已确认的文件，不能给任意 objectId 或自定义 URL。
    完整 PPTX、PDF、DOCX 等通过 MCP resource_link + resources/read 交付，
    默认不拆分、不转 PDF；文档/演示文稿最大 512 MiB（客户端兼容性另论）。
    72 小时缓存，短期资源票据。流式下载且连接关闭、原件校验、课程无写入。
    """
    from mcp.types import CallToolResult, TextContent
    from .pan_native import read_pan_file_as_resource

    try:
        cli = _client()
        auth = cli.ensure_login()
        if not auth.ok:
            raise RuntimeError(auth.msg)
        return read_pan_file_as_resource(
            cli, file_name=file_name, file_id=file_id, folder_id=folder_id,
        )
    except Exception as exc:
        return CallToolResult(
            content=[TextContent(
                type="text",
                text="云盘原始文件读取失败：" + _fmt(exc) +
                "。请先通过 list_pan_files 查询准确文件名、文件 ID 和文件夹 ID。"
            )],
            isError=True,
        )


@mcp.tool()
def list_classroom_activities(
    course: str, kind: str = "", keyword: str = "",
    limit: int = 30, refresh: bool = False,
) -> str:
    """查看课程的课堂答题/问卷/随堂练习/主题讨论等活动标题和时间，纯只读。

    例如 list_classroom_activities(course="大学实用写作",kind="答题")
    可直接查看本学期老师课堂提问的标题、活动ID、日期及结束状态。
    kind 可填「答题」「问卷」「讨论」「通知」或留空显示所有活动；
    keyword 按标题检索，refresh=True 跳过 10 分钟本地缓存。
    注意：活动列表仅有活动标题，不包含完整题干、选项、个人作答或正确答案。
    课程独立讨论区不属于此课堂活动列表；工具绝不自动答题/签到/发帖。
    """
    from .classroom_activities import (
        fetch_classroom_activities, select_classroom_activities, activity_type_counts,
    )

    try:
        client = _client()
        login = client.ensure_login()
        if not login.ok:
            raise RuntimeError(login.msg)
        found = client.find_course(course)
        if not found:
            raise ValueError("没有找到匹配课程，请使用 list_courses 核对课程名称")
        activities = fetch_classroom_activities(client, found, refresh=refresh)
        selected = select_classroom_activities(activities, kind, keyword, limit)
        counts = activity_type_counts(activities)
        overview = "、".join(
            f"{category} {count} 条" for category, count in sorted(counts.items())
        )
        lines = [
            f"《{found['name']}》课堂活动：共 {len(activities)} 条"
            f"（{overview or '无记录'}）；筛选显示 {len(selected)} 条。"
        ]
        for i, item in enumerate(selected, 1):
            lines.append(
                f"{i}. [{item['type']}] {item['title']} | "
                f"{item['start'] or '时间未知'} | {item['state']} | "
                f"active_id={item['id']}"
            )
        if not selected:
            lines.append(
                "此筛选下没有课堂活动；这不等于课程独立讨论区没有帖子。"
            )
        lines.append(
            "说明：这里提供已授权课堂活动的标题、类型、时间和活动ID，"
            "不是完整题干、选项或答案。"
            "课程讨论区及问卷详情需独立接口读取；不进行作答或提交。"
        )
        return "\n".join(lines)
    except Exception as exc:
        return "查询课堂活动失败：" + _fmt(exc)



@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_classroom_files(
    course: str, date: str = "", keyword: str = "",
    activity_id: str = "", refresh: bool = False,
) -> str:
    """列出本课程课堂活动中发布的 PPTX/PDF/DOCX 等可下载附件（不是资料区）。

    例如 list_classroom_files(course="智能传感与检测技术",date="2026-12-20",
    keyword="总复习")。使用课程活动列表和官方活动详情校验文件归属，
    返回文件名、活动 ID/标题/时间；不给外链。不自动读取全部课程。
    最多检查30条匹配活动；平台限制活动接口/IP时明确报错，不绕过封禁。
    要把原文件交给 GPT，调用 read_classroom_file(course,date,file_keyword)。
    """
    from .classroom_files import list_classroom_files as find_files
    try:
        cli = _client()
        auth = cli.ensure_login()
        if not auth.ok:
            raise RuntimeError(auth.msg)
        found = cli.find_course(course)
        if not found:
            raise ValueError("未找到课程，请用 search_courses 确认教学班")
        rows = find_files(
            cli, found, date=date, keyword=keyword, activity_id=activity_id,
            refresh=refresh,
        )
        lines = [f"《{found['name']}》课堂活动文件：匹配 {len(rows)} 个。"]
        for i, item in enumerate(rows, 1):
            lines.append(
                f"{i}. 《{item['name']}》 | 活动：{item['activity_title']} | "
                f"时间：{item['activity_time'] or '未知'} | "
                f"activity_id={item['activity_id']}"
            )
        if not rows:
            lines.append("已访问的活动中没有发现可下载文件；"
                         "不代表平台没有更多附件或资料区文件。")
        lines.append(
            "直接交付原始文件：read_classroom_file(course=课名,"
            "date=YYYY-MM-DD,file_keyword=完整文件名)。"
        )
        return "\n".join(lines)
    except Exception as exc:
        return "查询课堂活动附件失败：" + _fmt(exc)


@mcp.tool(structured_output=False, annotations=ToolAnnotations(readOnlyHint=True))
def read_classroom_file(
    course: str, date: str = "", file_keyword: str = "",
    activity_id: str = "", refresh: bool = False,
):
    """把课程课堂活动中的原始附件直接传给 GPT（例如12月20日总复习PPT）。

    与资料区 read_material_original、章节 read_chapter_original 不同，
    这是第三种来源：课堂活动/课程通知所附文件。
    例如 read_classroom_file(course="智能传感与检测技术",
    date="2026-12-20",file_keyword="总复习-要点.pptx")。
    从本人可见活动确定文件归属，只通过超星可信 CDN 流式下载并校验原件，
    使用 MCP resource_link + resources/read 交付完整文件，缓存72小时，
    默认不拆分、不转 PDF。支持类型按原生文件限制（文档最高512 MiB）。
    如果课堂活动 API 被 IP 风控限制，不尝试切换出口、规避封禁或自动重试。
    全程不签到、不答题、不提交、不标记已读。
    """
    from mcp.types import CallToolResult, TextContent
    from .classroom_files import read_classroom_file_as_resource
    try:
        cli = _client()
        auth = cli.ensure_login()
        if not auth.ok:
            raise RuntimeError(auth.msg)
        found = cli.find_course(course)
        if not found:
            raise ValueError("未找到课程，请先 search_courses")
        return read_classroom_file_as_resource(
            cli, found, date=date, file_keyword=file_keyword,
            activity_id=activity_id, refresh=refresh,
        )
    except Exception as exc:
        return CallToolResult(
            content=[TextContent(
                type="text",
                text="课堂活动原始文件获取失败：" + _fmt(exc) +
                "。课堂活动附件与资料区是不同来源；如果活动接口受到 IP 风控，"
                "应使用学习通官方客户端核实，不能假设文件不存在。"
            )],
            isError=True,
        )


# ---------------------------------------------------------------- 章节任务点内嵌文件（区别于课程“资料区”）

@mcp.tool()
def list_chapter_resources(
    course: str, chapter: str = "", offset: int = 0,
    limit: int = 5, file_keyword: str = "", refresh: bool = False,
) -> str:
    """查询课程章节里的原始 PPT/PDF/视频，优先读取已验证的本地列表索引。

    course 为课程名关键词；chapter 可填标题或 ID，空值按目录分页。
    offset 从 0 开始，limit 最多 8 章；file_keyword 筛选文件名。
    列表元数据缓存 6 小时，文件缓存 72 小时；refresh=True 强制刷新列表。
    对未缓存章节才请求学习通；返回 objectid 供 read_chapter_original 使用。
    """
    from .chapter_listing import list_resource_batch

    try:
        result = list_resource_batch(
            course, chapter, offset, limit, file_keyword, refresh, _client)
        found, chapters, chosen, items = (
            result["found"], result["chapters"],
            result["selected"], result["items"],
        )
        if not chapters:
            return f"《{found['name']}》没有匹配「{chapter}」的章节"
        lines = [
            f"《{found['name']}》章节嵌入课件：课程总章数 {result['total_chapters']}，"
            f"匹配章节 {len(chapters)}，"
            f"本次选择 {len(chosen)} 章（offset={result['offset']}, "
            f"limit={result['limit']}），"
            f"命中 {sum(1 for item in items if not item.get('error'))} 个文件；"
            f"来源：{result['source']}"
        ]
        if result.get("warning"):
            lines.append("[部分结果] " + result["warning"])
        for item in items:
            if item.get("error"):
                lines.append(f"[失败] {item['chapter']} | {item['error']}")
                continue
            lines.append(
                f"[{item['type']}] {item['chapter']} | {item['filename']} | "
                f"objectid={item['objectid']} | "
                f"可下载={'是' if item['downloadable'] else '否'} | "
                f"PDF预览={'有' if item['preview_pdf'] else '无'}"
            )
        if not items:
            lines.append("（这批章节没有找到匹配的嵌入附件）")
        if result["offset"] + result["limit"] < len(chapters):
            lines.append(
                f"后续章节：再次调用本工具，offset={result['offset'] + result['limit']}")
        lines.append(
            "如需让 GPT 直接读取上述课件：调用 read_chapter_original("
            "course=课程名, chapter=章节名) 即可自动选取唯一 PPTX；"
            "也可传 objectid=上述ID 指定文件。"
            " 文件会以 MCP 原生附件交给 GPT，不会返回公网下载链接。"
            " 如需更新列表，设置 refresh=True。"
        )
        return "\n".join(lines)
    except Exception as exc:
        return "扫描章节嵌入课件失败：" + _fmt(exc)


@mcp.tool(structured_output=False)
def read_chapter_original(
    course: str, chapter: str, objectid: str = "", file_keyword: str = "",
):
    """将学习通章节内嵌的原始课件直接交给 ChatGPT 阅读、总结或作为文件附件。

    **首选直接调用本工具**：只需 course（课名）和 chapter（章节名/ID）。
    objectid 留空时自动从已缓存的章节附件列表查找唯一 PPTX，找不到再联网；
    有多个同类课件时返回候选文件名，请使用 file_keyword 消歧，不要猜测。
    已知 objectid 也可直接传入，跳过附件列表查询。
    不会返回公网下载链接或服务器路径；结果是 MCP resource_link，
    ChatGPT 客户端可经 MCP resources/read 读取原始 PPTX/PDF/DOCX 等文件。
    工具返回后请直接阅读文件并回答用户，不要只给用户文件 URI。
    72 小时缓存优先；PPTX/PDF 原文件按 ChatGPT 文档规格最多 512 MiB，
    实际 MCP 客户端接收能力需验证；无格式转换，不支持独立视频。
    """
    from mcp.types import CallToolResult, TextContent
    from . import chapter_resources as api
    from .native_files import build_native_file_result, _MAX_NATIVE_BYTES
    from .resource_cache import get_cached_attachment

    try:
        oid = str(objectid).strip().lower()
        if not oid:
            from .chapter_listing import resolve_original_attachment
            picked = resolve_original_attachment(
                course, chapter, file_keyword, _client)
            oid = picked["objectid"]
            chapter = picked["chapter"]

        # 无网络快路径：已有可信索引时无需先登录学习通。
        cached = get_cached_attachment(course, chapter, oid,
                                       allow_preview=False)
        if cached:
            return build_native_file_result(
                cached["path"], cached["filename"], oid)

        cli = _client()
        lg = cli.ensure_login()
        if not lg.ok:
            raise RuntimeError(lg.msg)
        found = cli.find_course(course)
        if not found:
            raise ValueError("没有找到所选课程")
        outcome = api.download_chapter_resource(
            cli, found, chapter, oid,
            allow_preview=False, max_file_bytes=_MAX_NATIVE_BYTES)
        if outcome.get("is_preview", outcome["format"] == "pdf"):
            raise RuntimeError("原始文件不可用，拒绝以 PDF 预览冒充原始 PPTX")
        return build_native_file_result(
            outcome["path"], outcome["filename"], oid,
        )
    except Exception as exc:
        return CallToolResult(
            content=[TextContent(
                type="text",
                text="无法自动读取原始课件：" + _fmt(exc) +
                     "。如果有多个候选，请使用 file_keyword 或指定 objectid。",
            )],
            isError=True,
        )


@mcp.tool()
def download_chapter_resource(
    course: str, chapter: str, objectid: str, prefer_pdf: bool = False,
) -> str:
    """只把章节任务点附件保存到 MCP 服务器磁盘，不提供 ChatGPT 文件附件。

    **用户要阅读、讲解、上传给 GPT 或下载到聊天时不要调用本工具**，
    请选择 read_chapter_original(course, chapter)，不需要 objectid。
    本工具仅用于用户明确要求“下载保存到服务器”。
    chapter 为章节标题或 ID，objectid 来自 list_chapter_resources；
    prefer_pdf=True 可保存 PDF 预览，但不是原 PPTX。
    """
    from . import chapter_resources as api
    from .resource_cache import get_cached_attachment
    try:
        outcome = get_cached_attachment(course, chapter, objectid, prefer_pdf)
        if outcome is None:
            cli = _client()
            lg = cli.ensure_login()
            if not lg.ok:
                return lg.msg
            found = cli.find_course(course)
            if not found:
                return f"未找到课程「{course}」"
            outcome = api.download_chapter_resource(
                cli, found, chapter, objectid, prefer_pdf)
        where = "已存在" if outcome["existing"] else "已下载"
        return (f"{where}：{outcome['path']}\n"
                f"文件大小：{outcome['size']} 字节；来源：{outcome['format']}\n"
                "该文件位于 MCP 服务器，请通过服务器文件管理获取。")
    except Exception as exc:
        return "下载章节嵌入课件失败：" + _fmt(exc)


def main() -> None:
    """stdio 入口（python -m xuexitong_mcp / xuexitong-mcp 命令）。"""
    mcp.run()


if __name__ == "__main__":
    main()

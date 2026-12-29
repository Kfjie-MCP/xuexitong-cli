"""学生端新版普通作业。仅处理纯文字简答，写入必须先预览。"""

import hashlib
import json
import re
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from html import escape
from urllib.parse import parse_qsl, urlsplit

from lxml import html
import requests

from .homework_v2 import _WORK_ROOT, fetch_work_page, parse_new_homework_list
from .client import _TZ_CN, strip_tags

BASE = _WORK_ROOT + "/work/"
_LOCK = threading.Lock()
_TICKETS = {}
_TTL = 600


class HomeworkError(Exception):
    """可直接展示给学生的错误。"""


def require(ok, message):
    if not ok:
        raise HomeworkError(message)


@dataclass
class Paper:
    view: dict
    fields: dict
    action: dict
    referer: str


def _get(client, path, params, ref):
    """仅使用站内固定路径，不跟随登录或外部跳转。"""
    r = client.get(BASE + path, params=params, headers={"Referer": ref},
                   allow_redirects=False, timeout=(8, 20))
    require(r.status_code == 200, "学习通未返回作业页面，请检查登录状态。")
    return r


def _parse(page, item, course, ref):
    doc = html.fromstring(page)
    forms = doc.xpath('//form[@id="form1"]')
    require(len(forms) == 1 and forms[0].get("method", "").lower() == "post",
            "未找到普通作业表单，请在学习通查看。")
    form = forms[0]
    nodes = form.xpath('.//input[@name and not(@disabled)]')
    fields = {n.get("name"): n.get("value", "") for n in nodes}
    require(len(fields) == len(nodes) and all(n.get("type") == "hidden" for n in nodes)
            and not form.xpath('.//select|.//input[@type="file"]'), "仅支持纯文字简答题。")
    identity = dict(courseId=str(course["courseid"]), classId=str(course["clazzid"]),
                    cpi=str(course["cpi"]), workRelationId=item["work_id"],
                    workAnswerId=item["answer_id"])
    require(all(fields.get(k) == v for k, v in identity.items()), "作业与课程或答卷不一致。")
    require(all(k in fields for k in ("pyFlag", "answerwqbid", "enc_work", "totalQuestionNum"))
            and form.xpath('.//*[@id="workId"]/@value') == [item["work_id"]],
            "作业字段已变化，停止操作。")
    action = urlsplit(form.get("action", ""))
    pairs = parse_qsl(action.query, keep_blank_values=True)
    query = dict(pairs)
    require(not (action.scheme or action.netloc or action.fragment)
            and action.path == "addStudentWorkNewWeb" and len(query) == len(pairs)
            and set(query) <= {"_classId","courseid","token","totalQuestionNum","wMicroNodeId","version"}
            and query.get("_classId") == identity["classId"]
            and query.get("courseid") == identity["courseId"] and query.get("token"),
            "提交页面版本或课程标识不匹配。")
    blocks = form.xpath('.//div[contains(concat(" ", normalize-space(@class)," "), " singleQuesId ")]')
    questions = []
    for b in blocks:
        nodes = b.xpath('.//textarea[@name and not(@disabled)]')
        titles = b.xpath('.//*[contains(concat(" ",normalize-space(@class)," "), " Zy_TItle ")]')
        require(len(nodes) == len(titles) == 1, "仅支持完整的纯文字简答作业。")
        name = nodes[0].get("name")
        require(re.fullmatch(r"answer[0-9]+", name) and fields.get("answertype"+name[6:]) == "4",
                "存在非简答题，请在学习通完成。")
        title = " ".join(titles[0].text_content().split())
        old = nodes[0].text or ""
        require(title and not titles[0].xpath(".//img|.//audio|.//video|.//iframe")
                and not re.search(r"<(?!/?(?:p|br|span|div)(?:\s|/?>))[a-z]", old, re.I),
                "题目或草稿含附件、图片或复杂格式，请使用学习通。")
        fields[name] = old
        questions.append(dict(id=name[6:], question=title, draft=strip_tags(old)))
    ids = [q["id"] for q in questions]
    require(ids and len(set(ids)) == len(ids) == len(form.xpath(".//textarea"))
            == sum(k.startswith("answertype") for k in fields)
            and re.search(r'var\s+a\s*=\s*["\x27]' + ",".join(ids) + r',["\x27]', page),
            "题目数量或顺序不匹配，停止操作。")
    view = dict(course=course["name"], clazzid=identity["classId"], work_id=item["work_id"],
                title=item["title"], deadline=item["deadline"], questions=questions)
    revision = [identity, view, [fields["answer"+i] for i in ids]]
    view["revision"] = hashlib.sha256(json.dumps(revision, sort_keys=True).encode()).hexdigest()
    return Paper(view, fields, query, ref)


def load(client, course, work_id):
    """按固定作业 ID 查找本人待做项，拒绝重做、打回、过期及受限任务。"""
    require(re.fullmatch(r"[0-9]+", work_id), "请传 list_homework 列出的 work_id。")
    page, ref = fetch_work_page(client, course)
    rows = [a for a in parse_new_homework_list(page)["items"] if a["work_id"] == work_id]
    require(len(rows) == 1 and rows[0]["status"] in {"待做","待提交","未提交"}
            and not rows[0]["reviewed"], "没有匹配的待做作业，可能已经提交。")
    item = rows[0]
    doc = html.fromstring(page)
    links = doc.xpath('//a[@class="inspectTask" and @data=$wid]', wid=work_id)
    require(len(links) == 1 and links[0].get("data3") == "0"
            and links[0].get("data2") == item["answer_id"], "不支持重做、改交或特殊任务。")
    now = datetime.now(_TZ_CN)
    try:
        end = datetime.fromisoformat(item["deadline"]).replace(tzinfo=_TZ_CN)
        start = datetime.fromisoformat(item["start_time"]).replace(tzinfo=_TZ_CN) if item["start_time"] else None
    except ValueError:
        raise HomeworkError("无法核实作答时间，请在学习通查看。") from None
    require((start is None or start <= now) and now < end, "当前不在作答时间内。")
    script = "\n".join(t for t in doc.xpath("//script/text()") if "inspectTask" in t)
    match = re.search(r'&isdisplaytable=2&mooc=1&enc=[^"\s]+&standardEnc=', script)
    require(match, "学习通作业入口已变化。")
    tail = dict(parse_qsl(match[0]))
    base = dict(courseId=str(course["courseid"]), classId=str(course["clazzid"]), cpi=str(course["cpi"]))
    require(tail.get("cpi") == base["cpi"] and tail.get("enc") and tail.get("openc")
            and tail.get("workSystem") == "0", "作业入口信息不完整或不匹配。")
    check = _get(client, "isExpire", dict(base, workRelationId=work_id), ref).json()
    require(str(check.get("status")) == "0" and "standardEnc" in check,
            "学习通暂不允许打开此作业，请查看课程要求。")
    params = dict(base, workId=work_id, workAnswerId=item["answer_id"], isdisplaytable="2",
                  mooc="1", enc=tail["enc"], openc=tail["openc"], workSystem="0",
                  standardEnc=check["standardEnc"])
    response = _get(client, "doHomeWorkNew", params, ref)
    return _parse(response.text, item, course, response.url)


def preview(paper, revision, answers, action):
    """保存十分钟的内存预览，按题号绑定本次完整答案。"""
    v = paper.view
    require(action in {"draft", "submit"} and v["revision"] == revision,
            "预览失效或内容已变，请重新读取作业。")
    ids = {q["id"] for q in v["questions"]}
    require(set(answers) == ids and all(isinstance(x, str) and x.strip()
            and len(x) <= 10000 and "\x00" not in x for x in answers.values()),
            "请按题目 id 提供每道题的非空纯文本答案。")
    token = secrets.token_urlsafe(24)
    now = time.monotonic()
    with _LOCK:
        for key, data in list(_TICKETS.items()):
            if data[0] <= now:
                del _TICKETS[key]
        require(len(_TICKETS) < 64, "预览过多，请稍后再试。")
        _TICKETS[token] = (now + _TTL, v["clazzid"], v["work_id"], revision, dict(answers), action)
    return {**v, "questions": [dict(q, new_answer=answers[q["id"]]) for q in v["questions"]],
            "action": action, "ticket": token, "expires_in_seconds": _TTL,
            "message": "仅预览，未写入学习通。请核对标题、各题原答案和新答案。"}


def _send(client, paper, answers, action):
    """独立、无跳转、无重试的单次表单请求。正式提交先检查平台验证状态。"""
    fields = paper.fields.copy()
    ids = [q["id"] for q in paper.view["questions"]]
    fields["answerwqbid"] = ",".join(ids) + ","
    for i in ids:
        fields["answer"+i] = "<p>" + escape(answers[i]).replace("\r\n", "\n").replace("\n","<br/>") + "</p>"
    if action == "draft":
        target = "addStudentWorkNew"
        fields["pyFlag"] = "1"
        query = dict(_classId=fields["classId"], courseid=fields["courseId"], pyFlag="1",
                     token=fields["enc_work"], totalQuestionNum=fields["totalQuestionNum"], cpi=fields["cpi"])
    else:
        params = {k: fields[k] for k in ("classId", "courseId", "cpi")}
        check = _get(client, "validate", params, paper.referer).json()
        require(str(check.get("status")) == "3", "学习通要求人工验证或登录，请在客户端继续。未提交。")
        target = "addStudentWorkNewWeb"
        fields["pyFlag"] = ""
        query = paper.action.copy()
    query.update(ua="pc", formType="post", saveStatus="1", version=str(int(query.get("version", 0))+1))
    unknown = "写入结果未知，请在学习通核实，勿直接重试。"
    try:
        with requests.Session() as session:
            session.cookies.update(client.session.cookies)
            response = session.post(BASE+target, params=query, data=fields, allow_redirects=False,
                                    headers={"Referer": paper.referer, "Origin": "https://mooc1.chaoxing.com",
                                             "User-Agent": client.session.headers["User-Agent"],
                                             "X-Requested-With": "XMLHttpRequest"}, timeout=(8, 25))
            require(response.status_code == 200, unknown)
            result = response.json()
            require(isinstance(result, dict) and "status" in result, unknown)
    except (requests.RequestException, ValueError):
        raise HomeworkError(unknown) from None
    require(result["status"] in (True, 1, "1", "true"), "平台未确认写入成功，请在学习通核实。")
    receipt = "暂存成功，尚未提交" if action == "draft" else "平台已接受提交"
    if action == "submit" and str(result.get("stuStatus")) == "5":
        receipt += "，平台提示需要重做，请到学习通查看"
    return dict(title=paper.view["title"], work_id=paper.view["work_id"], result=receipt)


def _course(client, course):
    require(client.ensure_login().ok, "学习通登录失效。")
    found = client.find_course(course)
    require(found, "未找到课程，请使用 clazzid:数字。")
    return found


def execute(client, ticket, action, confirm):
    """预览一次有效。发送前重新拉取并比对作业，避免覆盖新的草稿。"""
    require(confirm is True and action in {"draft", "submit"}, "未确认，未写入。")
    with _LOCK:
        entry = _TICKETS.get(ticket)
        require(entry and entry[-1] == action and entry[0] > time.monotonic(), "操作不符、预览已过期或已使用。")
        expires, clazzid, wid, revision, answers, _ = entry
        for key, data in list(_TICKETS.items()):
            if data[1:3] == (clazzid, wid):
                del _TICKETS[key]
        course = _course(client, "clazzid:"+clazzid)
        paper = load(client, course, wid)
        require(revision == paper.view["revision"] and expires > time.monotonic(),
                "题目、截止时间或已有草稿发生变化，或预览已过期。未写入。")
        try:
            return _send(client, paper, answers, action)
        finally:
            client._hw_cache.pop((course["courseid"],course["clazzid"]), None)


def dispatch(client, course, work_id, change=None):
    paper = load(client, _course(client, course), work_id)
    return paper.view if change is None else preview(paper, *change)

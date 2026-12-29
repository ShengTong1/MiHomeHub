# SPDX-License-Identifier: GPL-3.0-or-later
"""本地墙钟定时。先原子保存下一次日期，再提交本次动作，错过不补发。"""

from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta
import json
import re
from uuid import uuid4

from . import _json_store

DAILY = tuple(range(7))
WEEKDAYS = DAILY[:5]


def next_day(start: date, days: tuple[int, ...]) -> date:
    """星期一为 0，空元组表示只执行一次。"""
    if not days:
        return start
    return start + timedelta(days=min((day - start.weekday()) % 7 for day in days))


@dataclass(frozen=True)
class Rule:
    id: str
    did: str
    time: str
    action: str
    days: tuple[int, ...]
    next_date: str
    enabled: bool = True
    last_fired: str = ""
    status: str = ""

    @classmethod
    def create(cls, did, time, action, days=DAILY, *, now=None, previous=None):
        moment = now or datetime.now()
        start = moment.date() + timedelta(days=int(time <= moment.strftime("%H:%M")))
        return cls(previous.id if previous else uuid4().hex, did, time, action,
                   tuple(days), next_day(start, days).isoformat(),
                   previous.enabled if previous else True)

    def toggle(self, now=None):
        if self.enabled:
            return replace(self, enabled=False)
        return Rule.create(self.did, self.time, self.action, self.days, now=now,
                           previous=replace(self, enabled=True))


def _parse(raw, today, legacy):
    if not isinstance(raw, dict):
        raise ValueError
    did, action = raw["did"], raw["action"]
    rid = raw.get("id") or uuid4().hex
    enabled = raw.get("enabled", True)
    if (not isinstance(did, str) or not did.strip() or not isinstance(rid, str)
            or action not in ("on", "off") or type(enabled) is not bool):
        raise ValueError
    at = raw["time"].strip()
    if not re.fullmatch(r"\d{1,2}:\d{1,2}", at):
        raise ValueError
    at = datetime.strptime(at, "%H:%M").strftime("%H:%M")
    last = raw.get("last_fired", "")
    if legacy:
        start = today + timedelta(days=int(last == today.isoformat()))
        return Rule(rid, did, at, action, DAILY, start.isoformat(), enabled, last)
    days = raw["days"]
    if not isinstance(days, list) or any(type(d) is not int or d not in DAILY for d in days):
        raise ValueError
    due = date.fromisoformat(raw["next_date"])
    if days and due.weekday() not in days:
        raise ValueError
    return Rule(rid, did, at, action, tuple(sorted(set(days))), due.isoformat(),
                enabled, last, str(raw.get("status", "")))


class Scheduler:
    def __init__(self, path=None, today=None):
        self.path = path or _json_store.data_file("schedules.json")
        self.rules = {}
        self.error = ""
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if data["version"] not in (1, 2) or not isinstance(data["rules"], list):
                raise ValueError
            for raw in data["rules"]:
                rule = _parse(raw, today or date.today(), data["version"] == 1)
                if rule.id in self.rules:
                    raise ValueError("定时任务标识重复")
                self.rules[rule.id] = rule
        except (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError):
            self.rules.clear()
            self.error = "无法读取 schedules.json，请检查文件格式和权限。"

    def _save(self, rules):
        if self.error:
            raise OSError(self.error)
        payload = {"version": 2, "rules": [asdict(r) for r in rules.values()]}
        _json_store.write_json(self.path, payload, strict=True)
        self.rules = rules

    def put(self, rule):
        self._save({**self.rules, rule.id: rule})

    def remove(self, rid):
        self._save({k: v for k, v in self.rules.items() if k != rid})

    def tick(self, now=None):
        moment = now or datetime.now()
        today, hhmm = moment.date(), moment.strftime("%H:%M")
        due, missed = [], []
        updated = self.rules.copy()
        for rule in self.rules.values():
            if not rule.enabled:
                continue
            day = date.fromisoformat(rule.next_date)
            if day > today or (day == today and rule.time > hhmm):
                continue
            # 跨多天只报告一次，今天尚未到点的任务仍然保留。
            overdue = day < today
            if overdue:
                missed.append(rule)
                if rule.days:
                    day = next_day(today, rule.days)
            fire = day == today and rule.time == hhmm
            if not fire and not overdue:
                missed.append(rule)
            if rule.days and (day, rule.time) <= (today, hhmm):
                day = next_day(today + timedelta(days=1), rule.days)
            consumed = replace(rule, enabled=bool(rule.days), next_date=day.isoformat(),
                               status="已调度" if fire else "已错过")
            updated[rule.id] = consumed
            if fire:
                due.append(consumed)
        if due or missed:
            self._save(updated)
        return due, missed

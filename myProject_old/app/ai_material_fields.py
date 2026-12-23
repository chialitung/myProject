"""Resolve optional material fields only from the original, local evidence."""
import re
from datetime import date, timedelta


def _number(text):
    if text.isdigit():
        return int(text)
    digits = "零一二三四五六七八九"
    if "十" not in text:
        return digits.index(text)
    left, right = text.split("十")
    return (digits.index(left) if left else 1) * 10 + (digits.index(right) if right else 0)


_NUM = r"(?:\d{1,2}|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])"
_DATE = re.compile(rf"(?<!\d)(?:(\d{{4}})[年/-])?({_NUM})[月/-]({_NUM})[日号]?(?!\d)|下周[一二三四五六日天]|明天|后天")
_ASSIGN = re.compile(
    r"(?:请|交给|安排|(?<!路)由|给|指定)([一-龥]{2,4}?)(?=在|于|负责|安排|提交|完成|整理|编写|绘制|交付|。请[他她])"
    r"|(?:^|[，。；：、])([一-龥]{2,4}?)(?=负责(?!人)|领的是|答应|接手)"
)


def deadline(quote, anchor):
    matches = list(_DATE.finditer(quote))
    if not matches or re.search(r"预计(?!工时|结果说明)|争取|待定|尚未批准|可能|改期|撤回|不晚于.{0,10}或", quote):
        return "", ""
    values = set()
    for m in matches:
        if not re.search(r"截止|交付|交齐|提交|完工|完成|交给|前|以前|到期|下班", quote[max(0, m.start()-20):m.end()+24]):
            return "", ""
        try:
            year, month, day = m.groups()
            base = date.fromisoformat(anchor) if not year else None
            if month:
                value = date(int(year) if year else base.year, _number(month), _number(day))
                if not year and value < base:
                    return "", ""
            elif m[0].startswith("下周"):
                weekday = "一二三四五六日".index(m[0][-1].replace("天", "日"))
                value = base + timedelta(days=7 - base.weekday() + weekday)
            else:
                value = base + timedelta(days=1 if m[0] == "明天" else 2)
        except (ValueError, OverflowError, TypeError):
            return "", ""
        values.add(value.isoformat())
    return (values.pop(), matches[0][0]) if len(values) == 1 else ("", "")


def create_fields(batch, item, quote, hint):
    if (item.get("kind") == "task" and re.match(r"(?:向|找|联系).{1,12}(?:核实|问清|询问|咨询)", item["title"])
            and re.search(r"(?:找|向|联系).{1,12}(?:问清|询问|咨询|问明)", quote)
            and not re.search(r"提交|交付|编制|整理|出具|完成|《", quote + item["title"] + item["body"])):
        item.update(kind="communicate", owner="", ownerSource="", due="", dueSource="")
        return
    names = {name for m in _ASSIGN.finditer(quote) for name in m.groups() if name}
    # "仍由某人负责" matches both clause and assignment forms.
    names = {re.sub(r"^(?:仍由|交由|指定|请|由)(?=.{2,})", "", n) for n in names}
    for person in batch.people:
        for name in [person["name"], *person.get("aliases", [])]:
            if name and re.search(re.escape(name) + r"(?:负责|承诺|答应|领的是|接手)", quote):
                names.add(name)
    restored = {n for n, token in batch.names.items() if token == hint and n in quote}
    if hint and hint in quote:
        restored.add(hint)
    # Model hints may disambiguate spelling, never assign a recipient or bystander.
    if not names:
        names = {n for n in restored if re.search(r"(?:交由|委托|经办人[为：])" + re.escape(n), quote)}
    literal = next(iter(names)) if len(names) == 1 else ""
    people = [p for p in batch.people if p["active"] and literal
              and literal in (p["name"], *p.get("aliases", []))]
    owner = people[0]["name"] if len(people) == 1 else ""
    due, evidence = deadline(quote, batch.args.day)
    item.update(owner=owner, due=due, ownerSource=literal, dueSource=evidence)
    modules = {m["id"] for k, m in batch.current.items() if k.startswith("module:")
               and not m.get("archived") and m.get("name") and m["name"] in quote}
    stages = [s["id"] for k, s in batch.current.items() if k.startswith("stage:")
              and s.get("moduleId") in modules and not s.get("archived")]
    if len(modules) == len(stages) == 1:
        item["stage"] = stages[0]

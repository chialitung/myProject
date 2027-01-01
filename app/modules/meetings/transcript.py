"""Render a portable transcript with one comment per original time anchor."""
import re
from datetime import datetime
from zoneinfo import ZoneInfo


def clean(value):
    return re.sub(r'([\\`*_{}\[\]<>#|!~])', r'\\\1', str(value).replace('\r', '').replace('\n', ' '))


def clock(samples):
    seconds, ms = divmod(samples // 16, 1000)
    return f'{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}.{ms:03}'


def span(row):
    return f"{clock(row['start'])} – {clock(row['end'])}"


def markdown(item):
    people = item.get('people', {})
    def name(number):
        if not number:
            return '说话人待确认'
        label = people.get(str(number), {}).get('name')
        return f'{clean(label)}（说话人 {number}）' if label else f'说话人 {number}'

    created = datetime.fromtimestamp(item['created']/1000, ZoneInfo('Asia/Shanghai'))
    turns, marks = item['turns'], item['marks']
    date_label = '录音导入时间' if item.get('time_is_import') else '会议时间'
    lines = [f"# {clean(item['title'])}", '', f'{date_label} {created:%Y-%m-%d %H:%M:%S}（北京时间）  ',
             f"录音时长 {clock(item['length'])} · {len(turns)} 段发言 · {len(marks)} 个标记", '']
    if not item['finished']:
        status = '转写未完成' if item.get('source') == 'import' else '录制中断'
        lines += [f'> {status}，仅包含已保存的发言和标记。', '']
    lines += ['## 发言人', '']
    for number in sorted({t['speaker'] for t in turns}):
        p = people.get(str(number), {})
        fields = [name(number), p.get('org'), p.get('role')]
        if p.get('stakeholder_id'):
            fields.append(f"关联干系人 {p['stakeholder_name']}（ID {p['stakeholder_id']}）")
        lines.append('- ' + ' · '.join([fields[0]] + [clean(x) for x in fields[1:] if x]))
        if p.get('note'):
            lines.append('  - 备注　' + clean(p['note']))
    lines += ['', '## 转录正文', '']
    if not turns:
        lines += ['未识别到发言。', '']
    owners = [dict() for _ in marks]
    for t in turns:
        refs = []
        for i, m in enumerate(marks):
            if m['end'] > t['start'] and m['start'] < t['end']:
                refs.append(f'〔标记 {i+1}〕')
                owners[i][t['speaker']] = None
        lines += [f"**{span(t)}　{name(t['speaker'])}** {''.join(refs)}".rstrip(), '', clean(t['text']), '']
    lines += ['## 发言标记与评论', '']
    if not marks:
        lines.append('无标记。')
    for i, m in enumerate(marks):
        labels = '、'.join(map(name, owners[i])) or '未匹配到发言'
        lines += [f"### 标记 {i+1}　{span(m)}", '', labels, '']
        if m['comment']:
            lines += ['> 评论', '>'] + ['> '+clean(x) for x in m['comment'].split('\n')] + ['']
        else:
            lines += ['无评论。', '']
    return '\n'.join(lines) + '\n'


def material_text(item):
    """Only send the dated transcript and speaker labels to the editable material draft."""
    created = datetime.fromtimestamp(item['created']/1000, ZoneInfo('Asia/Shanghai'))
    date_label = '录音导入时间' if item.get('time_is_import') else '会议时间'
    lines = [f"会议转录　{item['title']}", f"{date_label}　{created:%Y-%m-%d %H:%M:%S}（北京时间）"]
    if not item['finished']:
        status = '转写未完成' if item.get('source') == 'import' else '录制中断'
        lines.append(f'{status}，仅包含已保存的发言。')
    lines.append('')
    people = item.get('people', {})
    for turn in item['turns']:
        if not turn['text'].strip():
            continue
        number = turn['speaker']
        name = people.get(str(number), {}).get('name')
        label = f'说话人 {number}' if number else '说话人待确认'
        if number and name:
            label = f'{name}（{label}）'
        lines.append(f"[{span(turn)}] {label}：{turn['text']}")
    return '\n'.join(lines).strip()

import json
import time
from uuid import UUID

import requests


def rich(content, bold=False, url=None):
    if not content.strip() or len(content.encode('utf-16-le')) > 4000:
        raise ValueError('Invalid Notion text length')
    text = {'content': content}
    if url:
        text['link'] = {'url': url}
    return {'type': 'text', 'text': text, 'annotations': {'bold': bold}}


def render(day, file_id, script, lesson):
    blocks = []

    def add(content, kind='paragraph', **options):
        parts = [rich(content, **options)] if isinstance(content, str) else content
        block = {'object': 'block', 'type': kind, kind: {'rich_text': parts}}
        blocks.append(block)
        return block

    def section(title):
        add(title, 'heading_3')

    def bullets(lines):
        for line in lines:
            add(line, 'bulleted_list_item')

    def conversation(d, language):
        add([rich(('\n' if i else '') + t.speaker + '　', True) if j == 0
             else rich(getattr(t, language)) for i, t in enumerate(d.turns) for j in range(2)])

    add(lesson.title, 'heading_2')
    add(lesson.key_sentence, bold=True)
    add([rich(f'EBS Easy English · {day} ({"월화수목금토일"[day.weekday()]}) 07:20　'),
         rich('방송 다시 듣기', url=f'https://drive.google.com/file/d/{file_id}/view')])
    section('01　Learning Points · 이것이 포인트!')
    add(lesson.learning_points)
    add('듣기 미션　' + lesson.listening_task.question)
    add('한국어를 보고 영어로 먼저 말해 보세요.', bold=True)
    first = next(d for d in script.dialogues if any(lesson.key_sentence in t.english for t in d.turns))
    conversation(first, 'korean')
    section('02　Vocab · 미리 알아 두기')
    bullets(lesson.vocabulary)
    section('03　Easy Talk · 방송 대화')
    for d in script.dialogues:
        m, s = divmod(d.start_seconds, 60)
        add(f'{m:02}:{s:02}　{d.topic}', bold=True)
        conversation(d, 'english')
        if d != first:
            conversation(d, 'korean')
    add(lesson.pronunciation)
    section('04　Sentence Pattern · 말문을 여는 패턴')
    for i, p in enumerate(lesson.patterns, 1):
        add(f'{i}. {p.formula}', bold=True)
        add(p.explanation)
        bullets(p.examples)
    section('05　In Other Words · 같은 뜻, 다른 표현')
    for line in lesson.paraphrases:
        add(line)
    section('06　Useful Tip · 활용 팁')
    add(lesson.tip)
    section('07　Practice Makes Perfect! · 바꿔 말하기')
    for p in lesson.patterns:
        add(p.drill, bold=True)
        bullets(p.substitutions)
    answers = ['듣기 미션　' + lesson.listening_task.answer]
    for heading, quizzes in [('08　Challenge! · 문장력 훈련', lesson.challenge),
                             ('09　Now You Talk! · 직접 말해 보세요', lesson.speaking)]:
        section(heading)
        answers.append(heading)
        for i, pair in enumerate(quizzes, 1):
            add(f'{i}. {pair.question}')
            answers.append(f'{i}. {pair.answer}')
    add('내 이야기　' + lesson.personal.question)
    answers.append('내 이야기　' + lesson.personal.answer)
    section('10　Answers · 예시 답안')
    toggle = add('답안 펼치기', 'toggle')
    start = len(blocks)
    for line in answers:
        add(line)
    toggle['toggle']['children'] = blocks[start:]
    del blocks[start:]
    add('Easy Talk은 방송 음성을 전사한 대화입니다. 번역과 해설, 응용 예문 및 문제는 AI로 만든 복습 자료입니다.')
    if len(blocks) > 100 or len(json.dumps(blocks).encode()) > 480000:
        raise ValueError('Notion payload too large')
    return blocks


def signature(block):
    kind = block['type']
    return kind, ''.join(r['text']['content'] for r in block[kind]['rich_text'])


class Notion:
    def __init__(self, token):
        self.headers = {'Authorization': 'Bearer ' + token, 'Notion-Version': '2025-09-03'}

    def request(self, method, path, **kwargs):
        for attempt in range(4):
            try:
                res = requests.request(method, 'https://api.notion.com/v1/' + path,
                                       headers=self.headers, timeout=45, **kwargs)
            except requests.RequestException:
                if method != 'GET' or attempt == 3:
                    raise
                time.sleep(2 ** attempt)
                continue
            if res.status_code == 429 or (method == 'GET' and res.status_code >= 500):
                if attempt < 3:
                    time.sleep(max(2 ** attempt, int(res.headers.get('Retry-After', 1))))
                    continue
            res.raise_for_status()
            return res.json()

    def children(self, parent):
        params = {'page_size': 100}
        while True:
            page = self.request('GET', f'blocks/{parent}/children', params=params)
            yield from page['results']
            if not page['has_more']:
                return
            params['start_cursor'] = page['next_cursor']

    def find(self, parent, title):
        ids = [b['id'] for b in self.children(parent)
               if b['type'] == 'child_page' and b['child_page']['title'].strip() == title]
        if len(ids) > 1:
            raise ValueError('Ambiguous page')
        return ids[0] if ids else None

    def create(self, parent, title, blocks):
        # Never blindly repeat a POST after a timeout.
        body = {'parent': {'page_id': parent}, 'properties': {'title': {'title': [rich(title)]}},
                'children': blocks}
        page = self.request('POST', 'pages', json=body)
        return page['id']

    def month(self, root, day, create=False):
        root = str(UUID(root))
        page = self.request('GET', 'pages/' + root)
        title = ''.join(r['plain_text'] for r in page['properties']['title']['title']).strip()
        year = f'영어 - {day.year}'
        if title != year:
            if title.startswith('영어 - '):
                raise ValueError('Year page mismatch')
            parent = self.find(root, year)
            if not parent and not create:
                return None
            root = parent or self.create(root, year, [])
        name = f'Easy English - {day:%y%m}'
        month = self.find(root, name)
        if not month and create:
            month = self.create(root, name, [])
        return month

    def publish(self, parent, title, blocks):
        if self.find(parent, title):
            return 'existing'
        page_id = self.create(parent, title, blocks)
        for delay in (1, 3, 6):
            time.sleep(delay)
            if self.find(parent, title) != page_id:
                continue
            saved = list(self.children(page_id))
            if list(map(signature, saved)) != list(map(signature, blocks)):
                continue
            i = next(i for i, b in enumerate(blocks) if b['type'] == 'toggle')
            answers = list(self.children(saved[i]['id']))
            if list(map(signature, answers)) == list(map(signature, blocks[i]['toggle']['children'])):
                return 'verified'
        raise RuntimeError('Notion verification failed')

import json
import re
from difflib import SequenceMatcher
from pathlib import Path

from pydantic import BaseModel, ConfigDict, field_validator


class Record(BaseModel):
    model_config = ConfigDict(extra='forbid')

    @field_validator('*')
    @classmethod
    def nonempty(cls, value):
        if isinstance(value, str) and (not value.strip() or len(value) > 700):
            raise ValueError('Invalid text length')
        return value


class Turn(Record):
    speaker: str
    english: str
    korean: str


class Dialogue(Record):
    topic: str
    start_seconds: int
    turns: list[Turn]


class Script(Record):
    complete: bool
    review: bool
    dialogues: list[Dialogue]


class Pattern(Record):
    formula: str
    explanation: str
    examples: list[str]
    drill: str
    substitutions: list[str]


class Quiz(Record):
    question: str
    answer: str


class Lesson(Record):
    title: str
    key_sentence: str
    learning_points: str
    listening_task: Quiz
    vocabulary: list[str]
    pronunciation: str
    patterns: list[Pattern]
    paraphrases: list[str]
    tip: str
    challenge: list[Quiz]
    speaking: list[Quiz]
    personal: Quiz


def words(s):
    return re.findall('[a-z0-9]+', s.lower().replace('’', '').replace("'", ''))


def validate_script(script, transcript, saturday):
    if not script.complete or (saturday and not script.review):
        raise ValueError('Incomplete or unexpected review')
    if not (2 if script.review else 1) <= len(script.dialogues) <= 6:
        raise ValueError('Dialogue count')
    previous = -1
    seen = set()
    for d in script.dialogues:
        if not previous < d.start_seconds < transcript['seconds'] or not 3 <= len(d.turns) <= 14:
            raise ValueError('Invalid dialogue')
        previous = d.start_seconds
        if len({t.speaker for t in d.turns}) < 2:
            raise ValueError('Missing speaker')
        # Require local, ordered English evidence, allowing small recognition errors.
        target = []
        for t in d.turns:
            if not re.search('[가-힣]', t.korean) or not words(t.english):
                raise ValueError('Invalid bilingual line')
            target.extend(words(t.english))
        if len(target) < 12 or tuple(target) in seen:
            raise ValueError('Short or duplicate dialogue')
        seen.add(tuple(target))
        if not any(supports_dialogue(d, target, transcript.get(lang, [])) for lang in ('en', 'ko')):
            raise ValueError('Insufficient transcript evidence')


def supports_dialogue(dialogue, target, track):
    # A track may miss a line at a language switch. Require a complete match
    # on a single pass, never a patchwork of unrelated recognition fragments.
    source = words(' '.join(text for sec, text in track
                            if -12 <= sec - dialogue.start_seconds <= 90))
    matcher = SequenceMatcher(None, target, source, autojunk=False)
    aligned = {i for a, _, n in matcher.get_matching_blocks() for i in range(a, a+n)}
    if len(aligned) < .78 * len(target):
        return False
    offset = 0
    for turn in dialogue.turns:
        size = len(words(turn.english))
        if len(aligned.intersection(range(offset, offset + size))) < .55 * size:
            return False
        offset += size
    return True


def validate_lesson(lesson, script):
    if not (5 <= len(lesson.vocabulary) <= 10 and len(lesson.patterns) == 2
            and len(lesson.paraphrases) == 3 and len(lesson.challenge) == 2
            and len(lesson.speaking) == 5):
        raise ValueError('Missing exercise or vocabulary')
    if not any(lesson.key_sentence in t.english for d in script.dialogues for t in d.turns):
        raise ValueError('Key sentence missing from script')
    items = lesson.vocabulary + lesson.paraphrases
    for p in lesson.patterns:
        if len(p.examples) != 2 or len(p.substitutions) != 3:
            raise ValueError('Pattern count')
        items += p.examples + p.substitutions
    if any(not words(s) or not re.search('[가-힣]', s) or len(s) > 700 for s in items):
        raise ValueError('Missing bilingual content')


def generate(day, transcript, model):
    from openai import OpenAI
    client = OpenAI(max_retries=2, timeout=180)
    prompts = Path(__file__).with_name('prompts')
    saturday = day.weekday() == 5

    def ask(name, schema, data, check):
        instructions = (prompts / (name + '.md')).read_text(encoding='utf8')
        for attempt in range(2):
            response = client.responses.parse(
                model=model, store=False, text_format=schema, instructions=instructions,
                input=json.dumps(data, ensure_ascii=False))
            result = response.output_parsed
            if result is None:
                raise ValueError('No structured response')
            try:
                check(result)
                return result
            except ValueError as error:
                if attempt:
                    raise
                instructions += '\n이전 검증 실패를 바로잡아 주세요. ' + str(error)

    script = ask('extract', Script, dict(date=str(day), saturday=saturday, tracks=transcript),
                 lambda s: validate_script(s, transcript, saturday))
    lesson = ask('study', Lesson, script.model_dump(), lambda l: validate_lesson(l, script))
    return script, lesson

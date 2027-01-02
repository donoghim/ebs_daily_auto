import json
import re
from difflib import SequenceMatcher
from pathlib import Path

from pydantic import BaseModel, ConfigDict, field_validator


class LessonValidationError(ValueError):
    pass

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


class StartScript(Script):
    mission_sentence: str
    mission_start_seconds: int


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


class BilingualText(Record):
    english: str
    korean: str


class StudyPattern(Record):
    formula: str
    explanation: str
    examples: list[BilingualText]


class SentencePart(Record):
    text: str
    explanation: str


class StartExpression(Record):
    expression: str
    explanation: str
    example: BilingualText


class StartLesson(Record):
    title: str
    mission_translation: str
    introduction: str
    sentence_parts: list[SentencePart]
    pattern: StudyPattern
    pattern_practice: list[Quiz]
    pronunciation: str
    vocabulary: list[BilingualText]
    next_steps: list[StartExpression]
    extra_expressions: list[StartExpression]
    fill_in: list[Quiz]
    speaking: list[Quiz]


class PowerExpression(Record):
    phrase: str
    definition: BilingualText
    example_dialogue: list[Turn]
    example: BilingualText


class PowerLesson(Record):
    title: str
    warm_up: BilingualText
    expressions: list[PowerExpression]
    pattern: StudyPattern
    vocabulary_word: str
    vocabulary_note: BilingualText
    practice: list[Quiz]


def words(s):
    return re.findall('[a-z0-9]+', s.lower().replace('’', '').replace("'", ''))


def validate_script(script, transcript, saturday, *, minimum_words=12, minimum_turns=3):
    if not script.complete or (saturday and not script.review):
        raise LessonValidationError('Incomplete or unexpected review')
    previous = -1
    seen = set()
    dialogues = []
    for d in script.dialogues:
        target = []
        for t in d.turns:
            tokens = words(t.english)
            if not re.search('[가-힣]', t.korean) or not tokens:
                raise LessonValidationError('Invalid bilingual line')
            target.extend(tokens)
        signature = tuple(target)
        if signature in seen:
            continue
        if not previous < d.start_seconds < transcript['seconds']:
            raise LessonValidationError('Dialogue timestamps must be ordered and within the recording')
        if not minimum_turns <= len(d.turns) <= 14:
            raise LessonValidationError(f'Dialogue has {len(d.turns)} turns, expected {minimum_turns} to 14')
        if len({t.speaker for t in d.turns}) < 2:
            raise LessonValidationError('Missing speaker')
        if len(target) < minimum_words:
            raise LessonValidationError(f'Dialogue has {len(target)} English words (minimum is {minimum_words})')
        if not any(supports_dialogue(d, target, transcript.get(lang, [])) for lang in ('en', 'ko', 'mixed')):
            raise LessonValidationError('Insufficient transcript evidence')
        previous = d.start_seconds
        dialogues.append(d)
        seen.add(signature)

    minimum_dialogues = 2 if script.review else 1
    if not minimum_dialogues <= len(dialogues) <= 6:
        raise LessonValidationError(f'Expected {minimum_dialogues} to 6 distinct dialogues, found {len(dialogues)}')
    return script.model_copy(update={'dialogues': dialogues})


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
        raise LessonValidationError('Missing exercise or vocabulary')
    if not any(lesson.key_sentence in t.english for d in script.dialogues for t in d.turns):
        raise LessonValidationError('Key sentence missing from script')
    items = lesson.vocabulary + lesson.paraphrases
    for p in lesson.patterns:
        if len(p.examples) != 2 or len(p.substitutions) != 3:
            raise LessonValidationError('Pattern count')
        items += p.examples + p.substitutions
    if any(not words(s) or not re.search('[가-힣]', s) or len(s) > 700 for s in items):
        raise LessonValidationError('Missing bilingual content')
    return lesson


def contains_words(text, phrase):
    phrase_words = words(phrase)
    return bool(phrase_words) and f" {' '.join(phrase_words)} " in f" {' '.join(words(text))} "


def validate_start_script(script, transcript, minimum_words):
    verified = validate_script(script, transcript, False, minimum_words=minimum_words, minimum_turns=2)
    if not 0 <= verified.mission_start_seconds < transcript['seconds']:
        raise LessonValidationError('Mission sentence timestamp is outside the recording')
    for language in ('en', 'ko', 'mixed'):
        window = ' '.join(text for second, text in transcript.get(language, [])
                          if -12 <= second - verified.mission_start_seconds <= 30)
        if contains_words(window, verified.mission_sentence):
            return verified
    raise LessonValidationError('Mission sentence is missing from the transcript near its timestamp')


def validate_start_lesson(lesson, script):
    if not (2 <= len(lesson.sentence_parts) <= 5 and 3 <= len(lesson.pattern.examples) <= 4
            and len(lesson.pattern_practice) == 2 and 3 <= len(lesson.vocabulary) <= 6
            and len(lesson.next_steps) == 2 and 1 <= len(lesson.extra_expressions) <= 3
            and len(lesson.fill_in) == 2 and len(lesson.speaking) == 3):
        raise LessonValidationError('Start English section item counts do not match the instructions')
    part_letters = ''.join(words(' '.join(part.text for part in lesson.sentence_parts)))
    if part_letters != ''.join(words(script.mission_sentence)):
        raise LessonValidationError('Sentence structure must reproduce the verified mission sentence in order')
    turns = [turn.english for dialogue in script.dialogues for turn in dialogue.turns]
    if not all(any(contains_words(turn, item.expression) for turn in turns) for item in lesson.next_steps):
        raise LessonValidationError('Each One More Step expression must come from the verified dialogue')
    return lesson


def validate_power_lesson(lesson, script):
    if not (len(lesson.expressions) == 3 and len(lesson.pattern.examples) == 2 and len(lesson.practice) == 3):
        raise LessonValidationError('Power English requires three expressions, two pattern examples and three exercises')
    turns = [turn.english for dialogue in script.dialogues for turn in dialogue.turns]
    phrases = [item.phrase for item in lesson.expressions]
    if len({tuple(words(phrase)) for phrase in phrases}) != 3 or not all(
        any(contains_words(turn, phrase) for turn in turns) for phrase in phrases
    ):
        raise LessonValidationError('Power expressions must be three distinct phrases from the verified dialogue')
    if not all(len(item.example_dialogue) == 2 for item in lesson.expressions):
        raise LessonValidationError('Each Power Note requires one two-turn example dialogue')
    if not any(contains_words(turn, lesson.vocabulary_word) for turn in turns):
        raise LessonValidationError('Power Vocab must come from the verified dialogue')
    return lesson


def generate(day, transcript, backend, *, program_title='Easy English'):
    prompts = Path(__file__).with_name('prompts')
    weekly_review_expected = program_title == 'Easy English' and day.weekday() == 5
    is_start = program_title == 'Start English'
    minimum_words = 6 if is_start else 12

    def ask(name, schema, data, check):
        instructions = (prompts / (name + '.md')).read_text(encoding='utf8').replace('{program}', program_title)
        prompt_data = json.dumps(data, ensure_ascii=False)
        stage = 'Broadcast dialogue extraction' if name == 'extract' else 'Lesson exercises'
        if name == 'extract' and is_start:
            instructions += '\n' + (prompts / 'start-extract.md').read_text(encoding='utf8')
        feedback = ''
        for attempt in range(2):
            try:
                result = backend.parse(schema, instructions + feedback, prompt_data)
                if result is None:
                    raise LessonValidationError('No structured response was returned')
                return check(result)
            except ValueError as error:
                reason = (str(error) if isinstance(error, LessonValidationError)
                          else 'Response did not match the required structure')
                if attempt:
                    raise LessonValidationError(f'{stage}: {reason}') from None
                feedback = f'\n이전 응답의 검증 실패를 수정해 주세요. 사유: {reason}'

    extraction_input = dict(date=str(day), weekly_review_expected=weekly_review_expected,
                            minimum_dialogue_words=minimum_words, minimum_dialogue_turns=2 if is_start else 3,
                            tracks=transcript)
    if is_start:
        script = ask('extract', StartScript, extraction_input,
                     lambda result: validate_start_script(result, transcript, minimum_words))
        study_input = {'mission_sentence': script.mission_sentence, 'dialogues': [
            dialogue.model_dump() for dialogue in script.dialogues
        ]}
        lesson = ask('start-study', StartLesson, study_input,
                     lambda result: validate_start_lesson(result, script))
    else:
        script = ask('extract', Script, extraction_input,
                     lambda result: validate_script(result, transcript, weekly_review_expected))
        if program_title == 'Power English':
            lesson = ask('power-study', PowerLesson, script.model_dump(),
                         lambda result: validate_power_lesson(result, script))
        else:
            lesson = ask('study', Lesson, script.model_dump(), lambda result: validate_lesson(result, script))
    return script, lesson

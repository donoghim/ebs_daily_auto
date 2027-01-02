import json
import os
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, call, patch
from uuid import uuid4

from easy_english import gemini_transcriber, pipeline
from easy_english.provider import provider
from easy_english.lesson import (
    Lesson, LessonValidationError, PowerLesson, Script, StartLesson, StartScript,
    generate, validate_lesson, validate_script,
)
from easy_english.notion import Notion, render


def fixture():
    text = ['Do you have a minute?', 'Yes, what do you need?', 'Can you help with this box?']
    turns = [dict(speaker='ABA'[i], english=line, korean='연습 문장') for i, line in enumerate(text)]
    script = Script(complete=True, review=False, dialogues=[
        dict(topic='도움 청하기', start_seconds=30, turns=turns)])
    question = dict(question='상자를 옮겨 줄래요?', answer='Can you move the box?')
    example = 'a box 상자'
    pattern = dict(formula='Can you', explanation='부탁', examples=[example]*2,
                   drill='Can you ___?', substitutions=[example]*3)
    lesson = Lesson(title='연습', key_sentence=text[0], learning_points='부탁', listening_task=question,
                    vocabulary=[example]*5, pronunciation='강세', patterns=[pattern]*2,
                    paraphrases=[example]*3, tip='팁', challenge=[question]*2,
                    speaking=[question]*5, personal=question)
    return dict(seconds=1100, en=[[30, ' '.join(text)]]), script, lesson


class LessonTests(unittest.TestCase):
    def setUp(self):
        self.audio, self.script, self.lesson = fixture()
        self.day = date(2027, 1, 1)
        self.api = Notion('dummy')
        self.api.request = Mock()
        self.root = str(uuid4())

    def blocks(self):
        return render(self.day, 'fake', self.script, self.lesson)

    def test_daily(self):
        validate_script(self.script, self.audio, False)
        validate_lesson(self.lesson, self.script)
        blocks = self.blocks()
        kinds = [b['type'] for b in blocks]
        self.assertEqual(kinds.count('heading_3'), 10)
        self.assertEqual(kinds.count('bulleted_list_item'), 15)
        self.assertEqual(len(blocks[-2]['toggle']['children']), 11)

    def test_bad_script(self):
        with self.assertRaises(ValueError):
            validate_script(self.script, self.audio, True)
        self.script.dialogues[0].turns[0].english = 'Entirely unrelated fictional content'
        with self.assertRaises(ValueError):
            validate_script(self.script, self.audio, False)

    def test_generation_retry_uses_the_failed_validation_rule(self):
        incomplete = self.script.model_copy(update={'complete': False})
        backend = Mock()
        backend.parse.side_effect = [incomplete, self.script, self.lesson]
        self.assertEqual(generate(self.day, self.audio, backend), (self.script, self.lesson))
        retry_instructions = backend.parse.call_args_list[1].args[1]
        self.assertIn('Incomplete or unexpected review', retry_instructions)

    def test_failed_generation_names_the_stage_and_reason(self):
        backend = Mock()
        backend.parse.return_value = self.script.model_copy(update={'complete': False})
        with self.assertRaisesRegex(LessonValidationError, 'Broadcast dialogue extraction: Incomplete or unexpected review'):
            generate(self.day, self.audio, backend)

    def test_start_english_accepts_verified_short_dialogue_and_removes_repeat(self):
        lines = ['Need help?', 'Yes, please.', 'Come right in.']
        dialogue = self.script.dialogues[0].model_copy(deep=True)
        for turn, line in zip(dialogue.turns, lines):
            turn.english = line
        repeat = dialogue.model_copy(update={'start_seconds': 120})
        script = StartScript(complete=True, review=False, dialogues=[dialogue, repeat],
                             mission_sentence=lines[0], mission_start_seconds=30)
        transcript = {'seconds': 1100, 'en': [[30, ' '.join(lines)]]}
        example = dict(english='Need a hand?', korean='도움이 필요하세요?')
        quiz = dict(question='도움이 필요하세요?', answer='Need help?')
        next_steps = [dict(expression=line, explanation='쓰임 설명', example=example)
                      for line in lines[1:]]
        lesson = StartLesson(
            title='Offering help · 도움 제안', mission_translation='도움이 필요하세요?',
            introduction='도움을 제안하는 상황', sentence_parts=[
                dict(text='Need', explanation='필요하다'), dict(text='help?', explanation='도움')],
            pattern=dict(formula='Need + 명사?', explanation='필요 여부 묻기', examples=[example] * 3),
            pattern_practice=[quiz] * 2, pronunciation='help에 강세', vocabulary=[example] * 3,
            next_steps=next_steps, extra_expressions=next_steps[:1],
            fill_in=[quiz] * 2, speaking=[quiz] * 3,
        )
        backend = Mock()
        backend.parse.side_effect = [script, lesson]

        cleaned, generated = generate(self.day, transcript, backend, program_title='Start English')

        self.assertEqual(cleaned.dialogues, [dialogue])
        self.assertEqual(generated, lesson)
        blocks = render(self.day, None, cleaned, generated, program_title='Start English', broadcast_time='07:00')
        headings = [block['heading_3']['rich_text'][0]['text']['content'] for block in blocks
                    if block['type'] == 'heading_3']
        self.assertEqual([heading.split(' · ')[0] for heading in headings],
                         ["Let's Start!", 'Sentence Structure', 'Pattern Practice', 'Dialogue',
                          'Listen and Repeat', 'Key Words & Expressions', 'One More Step',
                          'Extra Expressions', 'Practice Yourself!', 'Answers'])
        self.assertEqual(len(blocks[-2]['toggle']['children']), 10)
        self.assertEqual(len(backend.parse.call_args_list), 2)
        with self.assertRaisesRegex(LessonValidationError, 'minimum is 12'):
            validate_script(script, transcript, False)
        with self.assertRaisesRegex(LessonValidationError, 'Insufficient transcript evidence'):
            validate_script(script, {'seconds': 1100, 'en': [[30, 'Unrelated sentence']]}, False, minimum_words=6)
        with self.assertRaisesRegex(LessonValidationError, 'distinct dialogues, found 1'):
            validate_script(script.model_copy(update={'review': True}), transcript, False, minimum_words=6)

    def test_two_verified_turns_can_form_a_start_dialogue(self):
        dialogue = self.script.dialogues[0].model_copy(update={'turns': self.script.dialogues[0].turns[:2]})
        script = self.script.model_copy(update={'dialogues': [dialogue]})
        self.assertEqual(validate_script(script, self.audio, False, minimum_words=6,
                                         minimum_turns=2).dialogues, [dialogue])
        with self.assertRaisesRegex(LessonValidationError, 'Dialogue has 2 turns'):
            validate_script(script, self.audio, False)

    def test_power_format_and_matching_answers(self):
        phrases = ['have a minute', 'what do you need', 'help with this box']
        example = dict(english='Could you help me?', korean='도와주실 수 있나요?')
        exercise = dict(question='잠깐 시간 있어요?', answer='Do you have a minute?')
        expressions = [
            dict(phrase=phrase, definition=example, example_dialogue=[
                dict(speaker='A', **example), dict(speaker='B', **example)], example=example)
            for phrase in phrases
        ]
        lesson = PowerLesson(
            title='Helping out · 도움 요청', warm_up=example, expressions=expressions,
            pattern=dict(formula='Could you ...?', explanation='정중한 부탁', examples=[example] * 2),
            vocabulary_word='box', vocabulary_note=example, practice=[exercise] * 3,
        )
        backend = Mock()
        backend.parse.side_effect = [self.script, lesson]
        script, generated = generate(self.day, self.audio, backend, program_title='Power English')
        blocks = render(self.day, None, script, generated, program_title='Power English', broadcast_time='07:40')
        headings = [block['heading_3']['rich_text'][0]['text']['content'] for block in blocks
                    if block['type'] == 'heading_3']
        self.assertEqual([heading.split(' · ')[0] for heading in headings],
                         ['Power Warm-up', 'Power Expressions', 'Power Dialog', 'Power Note',
                          'Power Pattern', 'Power Vocab', 'Power Practice', 'Answers'])
        answers = blocks[-2]['toggle']['children']
        self.assertEqual(answers[0]['paragraph']['rich_text'][0]['text']['content'], '표현 연결　1–C, 2–A, 3–B')
        self.assertEqual(len(answers), 4)

        expressions = lesson.expressions.copy()
        expressions[0] = expressions[0].model_copy(update={'phrase': 'clearly absent'})
        backend.parse.side_effect = [self.script, lesson.model_copy(update={'expressions': expressions})] + [
            lesson.model_copy(update={'expressions': expressions})]
        with self.assertRaisesRegex(LessonValidationError, 'three distinct phrases from the verified dialogue'):
            generate(self.day, self.audio, backend, program_title='Power English')

    def test_dialogue_at_language_switch(self):
        self.audio['ko'] = [[30, '대화 들어보세요. ' + self.audio['en'][0][1]]]
        self.audio['en'] = [[38, 'Yes, what do you need? Can you help with this box?']]
        validate_script(self.script, self.audio, False)
        self.audio['ko'] = [[30, 'Do you have a minute?']]
        with self.assertRaises(ValueError):
            validate_script(self.script, self.audio, False)

    def test_review(self):
        self.script.review = True
        d = self.script.dialogues[0].model_copy(deep=True)
        d.start_seconds = 600
        d.turns[0].english = 'Are you busy right now?'
        self.audio['en'].append([600, ' '.join(t.english for t in d.turns)])
        self.script.dialogues.append(d)
        validate_script(self.script, self.audio, True)
        self.assertIn('10:00', str(self.blocks()))
        d.start_seconds = 1
        with self.assertRaises(ValueError):
            validate_script(self.script, self.audio, True)

    def test_incomplete(self):
        self.lesson.speaking.pop()
        with self.assertRaises(ValueError):
            validate_lesson(self.lesson, self.script)

    def test_pagination(self):
        self.api.request.side_effect = [
            dict(results=[], has_more=True, next_cursor='page2'),
            dict(results=[dict(id='a', type='child_page', child_page=dict(title='0101'))], has_more=False)]
        self.assertEqual(self.api.publish('m', '0101', []), 'existing')
        self.assertEqual(self.api.request.call_count, 2)

    def test_month(self):
        self.api.request.return_value = {
            'properties': {'title': {'type': 'title', 'title': [{'plain_text': '영어 - 2027'}]}}
        }
        self.api.find = Mock(return_value=None)
        self.api.create = Mock(return_value='m')
        self.assertIsNone(self.api.month(self.root, self.day))
        self.api.create.assert_not_called()
        self.assertEqual(self.api.month(self.root, self.day, True), 'm')
        self.api.create.assert_called_once_with(self.root, 'Easy English - 2701', [])
        with self.assertRaises(ValueError):
            self.api.month(self.root, date(2028, 1, 1), True)

    @patch('easy_english.notion.time.sleep')
    def test_verify(self, sleep):
        blocks = self.blocks()
        self.api.find = Mock(side_effect=[None, 'new'])
        self.api.create = Mock(return_value='new')
        blocks[-2]['id'] = 'answers'
        self.api.children = Mock(side_effect=[blocks, blocks[-2]['toggle']['children']])
        self.assertEqual(self.api.publish('m','0101',blocks), 'verified')

    @patch.dict(os.environ, dict(LESSON_DATE='2020-01-01', PREVIEW='false', NOTION_TOKEN='dummy',
                                 GEMINI_API_KEY='dummy', NOTION_PARENT_PAGE_ID='dummy'), clear=True)
    @patch('easy_english.pipeline.recording')
    @patch('easy_english.pipeline.Notion')
    def test_existing_no_download(self, notion, recording):
        self.assertEqual(pipeline.run(), 'Existing day preserved')
        recording.assert_not_called()
        notion.return_value.publish.assert_not_called()

    @patch.dict(os.environ, dict(LESSON_DATE='2020-01-01', PREVIEW='true', GEMINI_API_KEY='dummy'), clear=True)
    @patch('easy_english.pipeline.Notion')
    def test_preview(self, notion):
        with patch.object(pipeline, 'recording', return_value='file'), \
             patch.object(pipeline, 'transcribe', return_value=self.audio), \
             patch.object(pipeline, 'generate', return_value=(self.script, self.lesson)):
            self.assertIn('Preview only', pipeline.run())
        notion.assert_not_called()

    @patch.dict(os.environ, dict(PREVIEW='true', NOTION_TOKEN='dummy', GEMINI_API_KEY='dummy',
                                 NOTION_PARENT_PAGE_ID='0123456789abcdef0123456789abcdef'), clear=True)
    @patch.object(pipeline, 'Notion')
    def test_local_publish_routes_each_program_without_drive(self, notion):
        day = date(2020, 1, 1)
        root = '01234567-89ab-cdef-0123-456789abcdef'
        api = notion.return_value
        api.page_title.return_value = 'EBS 생성'
        api.publish.return_value = 'verified'
        for program, page_title, time in (
            ('스타트', 'Start English', '07:00'),
            ('이지', 'Easy English', '07:20'),
            ('파워', 'Power English', '07:40'),
        ):
            with self.subTest(program=program):
                api.reset_mock()
                api.find.side_effect = ['channel-page', None]
                local_path = Path(f'recording-{program}.m4a')
                with (
                    patch.object(pipeline, 'recording') as drive_recording,
                    patch.object(pipeline, 'transcribe', return_value=self.audio) as whisper,
                    patch.object(pipeline, 'transcribe_gemini', return_value=self.audio) as gemini_transcribe,
                    patch.object(pipeline, 'generate', return_value=(self.script, self.lesson)) as generate,
                ):
                    method = {'transcriber': 'whisper'} if program == '스타트' else {}
                    result = pipeline.run(day=day, local_path=local_path, program=program, **method)
                self.assertEqual(result, 'verified')
                drive_recording.assert_not_called()
                if method:
                    whisper.assert_called_once_with(local_path)
                    gemini_transcribe.assert_not_called()
                else:
                    whisper.assert_not_called()
                    gemini_transcribe.assert_called_once_with(local_path)
                generate.assert_called_once()
                self.assertEqual(generate.call_args.kwargs['program_title'], page_title)
                api.month.assert_not_called()
                self.assertEqual(api.find.call_args_list, [call(root, page_title), call('channel-page', '2020-01-01')])
                parent, title, blocks = api.publish.call_args.args
                self.assertEqual((parent, title), ('channel-page', '2020-01-01'))
                self.assertIn(f'EBS {page_title} · 2020-01-01 (수) {time}', str(blocks))
                self.assertNotIn('drive.google.com', str(blocks))

    @patch.dict(os.environ, dict(LESSON_DATE='2020-01-05'), clear=True)
    def test_sunday(self):
        self.assertEqual(pipeline.run(), 'Sunday skipped')


class GeminiTranscriberTests(unittest.TestCase):
    @staticmethod
    def payload(segments):
        return {'candidates': [{'finishReason': 'STOP', 'content': {'parts': [
            {'text': json.dumps(segments, ensure_ascii=False)},
        ]}}]}

    def test_mixed_transcript_sorts_segments_and_ignores_invalid_timecodes(self):
        segments = [{'timecode': '00:06', 'text': 'Hello'},
                    {'timecode': '00:04', 'text': '안녕하세요'},
                    {'timecode': '18:31', 'text': 'invalid offset'}]
        with self.assertLogs(gemini_transcriber.LOGGER, level='WARNING'):
            self.assertEqual(gemini_transcriber.timestamped_transcript(self.payload(segments), 30),
                             [[4, '안녕하세요'], [6, 'Hello']])

    @patch.object(gemini_transcriber, 'request_transcript')
    def test_clip_offsets_map_to_the_recording_and_overlap_is_removed(self, request):
        bytes_per_second = gemini_transcriber.BYTES_PER_SECOND
        request.return_value = self.payload([
            {'timecode': '00:04', 'text': 'preceding overlap'},
            {'timecode': '00:08', 'text': '안녕하세요'},
            {'timecode': '00:10', 'text': 'Hello'},
            {'timecode': '00:53', 'text': 'Goodbye'},
        ])
        self.assertEqual(gemini_transcriber.transcribe_chunk(bytes(360 * bytes_per_second), 'key', 300, 600),
                         [[300, '안녕하세요'], [302, 'Hello'], [345, 'Goodbye']])
        self.assertEqual(len(request.call_args.args[0]), 68 * bytes_per_second)

    @patch.dict(os.environ, {'GEMINI_API_KEY': 'test-only'}, clear=True)
    @patch.object(gemini_transcriber, 'decode_mono')
    @patch.object(gemini_transcriber, 'transcribe_chunk')
    def test_empty_transcript_is_rejected_after_all_chunks(self, transcribe, decode):
        decode.return_value = bytes(900 * gemini_transcriber.BYTES_PER_SECOND)
        transcribe.return_value = []
        with self.assertRaisesRegex(gemini_transcriber.GeminiTranscriptionError, 'incomplete'):
            gemini_transcriber.transcribe_gemini(Path('recording.m4a'))
        self.assertEqual(sorted(invocation.args[2] for invocation in transcribe.call_args_list), [0, 300, 600])


class ProviderTests(unittest.TestCase):
    @patch.dict(os.environ, {'GEMINI_API_KEY': 'dummy-google', 'OPENAI_API_KEY': 'dummy-other'}, clear=True)
    def test_default_google(self):
        backend = provider()
        self.assertEqual(backend.key, 'dummy-google')
        self.assertNotIn('dummy-google', repr(backend))
        self.assertEqual(backend.url, 'https://generativelanguage.googleapis.com/v1beta/openai/')
        import httpx
        import json

        def reply(client, request, **kwargs):
            self.assertEqual(request.url.host, 'generativelanguage.googleapis.com')
            self.assertEqual(request.url.path, '/v1beta/openai/chat/completions')
            self.assertEqual(request.headers['authorization'], 'Bearer dummy-google')
            body = json.loads(request.content)
            self.assertEqual(body['response_format']['type'], 'json_schema')
            return httpx.Response(200, request=request, json={
                'id': 'test', 'object': 'chat.completion', 'created': 123, 'model': body['model'],
                'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {
                    'role': 'assistant', 'content': fixture()[1].model_dump_json()}}]})

        with patch.object(httpx.Client, 'send', reply):
            self.assertEqual(backend.parse(Script, 'test', 'input'), fixture()[1])

    @patch.dict(os.environ, dict(LESSON_PROVIDER='openrouter', LESSON_MODEL='test',
                                 OPENROUTER_API_KEY='dummy-router'), clear=True)
    def test_router(self):
        with patch('openai.OpenAI') as sdk:
            provider().parse(Script, 'test', 'data')
            self.assertEqual(sdk.call_args.kwargs['base_url'], 'https://openrouter.ai/api/v1')
            params = sdk.return_value.__enter__.return_value.chat.completions.parse.call_args.kwargs
            self.assertTrue(params['extra_body']['provider']['require_parameters'])

    @patch.dict(os.environ, dict(LESSON_PROVIDER='custom', LESSON_MODEL='test',
                                 OPENAI_API_KEY='dummy-other'), clear=True)
    def test_no_key_fallback(self):
        with self.assertRaises(ValueError):
            provider()
        os.environ['LESSON_BASE_URL'] = 'https://example.com/v1'
        self.assertFalse(provider().key)
        os.environ['LESSON_PROVIDER'] = 'unknown'
        with self.assertRaises(ValueError):
            provider()

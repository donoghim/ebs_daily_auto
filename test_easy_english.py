import os
import unittest
from datetime import date
from unittest.mock import Mock, patch
from uuid import uuid4

from easy_english import pipeline
from easy_english.provider import provider
from easy_english.lesson import Lesson, Script, validate_lesson, validate_script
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
        self.api.request.return_value = {'properties': {'title': {'title': [{'plain_text':'영어 - 2027'}]}}}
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

    @patch.dict(os.environ, dict(LESSON_DATE='2020-01-05'), clear=True)
    def test_sunday(self):
        self.assertEqual(pipeline.run(), 'Sunday skipped')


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

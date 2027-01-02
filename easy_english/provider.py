"""Choose one provider explicitly. Never forward another provider's credential."""
import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Provider:
    name: str
    model: str
    url: str
    key: str = field(repr=False)

    def parse(self, schema, instructions, data):
        from openai import OpenAI
        if not self.key or not self.model:
            raise ValueError('Missing provider configuration')
        with OpenAI(base_url=self.url, api_key=self.key, max_retries=2, timeout=180) as client:
            if self.name == 'openai':
                return client.responses.parse(model=self.model, store=False, text_format=schema,
                                              instructions=instructions, input=data).output_parsed
            options = {}
            if self.name == 'openrouter':
                options['extra_body'] = {'provider': {'require_parameters': True}}
            response = client.chat.completions.parse(
                model=self.model, response_format=schema,
                messages=[{'role': 'system', 'content': instructions},
                          {'role': 'user', 'content': data}], **options)
            return response.choices[0].message.parsed


def provider():
    name = (os.getenv('LESSON_PROVIDER') or 'gemini').strip().lower()
    settings = {
        'gemini': ('GEMINI_API_KEY', 'https://generativelanguage.googleapis.com/v1beta/openai/', 'gemini-3.5-flash-lite'),
        'openrouter': ('OPENROUTER_API_KEY', 'https://openrouter.ai/api/v1', ''),
        'openai': ('OPENAI_API_KEY', 'https://api.openai.com/v1', 'gpt-4.1-mini'),
        'custom': ('LESSON_API_KEY', os.getenv('LESSON_BASE_URL', ''), ''),
    }
    if name not in settings:
        raise ValueError('Invalid LESSON_PROVIDER')
    variable, url, default = settings[name]
    model = os.getenv('LESSON_MODEL') or default
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
            or parsed.query or parsed.fragment or not model.strip()):
        raise ValueError('Invalid provider URL or missing model')
    return Provider(name, model, url, os.getenv(variable, '').strip())

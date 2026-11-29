import unittest
import traceback
from unittest.mock import Mock

import requests

from moviekit.tmdb_client import (TMDbAPIError, TMDbAuthenticationError, TMDbClient,
    TMDbNotFoundError, TMDbRateLimitError, TMDbServerError, TMDbTransportError)


class TMDbErrorClassificationTests(unittest.TestCase):
    def test_http_classification_and_safe_retry_after(self):
        for status, cls in ((401, TMDbAuthenticationError), (403, TMDbAuthenticationError),
                            (404, TMDbNotFoundError), (429, TMDbRateLimitError),
                            (503, TMDbServerError), (400, TMDbAPIError)):
            with self.subTest(status=status):
                response = requests.Response()
                response.status_code = status
                response.headers['Retry-After'] = '120'
                session = Mock()
                session.get.return_value = response
                with self.assertRaises(cls) as raised:
                    TMDbClient(api_key='secret-api-key', session=session).get_json('movie/1')
                self.assertEqual((raised.exception.status_code, raised.exception.retry_after), (status, '120'))
                self.assertNotIn('secret-api-key', str(raised.exception))

    def test_transport_and_untrusted_retry_header(self):
        session = Mock()
        session.get.side_effect = requests.ConnectionError('secret-api-key')
        with self.assertRaises(TMDbTransportError) as raised:
            TMDbClient(api_key='secret-api-key', session=session).get_json('movie/1')
        self.assertNotIn('secret-api-key', str(raised.exception))
        self.assertNotIn('secret-api-key', ''.join(traceback.format_exception(
            type(raised.exception), raised.exception, raised.exception.__traceback__)))
        response = requests.Response()
        response.status_code = 429
        response.headers['Retry-After'] = 'secret-api-key'
        session.get.side_effect = None
        session.get.return_value = response
        with self.assertRaises(TMDbRateLimitError) as raised:
            TMDbClient(api_key='secret-api-key', session=session).get_json('movie/1')
        self.assertIsNone(raised.exception.retry_after)

import unittest
from unittest.mock import Mock, patch
import requests
import telegram
import evolution


class TelegramDeliveryTests(unittest.TestCase):
    @patch('telegram.time.sleep')
    @patch('telegram.requests.post')
    def test_retries_bad_gateway_then_succeeds(self, post, sleep):
        bad = Mock(status_code=502)
        good = Mock(status_code=200)
        good.json.return_value = {'ok': True, 'result': {'message_id': 1}}
        post.side_effect = [bad, good]
        self.assertTrue(telegram.send_message('token', 'chat', 'message')['ok'])
        self.assertEqual(post.call_count, 2)
        sleep.assert_called_once_with(2)

    @patch('telegram.time.sleep')
    @patch('telegram.requests.post')
    def test_exhausted_retries_raise(self, post, sleep):
        response = Mock(status_code=502)
        response.raise_for_status.side_effect = requests.HTTPError(response=response)
        post.return_value = response
        with self.assertRaises(requests.HTTPError):
            telegram._api('token', 'sendMessage')
        self.assertEqual(post.call_count, 4)

    @patch('telegram.requests.post')
    def test_permanent_error_does_not_retry(self, post):
        response = Mock(status_code=401)
        response.raise_for_status.side_effect = requests.HTTPError(response=response)
        post.return_value = response
        with self.assertRaises(requests.HTTPError):
            telegram._api('token', 'sendMessage')
        post.assert_called_once()


class WhatsAppDeliveryTests(unittest.TestCase):
    @patch.dict('os.environ', {'EVOLUTION_API_URL': 'https://example.test', 'EVOLUTION_API_KEY': 'key', 'EVOLUTION_API_INSTANCE': 'instance', 'WHATSAPP_NUMBER': '123'})
    @patch('evolution.requests.get')
    @patch('evolution.requests.post')
    def test_disconnected_instance_fails_before_sending(self, post, get):
        get.return_value.status_code = 200
        get.return_value.json.return_value = {'instance': {'state': 'close'}}
        with self.assertRaisesRegex(RuntimeError, 'WhatsApp desconectado'):
            evolution.send_message('plain text')
        post.assert_not_called()

    @patch.dict('os.environ', {'EVOLUTION_API_URL': 'https://example.test', 'EVOLUTION_API_KEY': 'key', 'EVOLUTION_API_INSTANCE': 'instance', 'WHATSAPP_NUMBER': '123'})
    @patch('evolution.requests.get')
    @patch('evolution.requests.post')
    def test_unauthorized_raises_instead_of_returning_success(self, post, get):
        get.return_value.status_code = 200
        get.return_value.json.return_value = {'instance': {'state': 'open'}}
        post.return_value.status_code = 401
        with self.assertRaisesRegex(RuntimeError, 'HTTP 401'):
            evolution.send_message('plain text')

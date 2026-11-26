import json
import socket
import unittest
from unittest.mock import Mock, patch

import requests

import generation
import hn_summary as hn
import llm
import safe_fetch


CONFIG = {'llm_provider': 'openai', 'llm_model': 'gpt-4o', 'min_score': 50, 'max_posts': 15}


def post(post_id, **fields):
    return dict({'id': post_id, 'score': 80, 'title': f'Título {post_id}'}, **fields)


def summary(post_id, **fields):
    return dict({'id': post_id, 'emoji': '📚', 'tldr': f'Resumo {post_id}', 'tags': ['Ciência']}, **fields)


class GenerationTests(unittest.TestCase):
    def test_response_by_id_skips_cached_comments_and_stores_no_raw_content(self):
        posts = [post(1, kids=[5], text='Original'), post(2, kids=[6], descendants=1)]
        with (
            patch.object(hn, 'get_hacker_news_top', return_value=posts),
            patch.object(hn, 'fetch_top_comments', return_value='Comentários brutos') as load_comments,
            patch.object(hn, 'summarize_posts', return_value={'items': [summary(2), summary(1)]}) as summarize,
            patch.object(hn, 'summarize_comments', return_value={
                'items': [{'id': 2, 'summary': 'Discussão atual.', 'tone': 'cético'}],
            }),
            patch.object(hn, 'summarize_daily_intro', return_value={'headline': 'O dia em tecnologia.'}),
            patch.object(generation.cache, 'init_db'),
            patch.object(generation.cache, 'get_post_summary', return_value=None),
            patch.object(generation.cache, 'get_comment_summary', side_effect=[
                {'summary': 'Comentário do cache.', 'tone': 'neutro'}, None,
            ]),
            patch.object(generation.cache, 'save_post_summary') as save_post,
            patch.object(generation.cache, 'save_comment_summary') as save_comment,
            patch.object(generation.cache, 'save_last_run') as save_last_run,
        ):
            content, stats = generation.generate(CONFIG, [1])
        first, second = content['items']
        self.assertEqual((first['summary']['tldr'], second['summary']['tldr']), ('Resumo 1', 'Resumo 2'))
        self.assertEqual((first['is_new'], second['is_new']), (False, True))
        self.assertEqual(first['comment']['summary'], 'Comentário do cache.')
        self.assertEqual(second['comment']['tone'], 'cético')
        self.assertEqual(stats['cache']['comment_hits'], 1)
        self.assertFalse(stats['degraded'])
        snapshot = json.dumps(content, ensure_ascii=False)
        for raw_input in ('Original', 'Comentários brutos', 'rawComments', 'fetchedText', '"kids"'):
            self.assertNotIn(raw_input, snapshot)
        load_comments.assert_called_once_with([6])
        self.assertEqual(summarize.call_args.kwargs, {'provider': 'openai', 'model': 'gpt-4o'})
        self.assertEqual(save_post.call_count, 2)
        self.assertEqual(save_comment.call_args.args, (2, 'Discussão atual.', 1, 'cético'))
        self.assertTrue(save_comment.call_args.kwargs['signature'])
        save_last_run.assert_not_called()

    def test_invalid_duplicate_and_missing_summaries_do_not_enter_cache(self):
        posts = [post(1), post(2), post(3), post(4)]
        response = {'items': [summary(1), summary(2), summary(2), summary(3, tags='Ciência')]}
        with (
            patch.object(hn, 'get_hacker_news_top', return_value=posts),
            patch.object(hn, 'summarize_posts', side_effect=[response, {'items': [summary(3)]}]) as summarize,
            patch.object(hn, 'summarize_daily_intro', return_value={'headline': True}),
            patch.object(generation.cache, 'init_db'),
            patch.object(generation.cache, 'get_post_summary', return_value=None),
            patch.object(generation.cache, 'get_comment_summary', return_value=None),
            patch.object(generation.cache, 'save_post_summary') as save_post,
        ):
            content, stats = generation.generate(CONFIG, [])
        self.assertEqual(stats['warnings'], ['post_summaries_incomplete', 'intro_unavailable'])
        self.assertTrue(stats['degraded'])
        self.assertEqual([[p['id'] for p in call.args[0]] for call in summarize.call_args_list],
                         [[1, 2, 3, 4], [2, 3, 4]])
        self.assertEqual([call.args[0] for call in save_post.call_args_list], [1, 3])
        self.assertEqual(content['intro'], '')
        self.assertEqual([item['post']['id'] for item in content['items']], [1, 2, 3, 4])
        self.assertEqual([item['summary']['tldr'] for item in content['items']],
                         ['Resumo 1', generation.POST_FALLBACK['tldr'], 'Resumo 3', generation.POST_FALLBACK['tldr']])

    def test_recovered_summaries_leave_no_incomplete_warning(self):
        with (
            patch.object(hn, 'get_hacker_news_top', return_value=[post(1)]),
            patch.object(hn, 'summarize_posts', side_effect=[requests.Timeout, {'items': [summary(1)]}]),
            patch.object(hn, 'summarize_daily_intro', return_value={'headline': 'Introdução'}),
        ):
            content, stats = generation.generate(CONFIG, [], use_cache=False)
        self.assertEqual(content['items'][0]['summary']['tldr'], 'Resumo 1')
        self.assertEqual(stats['warnings'], [])
        self.assertFalse(stats['degraded'])

    def test_empty_and_unavailable_sources_are_distinct(self):
        with patch.object(hn, '_hn_json', return_value=[]):
            content, stats = generation.generate(CONFIG, [])
        self.assertEqual(content['items'], [])
        self.assertFalse(stats['degraded'])
        with patch.object(hn, '_hn_json', side_effect=requests.Timeout):
            with self.assertRaises(generation.SourceUnavailable):
                generation.generate(CONFIG, [])
        with patch.object(hn, '_hn_json', side_effect=[[1], requests.Timeout()]):
            with self.assertRaises(generation.SourceUnavailable):
                generation.generate(CONFIG, [])

    def test_config_failure_is_not_retried_or_treated_as_degraded(self):
        response = requests.Response()
        response.status_code = 401
        call = Mock(side_effect=requests.HTTPError('privado', response=response))
        with self.assertRaisesRegex(llm.LLMConfigurationError, 'HTTP 401'):
            llm.call_llm_json('p', {}, _generate_fn=call)
        call.assert_called_once()

    def test_envelope_is_object_for_json_mode(self):
        for schema in (hn.POST_SCHEMA, hn.COMMENT_SCHEMA):
            standard = llm._json_schema(schema)
            self.assertEqual(standard['type'], 'object')
            items = standard['properties']['items']['items']
            self.assertIn('id', items['required'])
            self.assertEqual(items['properties']['id']['type'], 'integer')


class SafeFetchTests(unittest.TestCase):
    def test_redirect_rejects_internal_target_without_connecting(self):
        response = Mock(status=302)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)
        response.getheader.return_value = 'http://127.0.0.1/secret'
        connection = Mock()
        connection.getresponse.return_value = response
        answers = [
            [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 80))],
            [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 80))],
        ]
        with (
            patch.object(safe_fetch.socket, 'getaddrinfo', side_effect=answers),
            patch.object(safe_fetch.http.client, 'HTTPConnection', return_value=connection) as opened,
            self.assertRaises(ValueError),
        ):
            safe_fetch.download_html('http://example.com/', 'test')
        opened.assert_called_once()

    def test_connection_uses_validated_address(self):
        address = ('93.184.216.34', 80)
        response = Mock(status=200, length=16)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)
        response.headers.get_content_type.return_value = 'text/html'
        response.getheader.return_value = 'identity'
        response.read1.side_effect = [b'<p>test</p>', b'']
        connection = Mock()
        connection.getresponse.return_value = response
        connection.request.side_effect = lambda *_args, **_kwargs: connection._create_connection()
        with (
            patch.object(safe_fetch.socket, 'getaddrinfo', return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, 6, '', address),
            ]) as resolve,
            patch.object(safe_fetch.socket, 'socket') as sock,
            patch.object(safe_fetch.http.client, 'HTTPConnection', return_value=connection),
        ):
            self.assertEqual(safe_fetch.download_html('http://example.com/', 'test'), b'<p>test</p>')
        resolve.assert_called_once()
        sock.return_value.connect.assert_called_once_with(address)


if __name__ == '__main__':
    unittest.main()

import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend import chat_history, chat_sync, context_memory, html_edit

HTML = '''<!doctype html>
<html lang="en">
<head><title>Example</title><style>body { color: red; }</style></head>
<body><p>Hello</p><script>const word = "hello";</script></body>
</html>
'''


class HtmlEditTests(unittest.TestCase):
    def test_search_is_literal_and_returns_positions_and_nearby_lines(self):
        source='first\nconst gameOver = false;\nGAMEOVER += 1;\n// a.b and axb'
        found=html_edit.search_lines(source,{'query':'gameOver'},1024)
        self.assertEqual([(m['line'],m['column']) for m in found['matches']],[(2,7)])
        self.assertEqual([item['line'] for item in found['matches'][0]['context']],[1,3])
        insensitive=html_edit.search_lines(source,{'query':'gameOver','case_sensitive':False},1024)
        self.assertEqual([(m['line'],m['column']) for m in insensitive['matches']],[(2,7),(3,1)])
        literal=html_edit.search_lines(source,{'query':'a.b'},1024)
        self.assertEqual([(m['line'],m['column']) for m in literal['matches']],[(4,4)])

    def test_search_pages_matches_on_one_long_line(self):
        source=' '.join(['hit']*12)
        first=html_edit.search_lines(source,{'query':'hit'},1800)
        self.assertEqual(len(first['matches']),10)
        self.assertEqual((first['next_line'],first['next_column']),(1,41))
        last=html_edit.search_lines(source,{'query':'hit','start_line':1,'start_column':41},1800)
        self.assertEqual([item['column'] for item in last['matches']],[41,45])
        self.assertNotIn('next_line',last)

    def test_tool_recovery_only_for_clear_requests_to_change_code(self):
        for text in ('a cobra acelera depois que eu perdi, corrige','Pode ajustar a velocidade?',
                     'Correct the interval without changing CSS.', 'Corrige sem alterar CSS'):
            self.assertTrue(html_edit.explicit_edit_request(text),text)
        for text in ('Explique o script sem alterar.', 'What did you change?',
                     'Não edite. Só me diga o que vê.','How would you fix this?'):
            self.assertFalse(html_edit.explicit_edit_request(text),text)

    def test_projected_history_keeps_block_id_and_edit_result_without_full_code(self):
        rendered = 'Introduction.\n\n'+html_edit.markdown_block(HTML)
        history = {'seq':4, 'generation_id':None, 'timeline':None, 'answer':rendered,
                   'html_change':'{"current_version":"4:legacy:0:2","changes":[{"replacement":"Updated"}]}'}
        context = context_memory.code_context(history)
        self.assertIn('Introduction.', context)
        self.assertIn('HTML code block 4:legacy:0:2', context)
        self.assertIn('Verified HTML edit', context)
        self.assertIn('Updated', context)
        self.assertNotIn('<!doctype html>', context)

    def test_read_only_returns_requested_lines_and_paginates_large_lines(self):
        chunk=html_edit.read_lines('first\n0123456789\nlast',{'start_line':2,'end_line':2},5)
        self.assertEqual(chunk['text'],'01234')
        self.assertEqual((chunk['next_line'],chunk['next_column']),(2,6))
        chunk=html_edit.read_lines('first\n0123456789\nlast',{'start_line':2,'end_line':2,'start_column':6},5)
        self.assertEqual(chunk['text'],'56789')

    def test_runtime_reports_keep_unknown_locations_and_bound_excerpts(self):
        reports=[{'message':'Script error.','line':None,'column':None},
                 {'message':'Known error','line':3,'column':18},
                 {'message':'Out of range','line':100,'column':20}]
        errors=html_edit.runtime_diagnostics(HTML,reports+reports)
        self.assertEqual(len(errors),3)
        self.assertEqual(errors[0]['kind'],'runtime')
        self.assertIsNone(errors[0]['line'])
        self.assertIsNone(errors[2]['column'])
        context=html_edit.diagnostic_context(HTML,errors)
        self.assertEqual([line['line'] for line in context['excerpts']],[1,2,3,4,5])

    def test_unvalidated_model_fence_is_removed_without_shifting_the_saved_result(self):
        valid=html_edit.markdown_block(HTML)
        echo='Comment before Unicode\u2028separator.\n\n'+html_edit.markdown_block('<p>Echo</p>\n')
        answer=echo+'\n\n'+valid
        start=len(echo)+2
        timeline=[{'kind':'text','start':0,'end':len(echo)},
                  {'kind':'text','start':start,'end':len(answer),'html_result':True}]
        safe=html_edit.redact_echoes(answer,timeline)
        self.assertEqual(len(safe),len(answer))
        self.assertNotIn('<p>Echo</p>',safe)
        self.assertEqual(safe[start:],valid)

    def test_patches_are_resolved_against_the_original(self):
        edits = [{'original': 'Hello', 'replacement': 'red'},
                 {'original': 'red', 'replacement': 'blue'}]
        result = html_edit.apply_edits(HTML, {'edits': edits})
        self.assertIn('<p>red</p>', result)
        self.assertIn('color: blue', result)

    def test_rejects_missing_ambiguous_or_overlapping_replacements(self):
        for edits in (
            [{'original': 'missing', 'replacement': 'new'}],
            [{'original': 'aa', 'replacement': 'b'}],
            [{'original': '<p>Hello</p>', 'replacement': ''},
             {'original': 'Hello', 'replacement': 'Bye'}],
        ):
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                html_edit.apply_edits(HTML + 'aaa', {'edits': edits})

    def test_complete_document_and_inline_languages(self):
        html_edit.validate(HTML)
        for source, language in (
            (HTML.replace('<!doctype html>', ''), 'HTML'),
            (HTML.replace('<head>', '').replace('</head>', ''), 'HTML'),
            (HTML.replace('</p>', '</span>'), 'HTML'),
            (HTML.replace('color: red;', 'color red;'), 'CSS'),
            (HTML.replace('red; }', 'red;'), 'CSS'),
            (HTML.replace('<p>', '<p style="content:&quot;oops">'), 'CSS'),
            (HTML.replace('<p>', '<p style="background:url(oops">'), 'CSS'),
            (HTML.replace('const word', 'const ='), 'JavaScript'),
            (HTML.replace('<p>', '<p onclick="const =">'), 'JavaScript'),
        ):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, language + '.*[Ll]ine'):
                html_edit.validate(source)

    def test_svg_cdata_inside_embedded_languages(self):
        source = HTML.replace('<p>Hello</p>', '<svg><style><![CDATA[svg { color: red; }]]></style>'
                              '<script><![CDATA[const marker = "<![CDATA[";]]></script></svg>')
        html_edit.validate(source)

    def test_optional_table_start_tags_and_custom_element_attributes(self):
        source = HTML.replace('<p>Hello</p>', '<table><tr><td>Cell</td></tr></tbody></table>'
                              '<x-card onstate="waiting for approval"></x-card>')
        html_edit.validate(source)

    def test_uses_only_the_selected_fence_and_checks_revision(self):
        segment = 'An example\n\n~~~html\n' + HTML + '~~~\n\n```htm\n<p>Other</p>\n```\n'
        digest = hashlib.sha256(HTML.encode()).hexdigest()
        self.assertEqual(html_edit.resolve_fence(segment, 2, digest), HTML)
        with self.assertRaisesRegex(ValueError, 'changed'):
            html_edit.resolve_fence(segment.replace('Hello', 'Hi'), 2, digest)
        with self.assertRaisesRegex(ValueError, 'changed'):
            html_edit.resolve_fence(segment, 4, digest)


class HtmlEditArchiveTests(unittest.TestCase):
    def test_code_read_splits_thinking_and_keeps_exact_excerpt_in_timeline(self):
        chat='read-timeline'
        chat_sync.start(chat,2,'owner')
        self.addCleanup(chat_sync.finish,chat,'owner')
        for chunk in (
            {'choices':[{'delta':{'reasoning_content':'Before reading.'}}]},
            {'code_read':{'version':'1:legacy:0:0','start_line':3,'start_column':2,'text':'<p>Hello</p>\n</body>'}},
            {'choices':[{'delta':{'reasoning_content':'After reading.'}}]},
        ):
            chat_sync.event(chat,chunk)
        live=chat_sync.get(chat)
        timeline=chat_sync.final_timeline(live,'complete')
        self.assertEqual([item['kind'] for item in timeline],['thinking','code_read','thinking'])
        self.assertEqual(timeline[1]['text'],'<p>Hello</p>\n</body>')
        self.assertEqual(live['thinking'][timeline[2]['start']:timeline[2]['end']],'After reading.')

    def test_preview_diagnostics_are_bound_to_a_version_and_deduplicated(self):
        with TemporaryDirectory() as temporary, patch.object(chat_history, 'DB', Path(temporary) / 'chat.sqlite3'):
            chat_history.init()
            chat='d'*36
            begin={'chat':chat,'seq':1,'text':'HTML','content':'HTML','files':[],
                   'generation_id':'a'*36,'mode':'append'}
            receipt=chat_history.mutate('begin',begin)
            finish={'answer':html_edit.markdown_block(HTML),'thinking':'','status':'complete'}
            chat_history.mutate('finish',{**begin,**finish})
            version=html_edit.block_id(1,receipt['code_revision'],0,0)
            report={'message':'ReferenceError','line':4,'column':3}
            for _ in range(2):
                chat_history.mutate('html-diagnostics',{'chat':chat,'block_id':version,'diagnostics':[report]})
            self.assertEqual(len(chat_history.html_runtime_errors(chat,version)),1)
            replacement={**begin,'generation_id':'b'*36,'mode':'replace'}
            newer=chat_history.mutate('begin',replacement)
            chat_history.mutate('finish',{**replacement,**finish})
            new_id=html_edit.block_id(1,newer['code_revision'],0,0)
            self.assertEqual(chat_history.html_runtime_errors(chat,new_id),[])
            self.assertEqual(chat_history.html_runtime_errors(chat,version),[])
            with self.assertRaisesRegex(ValueError,'changed'):
                chat_history.mutate('html-diagnostics',{'chat':chat,'block_id':version,'diagnostics':[report]})

    def test_block_id_rejects_a_replaced_turn_and_resolves_current_version(self):
        with TemporaryDirectory() as temporary, patch.object(chat_history, 'DB', Path(temporary) / 'chat.sqlite3'):
            chat_history.init()
            chat = 'c' * 36
            first = {'chat':chat,'seq':1,'text':'Generate HTML','content':'Generate HTML','files':[]}
            request = {**first,'generation_id':'a'*36,'mode':'append'}
            receipt = chat_history.mutate('begin',request)
            chat_history.mutate('finish',{**request,'answer':html_edit.markdown_block(HTML),'thinking':'','status':'complete'})
            old_id = html_edit.block_id(1,receipt['code_revision'],0,0)
            newer = {**request,'generation_id':'b'*36,'mode':'replace'}
            newer_receipt = chat_history.mutate('begin',newer)
            updated = HTML.replace('Hello','Updated')
            chat_history.mutate('finish',{**newer,'answer':html_edit.markdown_block(updated),'thinking':'','status':'complete'})
            new_id=html_edit.block_id(1,newer_receipt['code_revision'],0,0)
            with chat_history.connect() as db:
                with self.assertRaisesRegex(ValueError,'changed'):
                    chat_history.read_html_block(db,chat,{'block_id':old_id})
                self.assertEqual(chat_history.read_html_block(db,chat,{'block_id':new_id}),(updated,new_id))
                rows=db.execute('SELECT seq,answer,generation_id,timeline,html_change FROM turns WHERE chat=?',(chat,)).fetchall()
            self.assertIsNone(context_memory.relevant_html_excerpt(chat,rows,'What did you edit?'))
            excerpt=context_memory.relevant_html_excerpt(chat,rows,'Explain the JavaScript')
            self.assertIn(new_id,excerpt)
            self.assertIn('const word',excerpt)
            self.assertNotIn('<!doctype html>',excerpt)

    def test_preparing_html_for_delivery_does_not_publish_it(self):
        chat = 'preview-result'
        chat_sync.start(chat, 2, 'owner')
        self.addCleanup(chat_sync.finish, chat, 'owner')
        chunk = {'choices': [{'delta': {'content': html_edit.markdown_block(HTML)}}]}
        chat_sync.event(chat, chunk, commit=False)
        self.assertEqual(chunk['timeline'][0]['kind'], 'text')
        self.assertEqual(chat_sync.get(chat)['answer'], '')
        self.assertFalse(chat_sync.get(chat)['done'])

    def test_final_code_is_a_separate_block_before_the_comment(self):
        chat = 'comment-then-html'
        chat_sync.start(chat, 2, 'owner')
        self.addCleanup(chat_sync.finish, chat, 'owner')
        comment = 'HTML was updated.'
        answer = html_edit.markdown_block(HTML)
        chat_sync.event(chat, {'choices': [{'delta': {'content': answer}}], 'html_result': True})
        chunk = {'choices': [{'delta': {'content': comment}}]}
        chat_sync.event(chat, chunk)
        self.assertTrue(chunk['answer_break'])
        state = chat_sync.get(chat)
        self.assertEqual(state['answer'], answer + '\n\n' + comment)
        self.assertTrue(state['timeline'][0]['html_result'])
        self.assertEqual([state['answer'][item['start']:item['end']] for item in state['timeline']], [answer, comment])

    def test_stored_reference_survives_retry_and_cannot_follow_a_changed_block(self):
        with TemporaryDirectory() as temporary, patch.object(chat_history, 'DB', Path(temporary) / 'chat.sqlite3'):
            chat_history.init()
            chat = 'a' * 36
            first = {'chat': chat, 'seq': 1}
            chat_history.mutate('begin', {**first, 'text': 'Make HTML', 'content': 'Make HTML', 'files': []})
            chat_history.mutate('finish', {**first, 'answer': html_edit.markdown_block(HTML), 'thinking': '', 'status': 'complete'})
            target = {'seq': 1, 'segment': 0, 'line': 0, 'source': HTML}
            edit = {'chat': chat, 'seq': 2, 'text': 'Add heading', 'content': 'Add heading', 'files': []}
            chat_history.mutate('begin', {**edit, 'mode': 'append', 'html_edit': target})
            self.assertEqual(chat_history.html_edit_job(chat, 2), (HTML, None, '1:legacy:0:0'))
            chat_history.mutate('finish', {**edit, 'answer': '', 'thinking': '', 'status': 'error'})
            chat_history.mutate('begin', {**edit, 'mode': 'replace'})
            self.assertEqual(chat_history.html_edit_job(chat, 2), (HTML, None, '1:legacy:0:0'))
            self.assertNotIn('source', chat_history.page(chat)['turns'][1]['html_edit'])
            with chat_history.connect() as db:
                db.execute('UPDATE turns SET answer=? WHERE chat=? AND seq=1', (html_edit.markdown_block(HTML.replace('Hello', 'Hi')), chat))
            with self.assertRaisesRegex(ValueError, 'changed'):
                chat_history.html_edit_job(chat, 2)


    def test_html_repair_uses_the_exact_failed_attempt_after_another_message(self):
        with TemporaryDirectory() as temporary, patch.object(chat_history, 'DB', Path(temporary) / 'chat.sqlite3'):
            chat_history.init()
            chat = 'f' * 36
            owner = 'a' * 36
            candidate = HTML.replace('color: red;', 'color red;')
            with self.assertRaises(html_edit.ValidationError) as invalid:
                html_edit.validate(candidate)
            failure = {'source': candidate, 'diagnostics': invalid.exception.diagnostics, 'request': 'Change the style'}
            first = {'chat': chat, 'seq': 1, 'generation_id': owner}
            chat_history.mutate('begin', {**first, 'text': 'Change the style', 'content': 'Change the style', 'files': []})
            chat_history.mutate('finish', {**first, 'answer': '', 'thinking': '', 'status': 'error', 'html_failure': failure}, authoritative=True)
            second = {'chat': chat, 'seq': 2}
            chat_history.mutate('begin', {**second, 'text': 'More context', 'content': 'More context', 'files': []})
            chat_history.mutate('finish', {**second, 'answer': 'Later response', 'thinking': '', 'status': 'complete'})
            third = {'chat': chat, 'seq': 3, 'text': 'Repair', 'content': 'Repair', 'files': [], 'mode': 'append'}
            with self.assertRaisesRegex(ValueError, 'no longer available'):
                chat_history.mutate('begin', {**third, 'html_edit': {'repair': 1, 'generation_id': 'b' * 36}})
            chat_history.mutate('begin', {**third, 'html_edit': {'repair': 1, 'generation_id': owner}})
            source, data, version = chat_history.html_edit_job(chat, 3)
            self.assertTrue(version.startswith('draft:1:'))
            self.assertEqual(source, candidate)
            self.assertEqual(data, failure)
            details = html_edit.diagnostic_context(source,data['diagnostics'])
            self.assertEqual(details['diagnostics'][0]['language'],'CSS')
            self.assertIn(3,[row['line'] for row in details['excerpts']])
            self.assertTrue(any('color red;' in row['text'] for row in details['excerpts']))
            turns = chat_history.page(chat)['turns']
            self.assertEqual(turns[0]['answer'], '')
            self.assertEqual(turns[1]['answer'], 'Later response')
            self.assertNotIn('html_failure', turns[0])
